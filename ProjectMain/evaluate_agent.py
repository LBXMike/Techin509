"""Run the agent test set (eval/agent_cases.json) against the REAL model and score it.

    .venv\\Scripts\\python -m ProjectMain.evaluate_agent            # 1 run per question
    .venv\\Scripts\\python -m ProjectMain.evaluate_agent --runs 3   # models vary: repeat
    .venv\\Scripts\\python -m ProjectMain.evaluate_agent --cases agent_cases_final.json

Each question goes through handle_input() in a fresh session, exactly as a user would
type it. Checks per answer:
- searched: did the bot call search_documents at all?
- found:    did some search return the expected guide section, and was the expected
            tool (if the case names one, e.g. budget_check) called?
- correct:  does the answer contain the expected fact?
- cited:    does the answer carry at least one citation that passed the check?
- inline:   did the MODEL cite (not just the automatic "Sources consulted:" line)?
Plus model calls and seconds per question, model failures (errors instead of answers),
and leaks (the hidden search-check message showing in the answer). A case may also
list `answer_not`: words the answer must not contain.

Works with any backend in .env, including a local model:  set RIBOT_LLM=ollama first.
Plus the number of model calls, to see what each answer costs.

Needs an API key: offline, the scripted FakeToolLLM always searches, so the scores
would say nothing about the model's choices.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from pathlib import Path

from ribot.config import get_settings

from .agent import backend_name
from .receipt_bot import handle_input, new_session

EVAL_DIR = Path(__file__).resolve().parent / "eval"

# Signs that the hidden search-check message leaked into the answer the user sees.
LEAK = re.compile(
    r"^I still\b|receipts alone|don't need to search|do not need to search|without searching"
    r"|this check|searched the (household )?documents",
    re.IGNORECASE,
)
CASES_PATH = EVAL_DIR / "agent_cases.json"


def load_cases(path: Path = CASES_PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def run_case(case: dict, folder: Path) -> dict:
    """Ask one question in a fresh session; return what happened."""
    session = new_session(conversations_dir=folder, log_dir=folder / "logs")
    calls = 0
    real_chat = session.bot.chat_fn

    def counting_chat(messages, declarations):
        nonlocal calls
        calls += 1
        return real_chat(messages, declarations)

    session.bot.chat_fn = counting_chat
    started = time.perf_counter()
    answer = handle_input(session, case["question"]).text
    seconds = time.perf_counter() - started
    last = session.bot.last_answer
    steps = last.turn.steps if last and last.turn else ()
    searches = [s for s in steps if s.name == "search_documents"]
    source_ok = case["source"] is None or any(
        f"[source: {case['source']}]" in s.result.content() for s in searches
    )
    tool_ok = "tool" not in case or any(s.name == case["tool"] and s.result.ok for s in steps)
    return {
        "id": case["id"],
        "kind": case["kind"],
        "searched": bool(searches),
        "found": source_ok and tool_ok,
        "correct": any(want.lower() in answer.lower() for want in case["answer_has"])
        and not any(bad.lower() in answer.lower() for bad in case.get("answer_not", [])),
        "leak": bool(LEAK.search(answer)),
        "cited": bool(last and last.citations),
        "inline": bool(last and last.citations and not last.sources_added),
        "removed": len(last.removed_citations) if last else 0,
        "calls": calls,
        "seconds": seconds,
        "failed": bool(last and last.error),
        "answer": " ".join(answer.split()),
    }


def summarize(results: list[dict]) -> str:
    lines = []
    for kind in ("receipt+rule", "rule", "budget", "receipt", "date", "clarify"):
        rows = [r for r in results if r["kind"] == kind]
        if not rows:
            continue
        n = len(rows)
        lines.append(
            f"{kind:<13} n={n:<3} searched {sum(r['searched'] for r in rows)}/{n}  "
            f"found {sum(r['found'] for r in rows)}/{n}  "
            f"correct {sum(r['correct'] for r in rows)}/{n}  "
            f"cited {sum(r['cited'] for r in rows)}/{n} (inline {sum(r['inline'] for r in rows)})  "
            f"model calls {sum(r['calls'] for r in rows) / n:.1f}  "
            f"{sum(r['seconds'] for r in rows) / n:.1f} s per question"
        )
    total = len(results)
    lines.append(f"{'all':<13} n={total:<3} correct {sum(r['correct'] for r in results)}/{total}  "
                 f"made-up citations removed: {sum(r['removed'] for r in results)}  "
                 f"model failures: {sum(r['failed'] for r in results)}  "
                 f"leaks: {sum(r['leak'] for r in results)}  "
                 f"{sum(r['seconds'] for r in results) / max(total, 1):.1f} s per question")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    settings = get_settings()
    if not settings.has_key and settings.llm_backend != "ollama":
        print("Needs a real model: an API key in .env, or RIBOT_LLM=ollama "
              "(offline, the scripted model always searches).")
        return 2
    print(f"Model: {backend_name()}\n")
    runs = int(argv[argv.index("--runs") + 1]) if "--runs" in argv else 1
    cases_path = EVAL_DIR / argv[argv.index("--cases") + 1] if "--cases" in argv else CASES_PATH
    results = []
    with tempfile.TemporaryDirectory() as folder:
        for run in range(1, runs + 1):
            for case in load_cases(cases_path):
                r = run_case(case, Path(folder))
                results.append(r)
                marks = "".join(
                    "Y" if r[k] else "-" for k in ("searched", "found", "correct", "cited", "inline")
                )
                leak = " LEAK" if r["leak"] else ""
                print(f"run {run} {r['id']} {marks}{leak} calls={r['calls']} {r['seconds']:4.1f}s  "
                      f"{r['answer'][:110]}")
    print("\n(marks: searched / found the expected section or tool / answer correct / cited / cited inline)\n")
    print(summarize(results))
    return 0


if __name__ == "__main__":  # `python -m ProjectMain.evaluate_agent`
    raise SystemExit(main(sys.argv[1:]))
