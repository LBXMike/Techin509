"""Typed tools and the tool registry.

Every tool has a typed INPUT schema and a typed OUTPUT schema (Pydantic models):

    model asks for a tool by name with JSON arguments
      -> registry.dispatch(name, args)
           input_model.model_validate(args)   wrong/missing/extra arguments -> error result
           tool.run(typed_input)              any exception -> error result
           isinstance(output, output_model)   wrong output type -> error result
      -> ToolResult(ok, output | error)       never raises
      -> result.content(): the text the model reads

The JSON schema the model sees is generated from the input model, so the schema and
the code can't drift apart. The registry only accepts read-only tools: nothing the
model can call writes, sends or deletes, so a poisoned document can't make the bot
DO anything (prompt injection, Module 8).

Tools:
- search_documents  the retriever: receipts + household guides, with sources
- list_documents    what can be searched
- days_since        date math (the model doesn't know today's date)
- budget_check      offline: spending per budget category vs the guide's limits
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Callable

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, SerializeAsAny, ValidationError

from .budget import BudgetError, CategorySpend, months_in, read_limits, spending_by_category
from .retrieval import Retriever

MAX_RESULT_CHARS = 2000  # a tool result longer than this is cut, to bound the prompt


# --- Base classes --------------------------------------------------------------------

class ToolInput(BaseModel):
    """Inputs are strict about names: an unknown argument is an error, not ignored."""

    model_config = ConfigDict(extra="forbid")


class ToolOutput(BaseModel):
    """Every output can render itself as the text the model reads."""

    def render(self) -> str:
        raise NotImplementedError


class ToolResult(BaseModel):
    """What dispatch() returns: a typed output, or an error message. Never both."""

    tool: str
    ok: bool
    output: SerializeAsAny[ToolOutput] | None = None  # keeps the real output's fields
    error: str | None = None

    def content(self) -> str:
        """The text sent back to the model, cut to MAX_RESULT_CHARS."""
        text = self.output.render() if self.ok and self.output else f"Error: {self.error}"
        return text[:MAX_RESULT_CHARS]


@dataclass(frozen=True)
class Tool:
    """A tool = what the model sees (name, description, input schema) + the code we run."""

    name: str
    description: str
    input_model: type[ToolInput]
    output_model: type[ToolOutput]
    run: Callable[[ToolInput], ToolOutput]
    read_only: bool = True

    def declaration(self) -> dict:
        """The part the model sees. It never sees `run`."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_model.model_json_schema(),
        }


class ToolRegistry:
    """Name -> Tool. Adding a tool is one register() call; the agent loop never changes."""

    def __init__(self, tools: list[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools or []:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if not tool.read_only:
            raise ValueError(f"{tool.name}: only read-only tools may be registered")
        if tool.name in self._tools:
            raise ValueError(f"{tool.name}: a tool with this name is already registered")
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return list(self._tools)

    def declarations(self) -> list[dict]:
        return [tool.declaration() for tool in self._tools.values()]

    def dispatch(self, name: str, args: object) -> ToolResult:
        """Validate, run, check the output. Every failure becomes an error result."""
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                tool=str(name), ok=False,
                error=f"unknown tool {name!r}. Available tools: {self.names()}.",
            )
        if not isinstance(args, dict):
            return ToolResult(tool=name, ok=False, error="arguments must be a JSON object")
        try:
            typed_input = tool.input_model.model_validate(args)
        except ValidationError as e:
            return ToolResult(tool=name, ok=False, error=f"bad arguments: {_short(e)}")
        try:
            output = tool.run(typed_input)
        except Exception as e:  # noqa: BLE001 - reported to the model, never hidden
            return ToolResult(tool=name, ok=False, error=f"{name} failed: {e}")
        if not isinstance(output, tool.output_model):
            kind = type(output).__name__
            return ToolResult(tool=name, ok=False, error=f"{name} returned {kind}, not "
                              f"{tool.output_model.__name__}")
        return ToolResult(tool=name, ok=True, output=output)


def _short(error: ValidationError) -> str:
    """'query: Field required; colour: Extra inputs are not permitted'"""
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}" for e in error.errors()
    )


# --- search_documents (the retriever) ---------------------------------------------------

def _clamp_k(value: object) -> object:
    """Models sometimes send k as "2" or 99; keep it in 1..5 instead of failing."""
    try:
        return max(1, min(int(value), 5))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return value  # let validation report it


class SearchInput(ToolInput):
    query: str = Field(min_length=1, max_length=300, description="What to look up")
    k: Annotated[int, BeforeValidator(_clamp_k)] = Field(
        3, description="How many matches to return (1-5)"
    )


class SearchHit(BaseModel):
    source_id: str  # e.g. "returns_refunds.md#deadline-we-set-ourselves": cite this
    title: str
    section: str
    text: str
    score: float


class SearchOutput(ToolOutput):
    query: str
    hits: list[SearchHit]

    def render(self) -> str:
        if not self.hits:
            return (
                "No relevant documents found for that query. Search matches exact words, "
                "so try again with different words: the user's own wording, or a synonym."
            )
        return "\n---\n".join(
            f"[source: {h.source_id}] {h.title} > {h.section}\n{h.text}" for h in self.hits
        )


