"""Week 8: search the chunks and return the best matches with source metadata.

Try it:  python -m ProjectMain.retrieval "How long do we keep grocery receipts?"

Two numbers per result, with different jobs:
- score (BM25) decides the ORDER. Rare words count more; repeats count less each time.
- coverage (0 to 1) decides WHETHER TO ANSWER: the share of the question's important words
  found in the chunk. If the best coverage is below the threshold, search() returns [].
"""

from __future__ import annotations

import math
import re
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from ribot.embeddings import fallback_embed
from ribot.similarity import cosine_similarity

from .corpus import Chunk, build_chunks

BM25_K1, BM25_B = 1.5, 0.75  # standard textbook values, not tuned here
MIN_COVERAGE = 0.40  # chosen on the tuning set: evaluate_retrieval --tune

# Words that carry little meaning in any question. Whole-word list, general English only.
STOPWORDS = frozenset(
    """a an the of to in on at for and or but if then than is are was were be been being am
    i you we they he she it me him her them my mine our ours your yours us their its
    this that these those there here how what when where which who whom whose why
    do does did done doing can could will would shall should may might must have has had having
    with as by from about into onto up out over after before again once not no nor any some
    much many more most very too just only also now so such both each other
    get gets got getting give gave make made let go goes went s t d ll m re ve""".split()
)

_MONTHS = {
    name: number
    for number, names in enumerate(
        "january jan,february feb,march mar,april apr,may,june jun,july jul,august aug,"
        "september sep sept,october oct,november nov,december dec".split(","),
        start=1,
    )
    for name in names.split()
}
_ISO_DATE = re.compile(r"\b\d{4}-(\d{2})-(\d{2})\b")
_SLASH_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/\d{2,4})?\b")
_WORD_DATE = re.compile(
    r"\b(" + "|".join(_MONTHS) + r")\.? (\d{1,2})(?:st|nd|rd|th)?\b(?:,? \d{4})?"
)


def _stem(word: str) -> str:
    """Light suffix trimming so forms of a word match: eggs/egg, opened/opening/open.

    The result only has to be the same for related words; it need not be a real word
    ("stored", "storing" and "store" all become "stor"). Irregular forms are not handled.
    """
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith(("ches", "shes", "xes", "sses")):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us")):
        word = word[:-1]
    for suffix in ("ing", "ed"):
        # Keep at least 3 letters and one vowel: "opened" -> "open", but "red" stays "red".
        base = word[: -len(suffix)]
        if word.endswith(suffix) and len(base) >= 3 and re.search("[aeiouy]", base):
            word = base
            if word[-1] == word[-2] and word[-1] not in "lsz":
                word = word[:-1]  # "shopped" -> "shopp" -> "shop"
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def tokenize(text: str) -> list[str]:
    """Lowercase words without stopwords, trimmed to a shared stem. Dates become one token.

    '2026-10-08', '10/8/26' and 'October 8' all become 'date:10-08'. The year is ignored.
    """
    text = text.lower()
    tokens: list[str] = []

    def swap_date(match: re.Match) -> str:
        month, day = match.groups()
        number = _MONTHS[month] if month in _MONTHS else int(month)
        tokens.append(f"date:{number:02d}-{int(day):02d}")
        return " "

    for pattern in (_ISO_DATE, _SLASH_DATE, _WORD_DATE):
        text = pattern.sub(swap_date, text)
    words = re.findall(r"[a-z0-9]+", text)
    return tokens + [_stem(w) for w in words if w not in STOPWORDS]


@dataclass(frozen=True)
class Hit:
    """One search result."""

    rank: int
    chunk: Chunk
    score: float
    coverage: float

    def format(self) -> str:
        c = self.chunk
        body = "\n".join("     " + line for line in c.text.splitlines())
        return (
            f"  {self.rank}. [{c.id}] {c.title} > {c.section}"
            f"  (score {self.score:.2f}, coverage {self.coverage:.0%})\n{body}"
        )


class Retriever:
    """BM25 keyword search over chunks, with a coverage check for unanswerable questions."""

    def __init__(self, chunks: list[Chunk], min_coverage: float = MIN_COVERAGE) -> None:
        if not chunks:
            raise ValueError("Retriever needs at least one chunk")
        self.chunks = chunks
        self.min_coverage = min_coverage
        self._counts = [Counter(tokenize(c.search_text)) for c in chunks]
        self._lengths = [sum(counts.values()) for counts in self._counts]
        self._avg_length = sum(self._lengths) / len(chunks) or 1.0
        self._doc_freq = Counter(term for counts in self._counts for term in counts)

    def _idf(self, term: str) -> float:
        """High for rare words. A word that is nowhere in the corpus gets the highest value."""
        df = self._doc_freq[term]
        return math.log(1 + (len(self.chunks) - df + 0.5) / (df + 0.5))

    def _bm25(self, terms: set[str], i: int) -> float:
        counts = self._counts[i]
        norm = BM25_K1 * (1 - BM25_B + BM25_B * self._lengths[i] / self._avg_length)
        return sum(
            self._idf(t) * counts[t] * (BM25_K1 + 1) / (counts[t] + norm)
            for t in sorted(terms)  # fixed order, so float sums are repeatable
            if t in counts
        )

    def _coverage(self, terms: set[str], i: int) -> float:
        total = sum(self._idf(t) for t in sorted(terms))
        return sum(self._idf(t) for t in sorted(terms) if t in self._counts[i]) / total

    def search(self, query: str, k: int = 3) -> list[Hit]:
        """Up to k hits, best first. [] if the query is blank or nothing matches well enough."""
        if k <= 0:
            raise ValueError(f"k must be positive, got {k}")
        terms = set(tokenize(query))
        if not terms:
            return []
        scored = [
            (self._bm25(terms, i), self._coverage(terms, i), i) for i in range(len(self.chunks))
        ]
        top = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[2]))[:k]
        if not top or max(coverage for _, coverage, _ in top) < self.min_coverage:
            return []
        return [
            Hit(rank, self.chunks[i], score, coverage)
            for rank, (score, coverage, i) in enumerate(top, start=1)
        ]


class EmbeddingRetriever:
    """Comparison: cosine similarity (default: the course's offline embedder).

    `min_coverage` is a minimum cosine score here.
    """

    def __init__(
        self,
        chunks: list[Chunk],
        embed_fn: Callable[[str], list[float]] = fallback_embed,
        min_coverage: float = 0.0,
    ) -> None:
        self.chunks, self._embed, self.min_coverage = chunks, embed_fn, min_coverage
        self._vectors = [embed_fn(c.search_text) for c in chunks]

    def search(self, query: str, k: int = 3) -> list[Hit]:
        vector = self._embed(query)
        scored = [(cosine_similarity(vector, v), i) for i, v in enumerate(self._vectors)]
        top = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[1]))[:k]
        if not top or top[0][0] < self.min_coverage:
            return []
        return [Hit(rank, self.chunks[i], s, s) for rank, (s, i) in enumerate(top, start=1)]


NO_RESULTS_MSG = "No relevant documents found for that question."


def format_hits(hits: list[Hit]) -> str:
    return "\n".join(h.format() for h in hits) if hits else NO_RESULTS_MSG


def main(argv: list[str]) -> int:
    if not argv:
        print('Usage: python -m ProjectMain.retrieval "your question"')
        return 2
    print(format_hits(Retriever(build_chunks()).search(" ".join(argv))))
    return 0


if __name__ == "__main__":  # `python -m ProjectMain.retrieval "question"`
    raise SystemExit(main(sys.argv[1:]))
