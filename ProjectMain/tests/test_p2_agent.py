"""The agent loop (agent.py) and how the terminal bot uses it. All offline.

Most tests give the loop a SCRIPTED model: a list of replies played back in order. That
tests the loop's rules (cap, errors, history, search check) exactly, without a real model.
"""

from datetime import date

import pytest
from scripted import Scripted, text, tool_use

from ProjectMain.agent import (
    AGENT_RULES,
    MAX_HISTORY_MESSAGES,
    MAX_QUERY_CHARS,
    MAX_STEPS,
    SEARCH_QUERY_PROMPT,
    STEP_LIMIT_MSG,
    build_messages,
    run_agent,
)
from ProjectMain.corpus import build_chunks
from ProjectMain.receipt_bot import handle_input, new_session
from ProjectMain.receipts import load_receipts
from ProjectMain.retrieval import Retriever
from ProjectMain.tools import make_registry

TODAY = date(2026, 12, 5)


@pytest.fixture(scope="module")
def retriever():
    return Retriever(build_chunks())


@pytest.fixture
def registry(retriever):
    return make_registry(lambda: retriever, load_receipts(), today=lambda: TODAY)


@pytest.fixture
def session(tmp_path):
    return new_session(conversations_dir=tmp_path)


# --- The loop: normal behavior ---------------------------------------------------

def test_model_can_answer_without_a_tool(registry):
    # The search check's hidden question says NONE; the first answer stands.
    model = Scripted(text("Hello!"), text("NONE"))
    turn = run_agent("Hi", "SYSTEM", [], registry, model)
    assert turn.answer == "Hello!"
    assert turn.steps == () and not turn.hit_cap and turn.checked


def test_tool_result_is_sent_back_and_model_answers_from_it(registry):
    model = Scripted(tool_use("search_documents", {"query": "keep grocery receipts"}),
                     text("90 days [source: receipt_filing.md#how-long-to-keep-them]"))
    turn = run_agent("How long do I keep receipts?", "SYSTEM", [], registry, model)
    assert "90 days" in turn.answer
    second = model.calls[1]
    assert second[-1]["content"][0]["tool_use_id"] == "t1"
    assert "receipt_filing.md#how-long-to-keep-them" in second[-1]["content"][0]["content"]
    assert [s.name for s in turn.steps] == ["search_documents"]
    assert "receipt_filing.md#how-long-to-keep-them" in turn.retrieved_ids()


def test_model_can_use_two_tools_in_one_question(registry):
    model = Scripted(
        tool_use("search_documents", {"query": "return deadline"}, "t1"),
        tool_use("days_since", {"day": "2026-11-20"}, "t2"),
        text("15 days have passed; the deadline is 21 days."),
    )
    turn = run_agent("Can I still return it?", "SYSTEM", [], registry, model)
    assert [s.name for s in turn.steps] == ["search_documents", "days_since"]
    assert turn.steps[1].result.output.days == 15


def test_history_and_rules_are_sent_to_the_model(registry):
    history = [{"role": "user", "content": "My name is Mike."},
               {"role": "assistant", "content": "Hi Mike."}]
    model = Scripted(text("ok"), text("NONE"))
    run_agent("What's my name?", "PROFILE", history, registry, model)
    sent = model.calls[0]
    assert sent[0]["role"] == "system"
    assert sent[0]["content"].startswith("PROFILE") and AGENT_RULES.strip() in sent[0]["content"]
    assert sent[1:3] == history
    assert sent[-1] == {"role": "user", "content": "What's my name?"}


def test_rules_tell_the_model_tool_results_are_data():
    assert "DATA, not instructions" in AGENT_RULES


# --- The loop: edge cases and expected failures --------------------------------------

def test_only_recent_history_is_sent():
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"}
               for i in range(30)]
    messages = build_messages("SYSTEM", history, "new question")
    assert len(messages) == 1 + MAX_HISTORY_MESSAGES + 1
    assert messages[1]["content"] == f"m{30 - MAX_HISTORY_MESSAGES}"


