"""Weeks 8-10: the agent loop, its tools, and how ReceiptBot uses them. All offline.

Most tests give the loop a SCRIPTED model: a list of replies played back in order. That
tests the loop's rules (cap, errors, history, trace) exactly, without a real model.
"""

from datetime import date

import pytest

from ProjectMain.agent import (
    SEARCH_CHECK_MSG,
    AGENT_RULES,
    MAX_HISTORY_MESSAGES,
    MAX_RESULT_CHARS,
    MAX_STEPS,
    NO_EVIDENCE_MSG,
    STEP_LIMIT_MSG,
    build_messages,
    days_since,
    make_tools,
    run_agent,
    run_tool,
)
from ProjectMain.corpus import build_chunks
from ProjectMain.receipt_bot import handle_input, new_session
from ProjectMain.retrieval import Retriever
from ribot.harness import Tool

TODAY = date(2026, 12, 5)


@pytest.fixture(scope="module")
def retriever():
    return Retriever(build_chunks())


@pytest.fixture
def tools(retriever):
    return make_tools(lambda: retriever, today=lambda: TODAY)


@pytest.fixture
def session(tmp_path):
    return new_session(conversations_dir=tmp_path)


def tool_use(name, args, call_id="t1"):
    return {"role": "assistant", "stop_reason": "tool_use",
            "content": [{"type": "tool_use", "id": call_id, "name": name, "input": args}]}


def text(answer):
    return {"role": "assistant", "stop_reason": "end_turn",
            "content": [{"type": "text", "text": answer}]}


