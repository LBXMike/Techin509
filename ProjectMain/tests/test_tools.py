"""Typed tool schemas, the tool registry, and the budget_check tool. All offline.

Grouped by what the rubric asks for: normal behavior, edge cases, expected failures.
"""

from datetime import date

import pytest

from ProjectMain.budget import (
    UNCATEGORIZED,
    BudgetError,
    category_of,
    read_limits,
    spending_by_category,
)
from ProjectMain.corpus import build_chunks
from ProjectMain.receipts import load_receipts
from ProjectMain.retrieval import Retriever
from ProjectMain.tools import (
    MAX_RESULT_CHARS,
    BudgetOutput,
    DaysSinceOutput,
    NoInput,
    SearchInput,
    SearchOutput,
    Tool,
    ToolOutput,
    ToolRegistry,
    make_registry,
)

TODAY = date(2026, 12, 5)


@pytest.fixture(scope="module")
def registry():
    retriever = Retriever(build_chunks())
    return make_registry(lambda: retriever, load_receipts(), today=lambda: TODAY)


class Text(ToolOutput):
    value: str

    def render(self) -> str:
        return self.value


def text_tool(name="t", run=lambda args: Text(value="ok"), read_only=True):
    return Tool(name, "test tool", NoInput, Text, run, read_only)


# --- Normal behavior --------------------------------------------------------------------

def test_registry_holds_the_retriever_and_the_offline_tools(registry):
    assert registry.names() == ["search_documents", "list_documents", "days_since",
                                "budget_check"]


def test_declarations_are_generated_from_the_input_types(registry):
    search = registry.declarations()[0]
    assert search["input_schema"] == SearchInput.model_json_schema()
    assert search["input_schema"]["required"] == ["query"]
    assert search["input_schema"]["additionalProperties"] is False


def test_search_returns_typed_hits_with_sources(registry):
    result = registry.dispatch("search_documents", {"query": "return deadline"})
    assert result.ok and isinstance(result.output, SearchOutput)
    assert result.output.hits[0].source_id == "returns_refunds.md#deadline-we-set-ourselves"
    assert result.content().startswith("[source: returns_refunds.md#deadline-we-set-ourselves]")


def test_days_since_returns_a_typed_number(registry):
    result = registry.dispatch("days_since", {"day": "2026-10-08"})
    assert isinstance(result.output, DaysSinceOutput) and result.output.days == 58


def test_list_documents_names_every_file(registry):
    content = registry.dispatch("list_documents", {}).content()
    for name in ("receipts.json", "returns_refunds.md", "budget_categories.md"):
        assert name in content


def test_budget_check_adds_up_each_category(registry):
    # Worked out by hand from data/receipts/receipts.json (October 2026, before tax).
    result = registry.dispatch("budget_check", {"month": "2026-10"})
    assert isinstance(result.output, BudgetOutput)
    by_name = {c.category: c for c in result.output.categories}
    assert by_name["Groceries"].spent == 42.93 and by_name["Groceries"].limit == 420
    assert by_name["Household supplies"].spent == 23.45  # 6.97 + 12.99 + 3.49
    assert by_name["Household supplies"].remaining == 61.55  # 85 - 23.45
    assert by_name["Personal care"].spent == 11.58  # 7.99 + 3.59
    assert by_name["School and office"].limit is None  # the guide sets no monthly limit
    assert "[source: budget_categories.md]" in result.content()


def test_budget_categories_add_up_to_the_receipt_subtotals():
    receipts = load_receipts()
    spent = spending_by_category(receipts, "2026-10", read_limits())
    assert round(sum(c.spent for c in spent), 2) == round(sum(r["subtotal"] for r in receipts), 2)


def test_budget_limits_are_read_from_the_guide():
    assert read_limits() == {"Groceries": 420.0, "Household supplies": 85.0,
                             "Personal care": 60.0, "School and office": None}


def test_every_receipt_item_has_a_category():
    for receipt in load_receipts():
        for item in receipt["items"]:
            assert category_of(item["name"]) != UNCATEGORIZED, item["name"]


