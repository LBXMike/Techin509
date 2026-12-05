"""ReceiptChatBot: grounded answers with citations, conversation logging, failures.

All offline: the model is either the course's scripted FakeToolLLM or a Scripted list.
"""

import json

import pytest
from scripted import Scripted, broken_model, text, tool_use

from ProjectMain.chatbot import ReceiptChatBot
from ProjectMain.citations import ground


@pytest.fixture
def bot(tmp_path):
    return ReceiptChatBot(conversations_dir=tmp_path / "conversations", log_dir=tmp_path / "logs")


# --- Normal behavior: one component runs the whole conversation ----------------------------

def test_ask_returns_a_grounded_answer_with_citations(bot):
    # Offline FakeToolLLM: searches with the question, then quotes the top result.
    answer = bot.ask("How long should I keep grocery receipts?")
    assert answer.ok and "90 days" in answer.text
    assert [c.source_id for c in answer.citations] == ["receipt_filing.md#how-long-to-keep-them"]
    assert answer.citations[0].title == "Receipt Filing Guide > How long to keep them"


def test_ask_remembers_the_conversation(bot):
    bot.ask("My name is Mike.")
    assert "Mike" in bot.ask("What's my name?").text
    assert len(bot.turns) == 4


def test_save_and_load_through_the_bot(bot, tmp_path):
    bot.ask("How long should I keep grocery receipts?")
    path, count = bot.save("check")
    assert count == 2 and path.exists()
    fresh = ReceiptChatBot(conversations_dir=tmp_path / "conversations", log_dir=tmp_path / "l2")
    assert fresh.load("check")[1] == 2 and fresh.turns == bot.turns


def test_reset_clears_the_turns_but_keeps_the_profile(bot):
    bot.ask("How long should I keep grocery receipts?")
    bot.reset()
    assert bot.turns == [] and bot.history[0]["role"] == "system" and bot.last_answer is None


# --- Citations: only sources the bot actually saw ------------------------------------------

def test_made_up_citation_is_removed(bot):
    bot.chat_fn = Scripted(
        tool_use("search_documents", {"query": "return deadline"}),
        text("21 days [source: returns_refunds.md#deadline-we-set-ourselves] "
             "[source: store_policy.md#returns]."),
    )
    answer = bot.ask("What is our return deadline?")
    assert answer.removed_citations == ("store_policy.md#returns",)
    assert "store_policy" not in answer.text
    assert answer.text == "21 days [source: returns_refunds.md#deadline-we-set-ourselves]."


def test_receipt_citations_are_always_allowed(bot):
    bot.chat_fn = Scripted(text("Milk was $3.49 [source: receipts.json#R1]."), text("NONE"))
    answer = bot.ask("How much was the milk at Walmart?")
    assert [c.source_id for c in answer.citations] == ["receipts.json#R1"]
    assert answer.citations[0].title == "Receipt R1: Walmart, 2026-10-01"


def test_uncited_answer_gets_the_sources_it_consulted(bot):
    bot.chat_fn = Scripted(tool_use("search_documents", {"query": "reusable bags car"}),
                           text("Keep six bags in the car."))
    answer = bot.ask("How many bags should be in the car?")
    assert answer.text == ("Keep six bags in the car.\n\n"
                           "Sources consulted: [source: shopping_routine.md#bags]")
    assert answer.sources_added and bot.log.records()[0].sources_added


def test_sources_line_lists_only_the_best_match_of_each_search(bot):
    # Live run: listing every hit showed "bags" and "raw poultry" for a receipt-keeping answer.
    bot.chat_fn = Scripted(tool_use("search_documents", {"query": "keep grocery receipts"}, "t1"),
                           tool_use("search_documents", {"query": "return deadline"}, "t2"),
                           text("Keep grocery receipts for 90 days; the return deadline is 21 days."))
    answer = bot.ask("Should I keep my receipt?")
    assert [c.source_id for c in answer.citations] == [
        "receipt_filing.md#how-long-to-keep-them", "returns_refunds.md#deadline-we-set-ourselves"]


