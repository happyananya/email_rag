"""Keeps the RAG eval dataset consistent and checks the scoring rules (no AWS needed)."""

from evals.run_rag_eval import build_chunks
from evals.scoring import keywords_match, load_dataset, score_question, summarize


def test_dataset_is_consistent():
    data = load_dataset()
    email_ids = [e["id"] for e in data["emails"]]
    question_ids = [q["id"] for q in data["questions"]]

    assert len(set(email_ids)) == len(email_ids)
    assert len(set(question_ids)) == len(question_ids)
    assert len(data["questions"]) >= 20
    for q in data["questions"]:
        assert set(q["expected_emails"]) <= set(email_ids), q["id"]
        assert bool(q["expected_emails"]) == bool(q["keywords"]), q["id"]
    assert any(not q["expected_emails"] for q in data["questions"]), "need unanswerable questions"


def test_every_answer_keyword_appears_in_an_expected_email():
    data = load_dataset()
    bodies = {e["id"]: (e["subject"] + "\n" + e["body"]).lower() for e in data["emails"]}
    for q in data["questions"]:
        text = " ".join(bodies[e] for e in q["expected_emails"])
        for group in q["keywords"]:
            assert any(alt.lower() in text for alt in group), (q["id"], group)


def test_build_chunks_includes_header_context():
    email = load_dataset()["emails"][0]
    chunks = build_chunks(email, chunk_chars=200, overlap=40)
    assert len(chunks) > 1
    assert all(c.startswith("Subject: Team offsite plan") for c in chunks)


def test_keywords_match_needs_every_group():
    groups = [["December 11", "Dec 11"], ["2pm", "2 pm"]]
    assert keywords_match("It moved to Dec 11 at 2 pm.", groups)
    assert not keywords_match("It moved to Dec 11.", groups)


def test_score_answerable_question():
    q = {"id": "q", "question": "?", "expected_emails": ["e2"], "keywords": [["Denver"]]}
    result = score_question(q, ["e5", "e2", "e2", "e9"], "Denver [2]", ["e2", "e5"])

    assert result.retrieved_emails == ["e5", "e2", "e9"]
    assert result.retrieval_hit is True and result.reciprocal_rank == 0.5
    assert result.answer_correct is True
    assert result.citation_precision == 0.5


def test_score_unanswerable_question():
    q = {"id": "q", "question": "?", "expected_emails": [], "keywords": []}
    declined = score_question(q, ["e1"], "The emails do not mention a Wi-Fi password.", [])
    guessed = score_question(q, ["e1"], "The password is hunter2 [1].", ["e1"])

    assert declined.retrieval_hit is None and declined.abstained_correctly is True
    assert guessed.abstained_correctly is False


def test_summary_ignores_not_applicable_metrics():
    answerable = {"id": "a", "question": "?", "expected_emails": ["e1"], "keywords": [["x"]]}
    unanswerable = {"id": "b", "question": "?", "expected_emails": [], "keywords": []}
    results = [
        score_question(answerable, ["e1"], "x [1]", ["e1"], 0.01, 1.0),
        score_question(unanswerable, ["e1"], "I could not find that.", [], 0.01, 3.0),
    ]
    summary = summarize(results)
    assert summary["hit_rate"] == 1.0
    assert summary["answer_accuracy"] == 1.0
    assert summary["abstain_accuracy"] == 1.0
    assert summary["answer_p90_s"] == 3.0