def search_documents(retriever: Retriever, args: SearchInput) -> SearchOutput:
    hits = retriever.search(args.query, k=args.k)
    return SearchOutput(
        query=args.query,
        hits=[
            SearchHit(source_id=h.chunk.id, title=h.chunk.title, section=h.chunk.section,
                      text=h.chunk.text, score=round(h.score, 3))
            for h in hits
        ],
    )


# --- list_documents ---------------------------------------------------------------------

class NoInput(ToolInput):
    pass


class DocumentInfo(BaseModel):
    source: str
    title: str


class DocumentList(ToolOutput):
    documents: list[DocumentInfo]

    def render(self) -> str:
        return "\n".join(f"{d.source}: {d.title}" for d in self.documents)


def list_documents(retriever: Retriever, args: NoInput) -> DocumentList:
    titles = {c.source: c.title for c in retriever.chunks}
    return DocumentList(
        documents=[DocumentInfo(source=s, title=t) for s, t in sorted(titles.items())]
    )


# --- days_since -------------------------------------------------------------------------

class DaysSinceInput(ToolInput):
    day: date = Field(description="A date, YYYY-MM-DD")


class DaysSinceOutput(ToolOutput):
    day: date
    today: date
    days: int  # negative: the day is in the future

    def render(self) -> str:
        if self.days < 0:
            return f"{self.day} is {-self.days} day(s) after today ({self.today})."
        return f"{self.days} day(s) from {self.day} to today ({self.today})."


def days_since(today: date, args: DaysSinceInput) -> DaysSinceOutput:
    return DaysSinceOutput(day=args.day, today=today, days=(today - args.day).days)


# --- budget_check (the offline tool) -----------------------------------------------------

class BudgetInput(ToolInput):
    month: str | None = Field(
        None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
        description="Month to check, YYYY-MM. Leave out for the latest month with receipts.",
    )


class BudgetOutput(ToolOutput):
    month: str
    categories: list[CategorySpend]
    note: str = "Amounts are before tax."

    def render(self) -> str:
        lines = [f"Budget check for {self.month} [source: budget_categories.md] ({self.note})"]
        for c in self.categories:
            if c.limit is None:
                status = "no monthly limit"
            elif c.over_limit:
                status = f"limit ${c.limit:.2f}, OVER by ${-c.remaining:.2f}"
            else:
                status = f"limit ${c.limit:.2f}, ${c.remaining:.2f} left"
            items = "; ".join(c.items) or "nothing"
            lines.append(f"- {c.category}: spent ${c.spent:.2f} ({status}). Items: {items}")
        return "\n".join(lines)


def budget_check(receipts: list[dict], args: BudgetInput) -> BudgetOutput:
    months = months_in(receipts)
    month = args.month or months[-1]
    if month not in months:
        raise BudgetError(f"no receipts for {month}; receipts cover {', '.join(months)}")
    categories = spending_by_category(receipts, month, read_limits())
    return BudgetOutput(month=month, categories=categories)


# --- The registry ReceiptBot uses ---------------------------------------------------------

def make_registry(
    get_retriever: Callable[[], Retriever],
    receipts: list[dict],
    today: Callable[[], date] = date.today,
) -> ToolRegistry:
    """All ReceiptBot tools. search_documents is first: the offline fake model picks it."""
    return ToolRegistry([
        Tool(
            name="search_documents",
            description=(
                "Search the saved receipts and household guides (keeping receipts, returns "
                "and refunds, food storage, budget categories, checking receipts, shopping "
                "routine). Returns the best matches with their source, or says nothing "
                "relevant was found. Use it for any question those documents could answer."
            ),
            input_model=SearchInput, output_model=SearchOutput,
            run=lambda args: search_documents(get_retriever(), args),
        ),
        Tool(
            name="list_documents",
            description=(
                "List the documents ReceiptBot can search. Takes no arguments. Use it when "
                "the user asks what documents or topics you have."
            ),
            input_model=NoInput, output_model=DocumentList,
            run=lambda args: list_documents(get_retriever(), args),
        ),
        Tool(
            name="days_since",
            description=(
                "Count the days from a date (YYYY-MM-DD) to today. Use it for return "
                "windows, warranties, keeping receipts, or how long ago a purchase was. "
                "You do not know today's date without this tool."
            ),
            input_model=DaysSinceInput, output_model=DaysSinceOutput,
            run=lambda args: days_since(today(), args),
        ),
        Tool(
            name="budget_check",
            description=(
                "Add up the receipts for one month by budget category (groceries, household "
                "supplies, personal care, school and office) and compare each with its "
                "monthly limit from the budget guide. Use it for questions about budgets, "
                "limits, or spending by category. Do not add these numbers yourself."
            ),
            input_model=BudgetInput, output_model=BudgetOutput,
            run=lambda args: budget_check(receipts, args),
        ),
    ])