def test_tool_results_serialize_with_their_real_fields(registry):
    dumped = registry.dispatch("days_since", {"day": "2026-10-08"}).model_dump(mode="json")
    assert dumped["output"] == {"day": "2026-10-08", "today": "2026-12-05", "days": 58}


# --- Edge cases -------------------------------------------------------------------------

@pytest.mark.parametrize("k, expected", [("2", 2), (0, 1), (99, 5)])
def test_search_k_is_clamped_instead_of_failing(registry, k, expected):
    result = registry.dispatch("search_documents", {"query": "receipt", "k": k})
    assert result.ok and len(result.output.hits) <= expected


def test_search_with_no_match_is_ok_and_says_so(registry):
    result = registry.dispatch("search_documents", {"query": "capital of France"})
    assert result.ok and result.output.hits == []
    assert "No relevant documents found" in result.content()


def test_days_since_a_future_date(registry):
    result = registry.dispatch("days_since", {"day": "2026-12-25"})
    assert result.output.days == -20 and "after today" in result.content()


def test_budget_check_defaults_to_the_latest_month(registry):
    assert registry.dispatch("budget_check", {}).output.month == "2026-10"


def test_over_the_limit_is_flagged():
    receipt = {"date": "2026-11-02", "store": "Test", "items": [
        {"name": "Shampoo", "price": 50.0}, {"name": "Toothpaste", "price": 20.0}]}
    care = {c.category: c for c in spending_by_category(
        [receipt], "2026-11", {"Personal care": 60.0})}["Personal care"]
    assert care.over_limit and care.remaining == -10.0


def test_unknown_item_goes_to_uncategorized():
    receipt = {"date": "2026-11-02", "store": "Test", "items": [{"name": "Garden hose", "price": 20}]}
    names = [c.category for c in spending_by_category([receipt], "2026-11", {"Groceries": 1.0})]
    assert UNCATEGORIZED in names


def test_long_results_are_cut():
    reg = ToolRegistry([text_tool(run=lambda args: Text(value="x" * 10_000))])
    assert len(reg.dispatch("t", {}).content()) == MAX_RESULT_CHARS


# --- Expected failures: every one becomes an error result, never an exception -------------

@pytest.mark.parametrize("name, args, message", [
    ("delete_receipts", {}, "unknown tool 'delete_receipts'"),
    ("search_documents", "milk", "arguments must be a JSON object"),
    ("search_documents", {}, "query: Field required"),
    ("search_documents", {"query": ""}, "query: String should have at least 1 character"),
    ("search_documents", {"query": "milk", "colour": "red"}, "colour: Extra inputs"),
    ("days_since", {"day": "next Tuesday"}, "day: Input should be a valid date"),
    ("budget_check", {"month": "October"}, "month: String should match pattern"),
    ("budget_check", {"month": "2026-09"}, "no receipts for 2026-09"),
])
def test_bad_calls_become_error_results(registry, name, args, message):
    result = registry.dispatch(name, args)
    assert not result.ok and result.output is None
    assert message in result.error
    assert result.content().startswith("Error: ")


def test_a_crashing_tool_becomes_an_error_result():
    def crash(args):
        raise RuntimeError("disk on fire")
    result = ToolRegistry([text_tool(run=crash)]).dispatch("t", {})
    assert not result.ok and "t failed: disk on fire" in result.error


def test_a_tool_returning_the_wrong_type_becomes_an_error_result():
    result = ToolRegistry([text_tool(run=lambda args: "plain string")]).dispatch("t", {})
    assert not result.ok and "returned str, not Text" in result.error


def test_registry_refuses_action_tools():
    with pytest.raises(ValueError, match="only read-only tools"):
        ToolRegistry([text_tool(name="send_email", read_only=False)])


def test_registry_refuses_duplicate_names():
    with pytest.raises(ValueError, match="already registered"):
        ToolRegistry([text_tool(), text_tool()])


def test_missing_budget_guide_is_an_error(tmp_path):
    with pytest.raises(BudgetError, match="can't read the budget guide"):
        read_limits(tmp_path / "missing.md")