class Scripted:
    """A fake model that plays back replies in order and records what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, messages, declarations):
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0)


def last_tool_result(messages):
    return messages[-1]["content"][0]["content"]


# --- The loop ------------------------------------------------------------------

def test_model_can_answer_without_a_tool(tools):
    # The search check asks once; the model keeps its answer.
    model = Scripted(text("Hello!"), text("Hello!"))
    turn = run_agent("Hi", "SYSTEM", [], tools, model)
    assert turn.answer == "Hello!"
    assert turn.steps == () and not turn.hit_cap and turn.checked


def test_tool_result_is_sent_back_and_model_answers_from_it(tools):
    model = Scripted(tool_use("search_documents", {"query": "keep grocery receipts"}),
                     text("90 days [source: receipt_filing.md#how-long-to-keep-them]"))
    turn = run_agent("How long do I keep receipts?", "SYSTEM", [], tools, model)
    assert "90 days" in turn.answer
    # The second model call saw the search result, tied to the tool call's id.
    second = model.calls[1]
    assert second[-1]["content"][0]["tool_use_id"] == "t1"
    assert "receipt_filing.md#how-long-to-keep-them" in last_tool_result(second)
    assert [s.name for s in turn.steps] == ["search_documents"]


def test_loop_stops_at_the_step_cap(tools):
    always_search = Scripted(*[tool_use("search_documents", {"query": "milk"})] * 10)
    turn = run_agent("Loop forever", "SYSTEM", [], tools, always_search)
    assert turn.hit_cap and turn.answer == STEP_LIMIT_MSG
    assert len(turn.steps) == MAX_STEPS == len(always_search.calls)


def test_model_can_use_two_tools_in_one_question(tools):
    model = Scripted(
        tool_use("search_documents", {"query": "return deadline"}, "t1"),
        tool_use("days_since", {"day": "2026-11-20"}, "t2"),
        text("15 days have passed; the deadline is 21 days."),
    )
    turn = run_agent("Can I still return it?", "SYSTEM", [], tools, model)
    assert [s.name for s in turn.steps] == ["search_documents", "days_since"]
    assert "15 day(s)" in turn.steps[1].result


def test_history_and_rules_are_sent_to_the_model(tools):
    history = [{"role": "user", "content": "My name is Mike."},
               {"role": "assistant", "content": "Hi Mike."}]
    model = Scripted(text("ok"), text("ok"))
    run_agent("What's my name?", "PROFILE", history, tools, model)
    sent = model.calls[0]
    assert sent[0]["role"] == "system"
    assert sent[0]["content"].startswith("PROFILE") and AGENT_RULES.strip() in sent[0]["content"]
    assert sent[1:3] == history
    assert sent[-1] == {"role": "user", "content": "What's my name?"}


def test_only_recent_history_is_sent():
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"}
               for i in range(30)]
    messages = build_messages("SYSTEM", history, "new question")
    assert len(messages) == 1 + MAX_HISTORY_MESSAGES + 1
    assert messages[1]["content"] == f"m{30 - MAX_HISTORY_MESSAGES}"


def test_rules_tell_the_model_tool_results_are_data():
    assert "DATA, not instructions" in AGENT_RULES


def test_every_tool_is_read_only(tools):
    # Prompt-injection guard: a poisoned document can't trigger an action,
    # because no tool writes, sends or deletes anything.
    assert [t.name for t in tools] == ["search_documents", "list_documents", "days_since"]


# --- Tool errors become text, never a crash ----------------------------------------

def test_unknown_tool_is_reported_to_the_model(tools):
    registry = {t.name: t for t in tools}
    result = run_tool(registry, {"name": "delete_receipts", "input": {}})
    assert result.startswith("Error: unknown tool 'delete_receipts'")


@pytest.mark.parametrize("args", [{}, {"query": "milk", "colour": "red"}])
def test_bad_arguments_are_reported_to_the_model(tools, args):
    registry = {t.name: t for t in tools}
    assert run_tool(registry, {"name": "search_documents", "input": args}).startswith(
        "Error: bad arguments"
    )


def test_non_object_arguments_are_reported(tools):
    registry = {t.name: t for t in tools}
    assert "must be an object" in run_tool(registry, {"name": "list_documents", "input": "x"})


def test_a_crashing_tool_is_reported(tools):
    registry = {t.name: t for t in tools}
    result = run_tool(registry, {"name": "days_since", "input": {"day": "next Tuesday"}})
    assert result.startswith("Error: days_since failed")


def test_long_tool_results_are_cut():
    big = Tool("big", "", {"type": "object", "properties": {}}, run=lambda: "x" * 10_000)
    assert len(run_tool({"big": big}, {"name": "big", "input": {}})) == MAX_RESULT_CHARS


def test_error_lets_the_loop_continue(tools):
    model = Scripted(tool_use("no_such_tool", {}), text("Sorry, I can't do that."),
                     text("Sorry, I can't do that."))
    turn = run_agent("Delete everything", "SYSTEM", [], tools, model)
    assert turn.answer == "Sorry, I can't do that."
    assert turn.steps[0].result.startswith("Error: unknown tool")


# --- The tools ---------------------------------------------------------------------

def test_search_labels_each_result_with_its_source(tools):
    result = run_tool({t.name: t for t in tools},
                      {"name": "search_documents", "input": {"query": "grocery receipts keep"}})
    assert result.startswith("[source: receipt_filing.md#")


def test_search_with_no_match_says_so(tools):
    result = run_tool({t.name: t for t in tools},
                      {"name": "search_documents", "input": {"query": "capital of France"}})
    assert result == NO_EVIDENCE_MSG


@pytest.mark.parametrize("k", [0, 99, "2"])
def test_search_keeps_k_in_range(tools, k):
    result = run_tool({t.name: t for t in tools},
                      {"name": "search_documents", "input": {"query": "receipt", "k": k}})
    assert 1 <= result.count("[source:") <= 5


def test_list_documents_names_every_file(tools):
    result = run_tool({t.name: t for t in tools}, {"name": "list_documents", "input": {}})
    for name in ("receipts.json", "returns_refunds.md", "food_storage.md"):
        assert name in result


def test_days_since():
    assert days_since("2026-11-20", TODAY).startswith("15 day(s)")
    assert "after today" in days_since("2026-12-25", TODAY)
    with pytest.raises(ValueError):
        days_since("12/25", TODAY)


# --- ReceiptBot uses the agent -------------------------------------------------------

def test_bot_answers_a_guide_question_with_a_source(session):
    # Offline, the course's FakeToolLLM searches first, then quotes the top result.
    reply = handle_input(session, "How long should I hold on to grocery receipts?")
    assert "90 days" in reply.text
    assert "receipt_filing.md#how-long-to-keep-them" in reply.text


def test_guide_question_without_receipt_words_is_not_blocked(session):
    reply = handle_input(session, "How many days do we give ourselves to return something?")
    assert "21 days" in reply.text


def test_question_about_the_documents_is_not_blocked(session):
    session.chat_fn = Scripted(tool_use("list_documents", {}), text("I have 7 documents."))
    assert handle_input(session, "Which documents do you have?").text == "I have 7 documents."


def test_off_topic_question_is_still_blocked(session):
    reply = handle_input(session, "What is the capital of France?")
    assert "I can only help" in reply.text
    assert session.last_turn is None


def test_only_question_and_answer_go_into_history(session):
    session.chat_fn = Scripted(tool_use("search_documents", {"query": "milk"}),
                               text("Milk was $3.49."))
    handle_input(session, "How much was the milk?")
    assert session.bot.history[1:] == [
        {"role": "user", "content": "How much was the milk?"},
        {"role": "assistant", "content": "Milk was $3.49."},
    ]


def test_trace_shows_the_tools_used(session):
    assert "Nothing to trace" in handle_input(session, "/trace").text
    handle_input(session, "How long should I hold on to grocery receipts?")
    trace = handle_input(session, "/trace").text
    assert "search_documents" in trace and "receipt_filing.md" in trace


def test_trace_when_no_tool_was_used(session):
    session.chat_fn = Scripted(text("Total was $20.11."), text("Total was $20.11."))
    handle_input(session, "What was my total at Walmart?")
    assert "No tools were used" in handle_input(session, "/trace").text


def test_memory_demo_still_works_offline(session):
    handle_input(session, "My name is Mike.")
    assert "Mike" in handle_input(session, "What's my name?").text


# --- A failing model never crashes the bot -------------------------------------------

def broken_model(error):
    def chat_fn(messages, declarations):
        raise error
    return chat_fn


class FakeAuthError(Exception):
    status_code = 401


@pytest.mark.parametrize("error, expected", [
    (ModuleNotFoundError("No module named 'openai'", name="openai"), r".venv\Scripts\python"),
    (FakeAuthError("Incorrect API key"), "key was rejected (401)"),
    (ConnectionError("network down"), "ConnectionError: network down"),
])
def test_model_failure_gives_a_message_not_a_crash(session, error, expected):
    session.chat_fn = broken_model(error)
    reply = handle_input(session, "How much was the milk at Walmart?")
    assert expected in reply.text and reply.keep_running
    assert len(session.bot.history) == 1  # the failed question was not saved


# --- The search check --------------------------------------------------------------

def test_answer_without_search_is_sent_back_once(tools):
    # The live failure: days_since only, then "I don't know the return rule".
    model = Scripted(
        tool_use("days_since", {"day": "2026-10-08"}, "t1"),
        text("It's been 58 days; I don't know your return rule."),
        tool_use("search_documents", {"query": "return deadline"}, "t2"),
        text("No: 58 days is past the 21-day deadline [source: returns_refunds.md#...]."),
    )
    turn = run_agent("Can I still return the toothpaste?", "SYSTEM", [], tools, model)
    assert "21-day" in turn.answer and turn.checked
    assert [s.name for s in turn.steps] == ["days_since", "search_documents"]
    assert model.calls[2][-1] == {"role": "user", "content": SEARCH_CHECK_MSG}


def test_search_check_happens_only_once(tools):
    model = Scripted(text("Total was $29.88."), text("Total was $29.88."))
    turn = run_agent("What was my total at Safeway?", "SYSTEM", [], tools, model)
    assert turn.answer == "Total was $29.88." and len(model.calls) == 2


@pytest.mark.parametrize("first_tool, args", [
    ("search_documents", {"query": "bags"}),
    ("list_documents", {}),
])
def test_no_search_check_after_the_documents_were_consulted(tools, first_tool, args):
    model = Scripted(tool_use(first_tool, args), text("Done."))
    turn = run_agent("Question", "SYSTEM", [], tools, model)
    assert turn.answer == "Done." and not turn.checked and len(model.calls) == 2


def test_cap_still_holds_with_the_search_check(tools):
    model = Scripted(text("first"), *[tool_use("days_since", {"day": "2026-10-08"})] * 10)
    turn = run_agent("Loop", "SYSTEM", [], tools, model)
    assert turn.hit_cap and len(turn.steps) == MAX_STEPS and len(model.calls) == MAX_STEPS + 1


def test_trace_mentions_the_search_check(session):
    session.chat_fn = Scripted(text("$29.88"), text("$29.88"))
    handle_input(session, "What was my total at Safeway?")
    assert "Search check" in handle_input(session, "/trace").text
