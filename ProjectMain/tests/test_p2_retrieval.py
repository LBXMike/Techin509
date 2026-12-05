"""Week 8: chunking, retrieval, evaluation, and the /search command. All offline."""

import pytest

from ProjectMain.corpus import (
    Chunk, CorpusError, build_chunks, chunk_guide, chunk_receipts, read_guides, split_long,
)
from ProjectMain.evaluate_retrieval import (
    choose_threshold, evaluate, load_questions, matches, score_question,
)
from ProjectMain.receipt_bot import handle_input, new_session
from ProjectMain.receipts import load_receipts
from ProjectMain.retrieval import NO_RESULTS_MSG, Retriever, format_hits, tokenize

QUESTION_SETS = ("golden_set", "fresh_set", "tuning_set")


@pytest.fixture(scope="module")
def retriever():
    return Retriever(build_chunks())


# --- Chunking -------------------------------------------------------------------

def test_one_chunk_per_receipt_keeps_item_with_store_date_and_total():
    chunks = chunk_receipts(load_receipts())
    assert [c.id for c in chunks] == ["receipts.json#R1", "receipts.json#R2", "receipts.json#R3"]
    for part in ("Walmart", "2026-10-01", "Milk, whole, 1 gallon: $3.49", "Total $20.11"):
        assert part in chunks[0].text


def test_guide_is_split_by_section_with_metadata_and_no_preamble():
    chunks = chunk_guide("g.md", "# My Guide\n\nSYNTHETIC.\n\n## One\n\nAlpha.\n\n## Two Words\n\nBeta.")
    assert [(c.id, c.title, c.section, c.text) for c in chunks] == [
        ("g.md#one", "My Guide", "One", "Alpha."),
        ("g.md#two-words", "My Guide", "Two Words", "Beta."),
    ]


def test_guide_without_sections_is_an_error():
    with pytest.raises(CorpusError):
        chunk_guide("g.md", "# Title only\n\nText.")


def test_empty_folder_is_an_error(tmp_path):
    with pytest.raises(CorpusError):
        read_guides(tmp_path)


def test_long_text_splits_between_sentences_and_shares_one():
    assert split_long("A b c. D e f. G h i.", max_words=6) == ["A b c. D e f.", "D e f. G h i."]


def test_split_respects_limit_and_loses_no_sentence():
    sentences = [f"Word{n} has some words here." for n in range(20)]
    pieces = split_long(" ".join(sentences), max_words=17)
    assert all(len(p.split()) <= 17 for p in pieces)
    assert all(any(s in p for p in pieces) for s in sentences)


def test_short_text_and_one_huge_sentence_stay_whole():
    assert split_long("Short one.") == ["Short one."]
    assert split_long("a b c d e f.", max_words=3) == ["a b c d e f."]


def test_chunk_ids_are_unique_and_every_chunk_has_metadata():
    chunks = build_chunks()
    assert len({c.id for c in chunks}) == len(chunks)
    assert all(c.source and c.title and c.section and c.text for c in chunks)


def test_ask_words_are_searched_but_not_displayed():
    chunk = chunk_receipts(load_receipts())[0]
    assert "spend" in chunk.search_text and "spend" not in chunk.text


# --- Tokenizing -------------------------------------------------------------------

@pytest.mark.parametrize("text", ["2026-10-08", "10/8/26", "October 8", "oct 8th", "October 8, 2026"])
def test_dates_become_the_same_token(text):
    assert tokenize(text) == ["date:10-08"]


@pytest.mark.parametrize("a, b", [("eggs", "egg"), ("groceries", "grocery"), ("opened", "opening"),
                                  ("stored", "store"), ("shopped", "shop")])
def test_word_forms_share_a_token(a, b):
    assert tokenize(a) == tokenize(b)


def test_short_words_are_not_over_trimmed():
    assert tokenize("red bed ring") == ["red", "bed", "ring"]


# --- Retrieval ----------------------------------------------------------------------

@pytest.mark.parametrize("question, source, section", [
    ("How much did I spend on 10/1/26?", "receipts.json", "R1"),
    ("How long should I hold on to grocery receipts?", "receipt_filing.md", "How long to keep them"),
    ("How many days do we give ourselves to return something?", "returns_refunds.md",
     "Deadline we set ourselves"),
])
def test_representative_questions_return_the_right_source_first(retriever, question, source, section):
    top = retriever.search(question)[0]
    assert (top.chunk.source, top.chunk.section) == (source, section)


@pytest.mark.parametrize("question", ["What is the capital of France?", "How much did I spend at Costco?"])
def test_unanswerable_questions_return_nothing(retriever, question):
    assert retriever.search(question) == []


