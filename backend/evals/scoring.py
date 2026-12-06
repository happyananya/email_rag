"""Scoring for the inbox Q&A eval. Pure functions, so they are unit-tested without AWS."""

import json
import re
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path

DATASET = Path(__file__).with_name("dataset.json")

# Phrases that count as declining to answer when the inbox has no answer.
ABSTAIN_PATTERNS = re.compile(
    r"\b(not (?:mentioned|found|contain|include|provide|specified|stated|available)|"
    r"no (?:information|mention|details|emails?)|"
    r"(?:don't|do not|doesn't|does not|couldn't|could not|cannot|can't) "
    r"(?:have|find|see|contain|include|mention|say|determine|answer))",
    re.IGNORECASE,
)


def load_dataset(path: Path = DATASET) -> dict:
    return json.loads(path.read_text())


@dataclass
class QuestionResult:
    id: str
    question: str
    expected_emails: list[str]
    retrieved_emails: list[str]  # unique email ids, best rank first
    retrieval_hit: bool | None  # any expected email retrieved (None for unanswerable questions)
    retrieval_recall: float | None  # share of expected emails retrieved
    reciprocal_rank: float | None  # 1 / rank of the first expected email
    answer: str | None = None
    cited_emails: list[str] = field(default_factory=list)
    answer_correct: bool | None = None  # all keyword groups present
    citation_precision: float | None = None  # share of cited emails that are expected
    abstained_correctly: bool | None = None  # unanswerable questions only
    retrieval_seconds: float = 0.0
    answer_seconds: float | None = None


def unique_in_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


def keywords_match(answer: str, groups: list[list[str]]) -> bool:
    text = answer.lower()
    return all(any(alt.lower() in text for alt in group) for group in groups)


def score_retrieval(expected: list[str], retrieved: list[str]) -> tuple:
    if not expected:
        return None, None, None
    hits = [e for e in expected if e in retrieved]
    rank = next((i + 1 for i, e in enumerate(retrieved) if e in expected), None)
    return bool(hits), len(hits) / len(expected), (1 / rank if rank else 0.0)


def score_question(
    q: dict,
    retrieved_chunk_emails: list[str],
    answer: str | None = None,
    cited_emails: list[str] | None = None,
    retrieval_seconds: float = 0.0,
    answer_seconds: float | None = None,
) -> QuestionResult:
    expected = q["expected_emails"]
    retrieved = unique_in_order(retrieved_chunk_emails)
    hit, recall, rr = score_retrieval(expected, retrieved)
    result = QuestionResult(
        id=q["id"], question=q["question"], expected_emails=expected,
        retrieved_emails=retrieved, retrieval_hit=hit, retrieval_recall=recall,
        reciprocal_rank=rr, retrieval_seconds=retrieval_seconds, answer_seconds=answer_seconds,
    )
    if answer is None:
        return result

    cited = unique_in_order(cited_emails or [])
    result.answer, result.cited_emails = answer, cited
    if expected:
        result.answer_correct = keywords_match(answer, q["keywords"])
        result.citation_precision = (
            sum(c in expected for c in cited) / len(cited) if cited else 0.0
        )
    else:
        result.abstained_correctly = bool(ABSTAIN_PATTERNS.search(answer))
    return result


def _mean(values: list) -> float | None:
    values = [float(v) for v in values if v is not None]
    return round(statistics.fmean(values), 3) if values else None


def _percentile(values: list[float], pct: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    index = min(len(values) - 1, round(pct / 100 * (len(values) - 1)))
    return round(values[index], 2)


def summarize(results: list[QuestionResult]) -> dict:
    answer_times = [r.answer_seconds for r in results if r.answer_seconds is not None]
    return {
        "questions": len(results),
        "hit_rate": _mean([r.retrieval_hit for r in results]),
        "recall": _mean([r.retrieval_recall for r in results]),
        "mrr": _mean([r.reciprocal_rank for r in results]),
        "answer_accuracy": _mean([r.answer_correct for r in results]),
        "citation_precision": _mean([r.citation_precision for r in results]),
        "abstain_accuracy": _mean([r.abstained_correctly for r in results]),
        "retrieval_p50_s": _percentile([r.retrieval_seconds for r in results], 50),
        "answer_p50_s": _percentile(answer_times, 50),
        "answer_p90_s": _percentile(answer_times, 90),
    }


def as_dicts(results: list[QuestionResult]) -> list[dict]:
    return [asdict(r) for r in results]