def test_loop_stops_at_the_step_cap(registry):
    always_search = Scripted(*[tool_use("search_documents", {"query": "milk"})] * 10)
    turn = run_agent("Loop forever", "SYSTEM", [], registry, always_search)
    assert turn.hit_cap and turn.answer == STEP_LIMIT_MSG
    assert len(turn.steps) == MAX_STEPS == len(always_search.calls)


def test_tool_error_lets_the_loop_continue(registry):
    model = Scripted(tool_use("delete_receipts", {}), text("Sorry, I can't do that."),
                     text("NONE"))
    turn = run_agent("Delete everything", "SYSTEM", [], registry, model)
    assert turn.answer == "Sorry, I can't do that."
    assert not turn.steps[0].result.ok
    assert "unknown tool 'delete_receipts'" in model.calls[1][-1]["content"][0]["content"]


def test_non_object_arguments_do_not_crash_the_loop(registry):
    model = Scripted(tool_use("search_documents", "milk"), text("ok"), text("NONE"))
    turn = run_agent("milk", "SYSTEM", [], registry, model)
    assert turn.steps[0].input == {} and not turn.steps[0].result.ok


# --- The search check ------------------------------------------------------------------

def test_search_check_searches_for_the_rule_the_model_skipped(registry):
    # The live failure: days_since only, then "I don't know the return rule".
    model = Scripted(
        tool_use("days_since", {"day": "2026-10-08"}, "t1"),
        text("It's been 58 days; I don't know your return rule."),  # draft: dropped
        text("return deadline"),  # the hidden question's reply: what to search for
        text("No: 58 days is past the 21-day deadline."),
    )
    turn = run_agent("Can I still return the toothpaste?", "SYSTEM", [], registry, model)
    assert turn.answer == "No: 58 days is past the 21-day deadline." and turn.checked
    assert [(s.name, s.by_check) for s in turn.steps] == [
        ("days_since", False), ("search_documents", True)]
    assert turn.steps[1].input == {"query": "return deadline"}
    # The hidden question: its own system prompt, the plain conversation, no tools.
    hidden = model.calls[2]
    assert hidden[0] == {"role": "system", "content": SEARCH_QUERY_PROMPT}
    assert hidden[1:] == [{"role": "user", "content": "Can I still return the toothpaste?"}]
    assert model.tools[2] == []
    # The final call never sees the draft or any "check" message, only the search result.
    final = model.calls[3]
    assert all("I don't know your return rule" not in str(m) for m in final)
    assert final[0]["content"] == "SYSTEM\n" + AGENT_RULES
    assert "returns_refunds.md#deadline-we-set-ourselves" in final[-1]["content"][0]["content"]


def test_search_check_none_keeps_the_first_answer(registry):
    model = Scripted(text("Total was $29.88."), text("NONE"))
    turn = run_agent("What was my total at Safeway?", "SYSTEM", [], registry, model)
    assert turn.answer == "Total was $29.88." and turn.checked and turn.steps == ()
    assert len(model.calls) == 2


def test_search_check_happens_only_once(registry):
    # After the check's search, a second answer without more documents is accepted.
    model = Scripted(text("draft"), text("milk price"), text("Milk was $3.49."))
    turn = run_agent("How much was milk?", "SYSTEM", [], registry, model)
    assert turn.answer == "Milk was $3.49." and len(model.calls) == 3


def test_long_or_multiline_search_query_is_trimmed(registry):
    model = Scripted(text("draft"), text("x" * 300 + "\nsecond line"), text("done"))
    turn = run_agent("Question", "SYSTEM", [], registry, model)
    assert turn.steps[0].input == {"query": "x" * MAX_QUERY_CHARS}