def test_results_are_ranked_and_limited(retriever):
    hits = retriever.search("milk", k=2)
    assert [h.rank for h in hits] == [1, 2]
    assert hits[0].score >= hits[1].score


@pytest.mark.parametrize("query", ["", "   ", "???", "what is the"])
def test_query_without_content_words_returns_nothing(retriever, query):
    assert retriever.search(query) == []


def test_bad_k_and_empty_corpus_raise(retriever):
    with pytest.raises(ValueError):
        retriever.search("milk", k=0)
    with pytest.raises(ValueError):
        Retriever([])


def test_formatted_results_show_source_metadata(retriever):
    text = format_hits(retriever.search("How long should I hold on to grocery receipts?"))
    assert "receipt_filing.md#how-long-to-keep-them" in text and "coverage" in text
    assert format_hits([]) == NO_RESULTS_MSG


# --- Question sets and metrics ---------------------------------------------------

def test_golden_set_size_and_mix():
    questions = load_questions("golden_set")
    assert len(questions) >= 10
    assert any(not q["expected"] for q in questions)


def test_question_sets_do_not_overlap():
    texts = [q["question"] for name in QUESTION_SETS for q in load_questions(name)]
    assert len(set(texts)) == len(texts)


@pytest.mark.parametrize("name", QUESTION_SETS)
def test_every_expected_answer_exists_in_exactly_one_chunk(name):
    chunks = build_chunks()
    for q in load_questions(name):
        for e in q["expected"]:
            found = [c for c in chunks if matches(c, e)]
            if e["snippet"] == "Paid by card":  # true of R1 and R2; section says which
                found = [c for c in found if c.section == e["section"]]
            assert [c.section for c in found] == [e["section"]], q["id"]


class FakeRetriever:
    """Returns fixed chunks, so the metric math can be checked by hand."""

    def __init__(self, texts):
        self.chunks = [Chunk(t, "d.md", "T", "S", t) for t in texts]

    def search(self, query, k=3):
        from ProjectMain.retrieval import Hit
        return [Hit(n, c, 1.0, 1.0) for n, c in enumerate(self.chunks[:k], start=1)]


def _q(*snippets):
    expected = [{"source": "d.md", "section": "S", "snippet": s} for s in snippets]
    return {"id": "x", "kind": "k", "question": "q", "expected": expected}


def test_metric_math():
    row = score_question(FakeRetriever(["a", "b", "c"]), _q("b", "zzz"))
    assert (row["hit1"], row["recall"], row["rr"], row["passed"]) == (False, 0.5, 0.5, False)
    result = evaluate(FakeRetriever(["a"]), [_q("a"), _q("b"), _q()])
    assert (result["hit1"], result["recall"], result["mrr"]) == (0.5, 0.5, 0.5)
    assert (result["refused"], result["n_unanswerable"]) == (0, 1)


def test_threshold_tie_takes_the_middle():
    best, results = choose_threshold(lambda t: FakeRetriever(["a"]), [_q("a")])
    assert best == results[len(results) // 2][0]


def test_golden_results_do_not_drop_below_reported_numbers(retriever):
    """Regression guard: these are the numbers in the README."""
    result = evaluate(retriever, load_questions("golden_set"))
    assert result["recall"] >= 0.73
    assert result["refused"] == 5


# --- /search in the bot -------------------------------------------------------------

def test_search_command_shows_sources_and_leaves_history_alone():
    session = new_session()
    before = list(session.bot.history)
    assert "receipts.json#R2" in handle_input(session, "/search what did I get from Target?").text
    assert session.bot.history == before


def test_search_command_reuses_its_index():
    session = new_session()
    handle_input(session, "/search milk")
    first = session.bot.retriever
    handle_input(session, "/search eggs")
    assert session.bot.retriever is first


def test_search_command_off_topic_and_empty():
    session = new_session()
    assert handle_input(session, "/search capital of France").text == NO_RESULTS_MSG
    assert "Usage" in handle_input(session, "/search").text


def test_search_command_uses_the_sessions_own_receipts():
    receipts = [{"id": "X9", "store": "Corner Shop", "date": "2026-11-02",
                 "items": [{"name": "Pickles", "price": 1.0}],
                 "subtotal": 1.0, "tax": 0.0, "total": 1.0, "payment": "cash"}]
    assert "receipts.json#X9" in handle_input(new_session(receipts), "/search pickles").text


def test_search_command_reports_a_missing_document_folder(monkeypatch):
    def broken(receipts):
        raise CorpusError("No .md guides found")

    monkeypatch.setattr("ProjectMain.chatbot.build_chunks", broken)
    assert "unavailable" in handle_input(new_session(), "/search milk").text
