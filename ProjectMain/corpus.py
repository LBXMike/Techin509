"""Week 8: turn the receipts and household guides into searchable chunks with metadata.

Chunking strategy (one chunk = one complete idea):
- Receipts: one chunk per receipt, so an item stays with its store, date, and total.
- Guides: one chunk per "## " section. A section over MAX_WORDS is split between sentences,
  and neighbouring pieces share one sentence so an idea at the boundary is not lost.

The text before a guide's first "## " heading (title and SYNTHETIC notice) is not a chunk;
the title is kept as metadata on every chunk instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ribot.chunking import chunk_text

from .receipts import format_receipt, load_receipts

CORPUS_DIR = Path(__file__).resolve().parent / "documents"
RECEIPTS_SOURCE = "receipts.json"
MAX_WORDS = 120

# Words people use to ask about a purchase that never appear on the receipt itself
# ("How much did I SPEND?"). They are searched with each receipt but never displayed.
RECEIPT_ASK_WORDS = "purchase bought buy spend spent cost price paid shopped"


class CorpusError(ValueError):
    """The guide folder is missing or empty, or a guide has no sections."""


@dataclass(frozen=True)
class Chunk:
    """One searchable piece of a document, plus where it came from."""

    id: str  # e.g. "receipts.json#R1" or "food_storage.md#fruit"
    source: str  # file name
    title: str  # document title
    section: str  # heading, or receipt id
    text: str  # what the user sees
    extra: str = ""  # searched but not displayed

    @property
    def search_text(self) -> str:
        return f"{self.title}. {self.section}. {self.text} {self.extra}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def split_long(text: str, max_words: int = MAX_WORDS) -> list[str]:
    """Split text between sentences into pieces of about max_words, sharing one sentence.

    A single sentence longer than max_words is kept whole.
    """
    if max_words <= 0:
        raise ValueError("max_words must be positive")
    if len(text.split()) <= max_words:
        return [text]
    pieces: list[str] = []
    current: list[str] = []

    def too_long(sentences: list[str]) -> bool:
        return len(" ".join(sentences).split()) > max_words

    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if current and too_long(current + [sentence]):
            pieces.append(" ".join(current))
            overlap = current[-1:]
            # Skip the overlap if it would push the next piece over the limit.
            current = [] if too_long(overlap + [sentence]) else overlap
        current.append(sentence)
    pieces.append(" ".join(current))
    return pieces


def chunk_receipts(receipts: list[dict], ask_words: str = RECEIPT_ASK_WORDS) -> list[Chunk]:
    """One chunk per receipt, reusing Project 2's format_receipt()."""
    return [
        Chunk(
            id=f"{RECEIPTS_SOURCE}#{r['id']}",
            source=RECEIPTS_SOURCE,
            title="Receipt",
            section=r["id"],
            text=format_receipt(r),
            extra=ask_words,
        )
        for r in receipts
    ]


def chunk_guide(source: str, markdown: str, max_words: int = MAX_WORDS) -> list[Chunk]:
    """One chunk per '## ' section of a guide."""
    title_match = re.search(r"^# (.+)$", markdown, flags=re.MULTILINE)
    title = title_match.group(1).strip() if title_match else source
    # re.split with a group returns [preamble, heading, body, heading, body, ...]
    parts = re.split(r"^## (.+)$", markdown, flags=re.MULTILINE)[1:]
    chunks: list[Chunk] = []
    for heading, body in zip(parts[0::2], parts[1::2]):
        heading, body = heading.strip(), " ".join(body.split())
        if not body:
            continue
        pieces = split_long(body, max_words)
        for n, piece in enumerate(pieces, start=1):
            suffix = f"-{n}" if len(pieces) > 1 else ""
            chunk_id = f"{source}#{_slug(heading)}{suffix}"
            chunks.append(Chunk(chunk_id, source, title, heading, piece))
    if not chunks:
        raise CorpusError(f"Guide {source} has no '## ' sections with text.")
    return chunks


def read_guides(folder: Path = CORPUS_DIR) -> dict[str, str]:
    """File name -> markdown text for every guide."""
    paths = sorted(Path(folder).glob("*.md"))
    if not paths:
        raise CorpusError(f"No .md guides found in {folder}")
    return {p.name: p.read_text(encoding="utf-8") for p in paths}


def build_chunks(receipts: list[dict] | None = None, folder: Path = CORPUS_DIR) -> list[Chunk]:
    """The whole corpus: receipts first, then guides."""
    if receipts is None:
        receipts = load_receipts()
    chunks = chunk_receipts(receipts)
    for source, markdown in read_guides(folder).items():
        chunks += chunk_guide(source, markdown)
    return chunks


def build_fixed_chunks(size: int = 300, overlap: int = 50) -> list[Chunk]:
    """Comparison only: the course's fixed-size character windows over the same documents."""
    documents = {RECEIPTS_SOURCE: "\n\n".join(format_receipt(r) for r in load_receipts())}
    documents.update(read_guides())
    return [
        Chunk(f"{source}#{n}", source, source, f"window {n}", piece)
        for source, text in documents.items()
        for n, piece in enumerate(chunk_text(text, size, overlap))
    ]