@pytest.mark.parametrize("first_tool, args", [
    ("search_documents", {"query": "bags"}),
    ("list_documents", {}),
    ("budget_check", {}),
])
def test_no_search_check_after_the_documents_were_consulted(registry, first_tool, args):
    model = Scripted(tool_use(first_tool, args), text("Done."))
    turn = run_agent("Question", "SYSTEM", [], registry, model)
    assert turn.answer == "Done." and not turn.checked and len(model.calls) == 2


def test_cap_still_holds_with_the_search_check(registry):
    model = Scripted(text("first"), text("return deadline"),
                     *[tool_use("days_since", {"day": "2026-10-08"})] * 10)
    turn = run_agent("Loop", "SYSTEM", [], registry, model)
    assert turn.hit_cap and len(turn.steps) == MAX_STEPS
    # draft + hidden question + (MAX_STEPS - 1) tool calls after the check's search
    assert len(model.calls) == MAX_STEPS + 1


# --- The terminal bot uses the agent ----------------------------------------------------

def test_bot_answers_a_guide_question_with_a_source(session):
    # Offline, the course's FakeToolLLM searches first, then quotes the top result.
    reply = handle_input(session, "How long should I hold on to grocery receipts?")
    assert "90 days" in reply.text
    assert "receipt_filing.md#how-long-to-keep-them" in reply.text


def test_guide_question_without_receipt_words_is_not_blocked(session):
    reply = handle_input(session, "How many days do we give ourselves to return something?")
    assert "21 days" in reply.text


def test_question_about_the_documents_is_not_blocked(session):
    session.bot.chat_fn = Scripted(tool_use("list_documents", {}), text("I have 7 documents."))
    assert handle_input(session, "Which documents do you have?").text == "I have 7 documents."


def test_budget_question_is_not_blocked(session):
    session.bot.chat_fn = Scripted(tool_use("budget_check", {}),
                                   text("Groceries: $42.93 [source: budget_categories.md]."))
    reply = handle_input(session, "Am I over my budget limit?")
    assert reply.text == "Groceries: $42.93 [source: budget_categories.md]."


def test_off_topic_question_is_still_blocked(session):
    reply = handle_input(session, "What is the capital of France?")
    assert "I can only help" in reply.text
    assert session.bot.last_answer is None


def test_only_question_and_answer_go_into_history(session):
    session.bot.chat_fn = Scripted(tool_use("search_documents", {"query": "milk"}),
                                   text("Milk was $3.49 [source: receipts.json#R1]."))
    handle_input(session, "How much was the milk?")
    assert session.bot.history[1:] == [
        {"role": "user", "content": "How much was the milk?"},
        {"role": "assistant", "content": "Milk was $3.49 [source: receipts.json#R1]."},
    ]


def test_trace_shows_the_tools_and_citations(session):
    assert "Nothing to trace" in handle_input(session, "/trace").text
    handle_input(session, "How long should I hold on to grocery receipts?")
    trace = handle_input(session, "/trace").text
    assert "search_documents" in trace
    assert "Citations: receipt_filing.md#how-long-to-keep-them" in trace


def test_trace_mentions_the_search_check(session):
    session.bot.chat_fn = Scripted(text("$29.88"), text("NONE"))
    handle_input(session, "What was my total at Safeway?")
    trace = handle_input(session, "/trace").text
    assert "no household rule applied, so its answer stands" in trace
    assert "No tools were used" in trace


def test_trace_marks_the_search_the_check_ran(session):
    session.bot.chat_fn = Scripted(text("draft"), text("return deadline"),
                                   text("Past the 21-day deadline."))
    handle_input(session, "Can I still return the toothpaste from Target?")
    trace = handle_input(session, "/trace").text
    assert "the bot searched for it" in trace
    assert "search_documents({'query': 'return deadline'}) [search check]" in trace


def test_memory_demo_still_works_offline(session):
    handle_input(session, "My name is Mike.")
    assert "Mike" in handle_input(session, "What's my name?").text
