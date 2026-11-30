"""Week 8: measure retrieval on the golden set.

    python -m ProjectMain.evaluate_retrieval            # report + comparison on the golden and fresh sets
    python -m ProjectMain.evaluate_retrieval --tune     # choose the threshold on the tuning set

Metrics
- hit@1:     the top result is an expected chunk
- recall@3:  share of the expected chunks found in the top 3 (averaged over questions)
- MRR:       1 / rank of the first expected chunk (0 if missing), averaged
- refused:   unanswerable questions that correctly returned no results
- wrong ref: answerable questions that returned no results
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .corpus import CORPUS_DIR, Chunk, build_chunks, build_fixed_chunks
from .retrieval import MIN_COVERAGE, EmbeddingRetriever, Retriever

EVAL_DIR = Path(__file__).resolve().parent / "eval"
GRID = [round(0.05 * n, 2) for n in range(17)]  # 0.00 ... 0.80
FINAL = "BM25 + section chunks (final)"


def load_questions(name: str) -> list[dict]:
    return json.loads((EVAL_DIR / f"{name}.json").read_text(encoding="utf-8"))["questions"]


def matches(chunk: Chunk, expected: dict) -> bool:
    """Right file AND the text that answers the question."""
    return chunk.source == expected["source"] and expected["snippet"] in chunk.text


def score_question(retriever, question: dict, k: int = 3) -> dict:
    hits = retriever.search(question["question"], k=k)
    expected = question["expected"]
    row = {
        "id": question["id"],
        "kind": question["kind"],
        "question": question["question"],
        "answerable": bool(expected),
        "returned": [h.chunk.id for h in hits],
        "coverage": max((h.coverage for h in hits), default=0.0),
    }
    if not expected:
        row["passed"] = not hits
        return row
    ranks = [h.rank for h in hits if any(matches(h.chunk, e) for e in expected)]
    found = sum(any(matches(h.chunk, e) for h in hits) for e in expected)
    row["hit1"] = bool(ranks) and ranks[0] == 1
    row["recall"] = found / len(expected)
    row["rr"] = 1 / ranks[0] if ranks else 0.0
    row["passed"] = row["recall"] == 1.0
    return row


def evaluate(retriever, questions: list[dict], k: int = 3) -> dict:
    rows = [score_question(retriever, q, k) for q in questions]
    answerable = [r for r in rows if r["answerable"]]
    unanswerable = [r for r in rows if not r["answerable"]]
    if not answerable:
        raise ValueError("The question set needs at least one answerable question")
    n = len(answerable)
    return {
        "rows": rows,
        "n": n,
        "n_unanswerable": len(unanswerable),
        "hit1": sum(r["hit1"] for r in answerable) / n,
        "recall": sum(r["recall"] for r in answerable) / n,
        "mrr": sum(r["rr"] for r in answerable) / n,
        "refused": sum(r["passed"] for r in unanswerable),
        "wrongly_refused": sum(not r["returned"] for r in answerable),
    }


def choose_threshold(make, questions: list[dict]) -> tuple[float, list[tuple[float, dict]]]:
    """Maximise recall@3 + refusal rate. Ties take the middle of the tied thresholds."""
    results = [(t, evaluate(make(t), questions)) for t in GRID]
    values = [r["recall"] + r["refused"] / max(r["n_unanswerable"], 1) for _, r in results]
    tied = [t for (t, _), v in zip(results, values) if abs(v - max(values)) < 1e-9]
    return tied[len(tied) // 2], results


def variants() -> dict:
    """Name -> function(threshold) -> retriever. All search the same documents."""
    section, fixed = build_chunks(), build_fixed_chunks()
    plain = [Chunk(c.id, c.source, c.title, c.section, c.text) for c in section]
    return {
        FINAL: lambda t: Retriever(section, t),
        "BM25 + section, no ask-words": lambda t: Retriever(plain, t),
        "BM25 + fixed 300/50 chunks": lambda t: Retriever(fixed, t),
        "Offline embedder + section chunks": lambda t: EmbeddingRetriever(section, min_coverage=t),
        "Offline embedder + fixed chunks": lambda t: EmbeddingRetriever(fixed, min_coverage=t),
    }


HEADER = (
    f"{'variant':<34} {'min':>5} {'hit@1':>6} {'recall@3':>9} {'MRR':>5} {'refused':>8} {'wrong ref':>10}"
)


def summary_line(name: str, t: float, r: dict) -> str:
    refused = f"{r['refused']}/{r['n_unanswerable']}"
    wrong = f"{r['wrongly_refused']}/{r['n']}"
    return (
        f"{name:<34} {t:>5.2f} {r['hit1']:>6.0%} {r['recall']:>9.0%} {r['mrr']:>5.2f}"
        f" {refused:>8} {wrong:>10}"
    )


def print_rows(result: dict) -> None:
    for r in result["rows"]:
        print(
            f"{'PASS' if r['passed'] else 'FAIL'} {r['id']} {r['kind']:<14}"
            f"cov {r['coverage']:.2f}  {r['question']}"
        )
        if not r["passed"]:
            print(f"       returned: {', '.join(r['returned']) or '(nothing)'}")


def main(argv: list[str]) -> int:
    tuning, table = load_questions("tuning_set"), variants()
    if "--tune" in argv:
        best, results = choose_threshold(table[FINAL], tuning)
        print("Tuning set only\n" + HEADER)
        for t, r in results:
            print(summary_line(FINAL, t, r))
        print(f"\nChosen threshold: {best}")
        return 0

    guides = len(list(CORPUS_DIR.glob("*.md")))
    print(f"Corpus: {len(build_chunks())} chunks from receipts.json and {guides} guides")
    # Each variant's threshold is chosen once, on the tuning set, then reused on both sets.
    thresholds = {
        name: MIN_COVERAGE if name == FINAL else choose_threshold(make, tuning)[0]
        for name, make in table.items()
    }
    for set_name in ("golden_set", "fresh_set"):
        questions = load_questions(set_name)
        print(f"\n=== {set_name} ({len(questions)} questions) ===")
        print_rows(evaluate(table[FINAL](MIN_COVERAGE), questions))
        print("\n" + HEADER)
        for name, make in table.items():
            t = thresholds[name]
            print(summary_line(name, t, evaluate(make(t), questions)))
    return 0


if __name__ == "__main__":  # `python -m ProjectMain.evaluate_retrieval`
    raise SystemExit(main(sys.argv[1:]))