def test_uncited_receipt_answer_gets_that_receipt_as_source(bot):
    # Scope fix: when the search check keeps an uncited receipt answer, name the receipt.
    bot.chat_fn = Scripted(text("The dish soap at Safeway was $3.49 on 2026-10-15."), text("NONE"))
    answer = bot.ask("How much was the dish soap at Safeway?")
    assert answer.text.endswith("Sources consulted: [source: receipts.json#R3]")
    assert [c.title for c in answer.citations] == ["Receipt R3: Safeway, 2026-10-15"]


def test_answer_saying_no_receipts_gets_no_receipt_source(bot):
    bot.chat_fn = Scripted(text("You don't have any receipts from December 2026."), text("NONE"))
    assert bot.ask("What did I buy this month?").citations == ()


def test_clarifying_question_gets_no_sources_line(bot):
    # Scope check: "How much was this item?" got an unrelated budget_categories source.
    bot.chat_fn = Scripted(tool_use("search_documents", {"query": "split tax mixed receipt"}),
                           text("Which item do you mean? Tell me the store or the name."))
    answer = bot.ask("How much was this item?")
    assert answer.text == "Which item do you mean? Tell me the store or the name."
    assert not answer.sources_added and answer.citations == ()


def test_sources_line_skips_a_search_the_answer_did_not_use(bot):
    bot.chat_fn = Scripted(tool_use("search_documents", {"query": "reusable bags car"}, "t1"),
                           tool_use("search_documents", {"query": "keep grocery receipts"}, "t2"),
                           text("Keep grocery receipts for 90 days."))
    answer = bot.ask("How long do I keep grocery receipts?")
    assert [c.source_id for c in answer.citations] == ["receipt_filing.md#how-long-to-keep-them"]


# --- Today's date is in every prompt --------------------------------------------------------

def test_prompt_tells_the_model_today_and_the_receipt_months(tmp_path):
    from datetime import date
    model = Scripted(text("No receipts from December 2026."), text("NONE"))
    bot = ReceiptChatBot(chat_fn=model, today=lambda: date(2026, 12, 5),
                         conversations_dir=tmp_path, log_dir=tmp_path / "logs")
    bot.ask("What did I buy this month?")
    system = model.calls[0][0]["content"]
    assert "Today is Saturday, December 5, 2026 (2026-12-05)" in system
    assert "The receipts cover: October 2026." in system
    assert "Never describe another month's purchases as this month's." in system
    # The date is added per question, never saved into the conversation history.
    assert "Today is" not in bot.history[0]["content"]


# --- Receipts can live outside the repo (RECEIPTS_PATH) --------------------------------------

def test_receipts_path_from_env(monkeypatch, tmp_path):
    import json

    from ProjectMain.receipts import load_receipts
    mine = tmp_path / "my_receipts.json"
    receipt = dict(load_receipts()[0], id="M1", store="Corner Shop")
    mine.write_text(json.dumps({"receipts": [receipt]}), encoding="utf-8")
    monkeypatch.setenv("RECEIPTS_PATH", str(mine))
    bot = ReceiptChatBot(conversations_dir=tmp_path, log_dir=tmp_path / "logs")
    assert [r["store"] for r in bot.receipts] == ["Corner Shop"]
    assert "Corner Shop" in bot.system_prompt


def test_missing_receipts_path_is_a_clear_error(monkeypatch, tmp_path):
    from ProjectMain.receipts import ReceiptDataError
    monkeypatch.setenv("RECEIPTS_PATH", str(tmp_path / "nope.json"))
    with pytest.raises(ReceiptDataError, match="Receipts file not found"):
        ReceiptChatBot(conversations_dir=tmp_path, log_dir=tmp_path / "logs")


def test_inline_citation_is_not_marked_as_added(bot):
    bot.chat_fn = Scripted(tool_use("search_documents", {"query": "reusable bags car"}),
                           text("Six [source: shopping_routine.md#bags]."))
    assert not bot.ask("How many bags?").sources_added


