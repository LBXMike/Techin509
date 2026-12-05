"""Budget check: add up receipt items by budget category and compare with the limits.

The limits come from the budget guide itself (documents/budget_categories.md), so
the guide stays the single source of truth: change "$420" there and the check follows.

Contract:
- category_of(item_name) -> a category name, or UNCATEGORIZED
- read_limits(path) -> {category: monthly limit or None}; raises BudgetError if unreadable
- spending_by_category(receipts, month, limits) -> list[CategorySpend], one per category

Amounts are BEFORE tax: the receipts don't record which items are taxable, so the
guide's rule (split tax in proportion to taxable items) can't be applied.
"""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel

from .corpus import CORPUS_DIR

BUDGET_GUIDE = CORPUS_DIR / "budget_categories.md"
UNCATEGORIZED = "Uncategorized"

# Item words -> category. The guide lists examples ("milk, bread, eggs, meat, fruit");
# this table covers every item on the receipts, plus the guide's own examples.
CATEGORY_WORDS: dict[str, tuple[str, ...]] = {
    "Groceries": ("milk", "bread", "egg", "meat", "chicken", "fruit", "banana", "apple",
                  "rice", "coffee"),
    "Household supplies": ("paper towel", "detergent", "dish soap", "cleaning"),
    "Personal care": ("shampoo", "toothpaste"),
    "School and office": ("notebook", "pen", "printer ink", "course"),
}

_LIMIT = re.compile(r"monthly limit is \$(\d+(?:\.\d{2})?)", re.IGNORECASE)


class BudgetError(ValueError):
    """The budget guide is missing or has no categories."""


class CategorySpend(BaseModel):
    """Spending in one category for one month (before tax)."""

    category: str
    spent: float
    limit: float | None  # None: the guide sets no monthly limit
    remaining: float | None
    over_limit: bool
    items: list[str]


def category_of(item_name: str) -> str:
    """The budget category for an item, matched on whole-word prefixes ('Eggs' -> egg)."""
    name = item_name.lower()
    for category, words in CATEGORY_WORDS.items():
        if any(re.search(rf"\b{re.escape(word)}", name) for word in words):
            return category
    return UNCATEGORIZED


def read_limits(path: Path = BUDGET_GUIDE) -> dict[str, float | None]:
    """Each '## ' section of the guide that is a category in CATEGORY_WORDS, with its limit."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise BudgetError(f"can't read the budget guide {path.name}: {e.strerror}") from e
    limits: dict[str, float | None] = {}
    for section in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        heading, _, body = section.partition("\n")
        if heading.strip() in CATEGORY_WORDS:
            match = _LIMIT.search(body)
            limits[heading.strip()] = float(match.group(1)) if match else None
    if not limits:
        raise BudgetError(f"no budget categories found in {path.name}")
    return limits


def months_in(receipts: list[dict]) -> list[str]:
    """The YYYY-MM months the receipts cover, oldest first."""
    return sorted({r["date"][:7] for r in receipts})


def spending_by_category(
    receipts: list[dict], month: str, limits: dict[str, float | None]
) -> list[CategorySpend]:
    """Totals per category for one month; every category in `limits` is listed."""
    spent: dict[str, float] = {category: 0.0 for category in limits}
    items: dict[str, list[str]] = {category: [] for category in limits}
    for receipt in receipts:
        if not receipt["date"].startswith(month):
            continue
        for item in receipt["items"]:
            category = category_of(item["name"])
            spent.setdefault(category, 0.0)
            items.setdefault(category, [])
            spent[category] += item["price"]
            items[category].append(f"{item['name']} ${item['price']:.2f} ({receipt['store']})")
    result = []
    for category, total in spent.items():
        limit = limits.get(category)
        total = round(total, 2)
        remaining = None if limit is None else round(limit - total, 2)
        result.append(
            CategorySpend(
                category=category,
                spent=total,
                limit=limit,
                remaining=remaining,
                over_limit=limit is not None and total > limit,
                items=items[category],
            )
        )
    return result
