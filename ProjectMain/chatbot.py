"""ReceiptChatBot: the one component that coordinates a conversation.

    bot = ReceiptChatBot()
    answer = bot.ask("Can I still return the toothpaste I bought at Target?")
    answer.text        "No: it's been 58 days, past our 21-day deadline [source: ...]"
    answer.citations   [Citation(source_id="returns_refunds.md#deadline-we-set-ourselves", ...)]

What it owns, and which module does the work:

    conversation   self.history (system message + user/assistant turns)
    retrieval      self.get_retriever()        retrieval.py (BM25 over corpus.py chunks)
    tools          self.registry               tools.py (typed, read-only)
    responses      run_agent()                 agent.py (bounded tool loop)
    citations      ground()                    citations.py (only sources it saw)
    logging        self.log                    conversation_log.py (one JSON line per question)
    saving         save() / load()             conversation_store.py

The terminal app (receipt_bot.py) adds input checks, steering and commands on top.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from ribot.config import get_settings
from ribot.receipt_profile import build_profile_prompt

from . import conversation_log
from .agent import AgentTurn, ChatFn, default_chat, run_agent
from .citations import Citation, ground
from .conversation_log import ConversationLog, LogRecord, ToolCallRecord
from .conversation_store import (
    CONVERSATIONS_DIR,
    conversation_path,
    load_conversation,
    save_conversation,
    turns_only,
)
from .corpus import RECEIPTS_SOURCE, build_chunks
from .receipts import format_receipt, format_receipts, load_receipts
from .retrieval import Hit, Retriever, tokenize
from .budget import months_in
from .tools import SearchOutput, make_registry

BUDGET_SOURCE = "budget_categories.md"
MIN_SHARED_WORDS = 2  # answer and source must share this many content words


def related(answer: str, source_text: str) -> bool:
    """True if the answer shares at least MIN_SHARED_WORDS content words with the source.

    Uses the search's own tokenizer (no stopwords, word endings trimmed), so "Could you
    tell me which item?" shares nothing with a budget section and gets no source line.
    """
    return len(set(tokenize(answer)) & set(tokenize(source_text))) >= MIN_SHARED_WORDS


def build_system_prompt(receipts: list[dict]) -> str:
    """The ReceiptBot profile (Project 1) plus the receipts it answers from."""
    return build_profile_prompt(receipts_text=format_receipts(receipts))


def model_error_message(error: Exception) -> str:
    """A plain-language explanation for a failed model call."""
    if isinstance(error, ModuleNotFoundError) and error.name == "openai":
        return (
            "Can't reach the model: this Python doesn't have the 'openai' package. "
            r"Start the bot with .venv\Scripts\python -m ProjectMain.receipt_bot "
            "(see ProjectMain/USER_MANUAL.md)."
        )
    status = getattr(error, "status_code", None)
    settings = get_settings()
    if settings.llm_backend == "ollama":
        model, host = settings.ollama_model, settings.ollama_host
        if "does not support tools" in str(error):
            return (f"The local model {model} can't use tools. Pick one that can, such as "
                    "qwen2.5:3b or llama3.2, and set OLLAMA_MODEL in .env.")
        if status == 404:
            return f"The local model {model} isn't downloaded. Run: ollama pull {model}"
        if isinstance(error, ConnectionError) or type(error).__name__ in (
            "APIConnectionError", "APITimeoutError"
        ):
            return (f"Can't reach Ollama at {host}. Start the Ollama app (or run "
                    "`ollama serve`), then ask again.")
    if status == 401:
        return (
            "Can't reach the model: the API key was rejected (401). Check OPENAI_API_KEY "
            "and, for an OpenRouter key, OPENAI_BASE_URL in .env (see ProjectMain/USER_MANUAL.md)."
        )
    detail = f" ({status})" if status else ""
    return (
        f"Can't reach the model{detail}: {type(error).__name__}: {error}. "
        "Your question was not saved; please try again."
    )


@dataclass(frozen=True)
class Answer:
    """What ask() returns."""

    text: str
    citations: tuple[Citation, ...] = ()
    turn: AgentTurn | None = None  # the tool trace; None if the model call failed
    removed_citations: tuple[str, ...] = ()  # cited ids the bot never saw
    error: str | None = None
    sources_added: bool = False  # True: the model cited nothing; "Sources consulted:" added

    @property
    def ok(self) -> bool:
        return self.error is None


class ReceiptChatBot:
    """Conversation + retrieval + tools + grounded answers + logging, in one object."""

    def __init__(
        self,
        receipts: list[dict] | None = None,
        *,
        chat_fn: ChatFn | None = None,
        conversations_dir: Path = CONVERSATIONS_DIR,
        log_dir: Path | None = None,
        today: Callable[[], date] = date.today,
    ) -> None:
        """Loads receipts from disk unless given (raises ReceiptDataError if they're broken)."""
        self.receipts = load_receipts() if receipts is None else receipts
        self.system_prompt = build_system_prompt(self.receipts)
        self.history: list[dict[str, str]] = [{"role": "system", "content": self.system_prompt}]
        self.chat_fn: ChatFn = chat_fn or default_chat
        self.conversations_dir = Path(conversations_dir)
        # LOG_DIR is read at call time, so tests can point it at a temporary folder.
        self.log = ConversationLog(log_dir if log_dir is not None else conversation_log.LOG_DIR)
        self.retriever: Retriever | None = None  # built on first use
        self.today = today
        self.registry = make_registry(self.get_retriever, self.receipts, today)
        self.last_answer: Answer | None = None

    # --- Retrieval --------------------------------------------------------------

    def get_retriever(self) -> Retriever:
        """The search index, built the first time it's needed. Raises CorpusError."""
        if self.retriever is None:
            self.retriever = Retriever(build_chunks(self.receipts))
        return self.retriever

    def search(self, query: str, k: int = 3) -> list[Hit]:
        """Direct search, without the model (used by /search)."""
        return self.get_retriever().search(query, k=k)

    # --- Answering --------------------------------------------------------------

    def ask(self, question: str) -> Answer:
        """Answer with the agent loop, check its citations, remember and log it.

        Only the question and the final answer go into history. A failed model call
        returns an Answer with `error` set, is logged, and is NOT added to history.
        """
        try:
            turn = run_agent(question, self.system_prompt + self._date_note(),
                             self.history[1:], self.registry, self.chat_fn)
        except Exception as e:  # noqa: BLE001 - any model failure: explain, keep running
            answer = Answer(text=model_error_message(e), error=f"{type(e).__name__}: {e}")
        else:
            # Fallback sources if the model cites nothing: the BEST match of each search
            # (not every hit, which listed unrelated sections), but only if the answer
            # shares real words with it (a clarifying question shares none), and the
            # budget guide if budget_check ran.
            consulted = []
            for step in turn.steps:
                output = step.result.output
                if step.result.ok and isinstance(output, SearchOutput) and output.hits:
                    best = output.hits[0]
                    if related(turn.answer, best.text):
                        consulted.append(best.source_id)
                elif step.result.ok and step.name == "budget_check":
                    consulted.append(BUDGET_SOURCE)
            # Receipts are always in the prompt, so an answer about a receipt can name it:
            # it must mention the store and share real words with that receipt.
            for receipt in self.receipts:
                text = format_receipt(receipt)
                if receipt["store"].lower() in turn.answer.lower() and related(turn.answer, text):
                    consulted.append(f"{RECEIPTS_SOURCE}#{receipt['id']}")
            grounded = ground(turn.answer, self._allowed_sources(turn), consulted)
            answer = Answer(grounded.text, tuple(grounded.citations), turn,
                            tuple(grounded.removed), sources_added=grounded.added_sources)
            self.history.append({"role": "user", "content": question})
            self.history.append({"role": "assistant", "content": answer.text})
        self.last_answer = answer
        self.log.write(self._record(question, answer))
        return answer

    def _date_note(self) -> str:
        """Today's date and the months the receipts cover, added to every prompt.

        Without it the model treated "this month" as October (the receipts' month) when
        it was December, and reported October's total as "so far this month".
        """
        today = self.today()
        months = [date.fromisoformat(m + "-01").strftime("%B %Y") for m in months_in(self.receipts)]
        return (
            f"\n\n## Today\nToday is {today:%A, %B} {today.day}, {today.year} "
            f"({today.isoformat()}). The receipts cover: {', '.join(months)}.\n"
            "Read 'today', 'this month', 'this week' and 'recently' against today's date. "
            "If no receipt falls in the period the user asks about, say so plainly, for "
            f"example \"You don't have any receipts from {today:%B %Y}; the latest are from "
            f"{months[-1]}.\" Never describe another month's purchases as this month's.\n"
        )

    def _allowed_sources(self, turn: AgentTurn) -> dict[str, str]:
        """Sources the model may cite for this answer: id -> title."""
        allowed = {
            f"{RECEIPTS_SOURCE}#{r['id']}": f"Receipt {r['id']}: {r['store']}, {r['date']}"
            for r in self.receipts
        }
        for step in turn.steps:
            output = step.result.output
            if isinstance(output, SearchOutput):
                allowed.update({h.source_id: f"{h.title} > {h.section}" for h in output.hits})
            elif step.name == "budget_check" and step.result.ok:
                allowed[BUDGET_SOURCE] = "Budget Categories Guide"
        return allowed

    def _record(self, question: str, answer: Answer) -> LogRecord:
        turn = answer.turn
        tools = [
            ToolCallRecord(
                name=s.name, input=s.input, ok=s.result.ok, error=s.result.error,
                output=s.result.output.model_dump(mode="json") if s.result.output else None,
            )
            for s in (turn.steps if turn else ())
        ]
        return LogRecord(
            time=datetime.now(), question=question, answer=answer.text,
            citations=list(answer.citations), removed_citations=list(answer.removed_citations),
            sources_added=answer.sources_added,
            tools=tools, search_check=bool(turn and turn.checked),
            hit_cap=bool(turn and turn.hit_cap), error=answer.error,
        )

    # --- Conversation memory ------------------------------------------------------

    @property
    def turns(self) -> list[dict[str, str]]:
        """The user/assistant messages, without the system message."""
        return turns_only(self.history)

    def reset(self) -> None:
        self.history = self.history[:1]
        self.last_answer = None

    def save(self, name: str) -> tuple[Path, int]:
        """Save the turns; returns (path, number of messages).

        Raises ConversationFileError (bad name) or OSError (can't write).
        """
        path = conversation_path(name, self.conversations_dir)
        save_conversation(self.history, path)
        return path, len(self.turns)

    def load(self, name: str) -> tuple[Path, int]:
        """Replace the turns with a saved conversation, keeping the current system message.

        Raises ConversationFileError; the current conversation is unchanged if it does.
        """
        path = conversation_path(name, self.conversations_dir)
        turns = load_conversation(path)
        self.history = self.history[:1] + [dict(t) for t in turns]
        return path, len(turns)