def test_budget_answer_may_cite_the_budget_guide(bot):
    bot.chat_fn = Scripted(tool_use("budget_check", {}),
                           text("Groceries $42.93 of $420 [source: budget_categories.md]."))
    answer = bot.ask("How is my grocery budget?")
    assert [c.source_id for c in answer.citations] == ["budget_categories.md"]


def test_uncited_budget_answer_gets_the_budget_guide_as_source(bot):
    # Live run: the model answered a budget question without citing anything.
    bot.chat_fn = Scripted(tool_use("budget_check", {}), text("You're within budget."))
    answer = bot.ask("Am I over budget?")
    assert answer.text.endswith("Sources consulted: [source: budget_categories.md]")


@pytest.mark.parametrize("answer, allowed, kept, removed", [
    ("A [source: a, b].", {"a": ""}, ["a"], ["b"]),
    ("A [Source:a; b]", {"a": "", "b": ""}, ["a", "b"], []),
    ("A [source: ] B", {}, [], []),
    ("No citations here.", {"a": ""}, [], []),
])
def test_ground_edge_cases(answer, allowed, kept, removed):
    result = ground(answer, allowed, consulted=[])
    assert [c.source_id for c in result.citations] == kept and result.removed == removed
    assert not result.added_sources


def test_no_sources_line_when_nothing_was_found():
    assert ground("I don't know.", {}, consulted=[]).text == "I don't know."


# --- Logging: every question is one JSON line ------------------------------------------------

def test_every_question_is_logged_with_tools_and_citations(bot):
    bot.chat_fn = Scripted(
        tool_use("search_documents", {"query": "return deadline"}, "t1"),
        tool_use("days_since", {"day": "2026-10-08"}, "t2"),
        text("Too late: 21-day rule [source: returns_refunds.md#deadline-we-set-ourselves]."),
    )
    bot.ask("Can I still return the toothpaste?")
    [record] = bot.log.records()
    assert record.question == "Can I still return the toothpaste?"
    assert record.answer.startswith("Too late")
    assert [t.name for t in record.tools] == ["search_documents", "days_since"]
    assert record.tools[0].output["hits"][0]["source_id"] == \
        "returns_refunds.md#deadline-we-set-ourselves"
    assert [c.source_id for c in record.citations] == ["returns_refunds.md#deadline-we-set-ourselves"]
    assert record.error is None


def test_log_is_one_json_object_per_line(bot):
    bot.ask("How long should I keep grocery receipts?")
    bot.ask("My name is Mike.")
    lines = bot.log.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and all(isinstance(json.loads(line), dict) for line in lines)


def test_log_never_contains_the_system_prompt(bot):
    bot.ask("How long should I keep grocery receipts?")
    assert bot.system_prompt[:60] not in bot.log.path.read_text(encoding="utf-8")


def test_logging_failure_does_not_stop_the_bot(bot, tmp_path):
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x")  # a FILE where the log folder should be
    bot.log.path = blocker / "log.jsonl"
    answer = bot.ask("How long should I keep grocery receipts?")
    assert answer.ok and "90 days" in answer.text
    assert bot.log.failed and "could not write" in bot.log.failed


# --- Expected failure: a model that can't be reached ----------------------------------------

class FakeAuthError(Exception):
    status_code = 401


@pytest.mark.parametrize("error, expected", [
    (ModuleNotFoundError("No module named 'openai'", name="openai"), r".venv\Scripts\python"),
    (FakeAuthError("Incorrect API key"), "key was rejected (401)"),
    (ConnectionError("network down"), "ConnectionError: network down"),
])
def test_model_failure_gives_a_message_not_a_crash(bot, error, expected):
    bot.chat_fn = broken_model(error)
    answer = bot.ask("How much was the milk at Walmart?")
    assert not answer.ok and expected in answer.text
    assert bot.turns == []  # the failed question was not saved
    [record] = bot.log.records()
    assert record.error and record.question == "How much was the milk at Walmart?"
