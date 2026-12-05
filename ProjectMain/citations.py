"""Grounded citations: every [source: ...] in an answer must be something the bot saw.

The model is told to cite, but nothing forces it to cite truthfully. ground() checks:

- A citation is KEPT if its id was returned by a search during this question, names a
  receipt (receipts are in the system prompt), or names the budget guide after
  budget_check ran.
- A citation is REMOVED if the model made it up. The removed ids are reported, so they
  can be logged.
- If the bot searched and found documents but the answer cites nothing, a
  "Sources consulted:" line is added. It says "consulted", not "used", because the
  code can't know which ones the model relied on.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

CITATION = re.compile(r"\[source:\s*([^\]]*)\]", re.IGNORECASE)
MAX_CONSULTED = 3


class Citation(BaseModel):
    source_id: str  # e.g. "returns_refunds.md#deadline-we-set-ourselves"
    title: str = ""  # e.g. "Returns and Refunds Guide > Deadline we set ourselves"


class Grounded(BaseModel):
    text: str
    citations: list[Citation]
    removed: list[str]  # cited ids that the bot never saw
    added_sources: bool  # True if the "Sources consulted:" line was added


def ground(text: str, allowed: dict[str, str], consulted: list[str]) -> Grounded:
    """Check the answer's citations against `allowed` (id -> title).

    `consulted`: ids returned by searches during this question, best first.
    """
    kept: dict[str, Citation] = {}
    removed: list[str] = []

    def check(match: re.Match) -> str:
        good = []
        for source_id in (s.strip() for s in re.split(r"[,;]", match.group(1))):
            if not source_id:
                continue
            if source_id in allowed:
                good.append(source_id)
                kept.setdefault(source_id, Citation(source_id=source_id, title=allowed[source_id]))
            else:
                removed.append(source_id)
        return f"[source: {', '.join(good)}]" if good else ""

    cleaned = CITATION.sub(check, text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" +([.,;:!?])", r"\1", cleaned).strip()

    added = False
    if not kept and consulted:
        ids = list(dict.fromkeys(consulted))[:MAX_CONSULTED]
        cleaned += "\n\nSources consulted: " + ", ".join(f"[source: {i}]" for i in ids)
        for source_id in ids:
            kept[source_id] = Citation(source_id=source_id, title=allowed.get(source_id, ""))
        added = True

    return Grounded(text=cleaned, citations=list(kept.values()), removed=removed,
                    added_sources=added)
