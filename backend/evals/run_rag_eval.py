"""Inbox Q&A (RAG) evaluation.

Indexes the synthetic inbox in evals/dataset.json into a throwaway eval user, asks every question,
and scores retrieval (hit rate, recall, MRR), answers (keyword accuracy, citation precision,
abstaining when the inbox has no answer) and latency. Use it to tune chunk size and top-k.

Requires a migrated database (DATABASE_URL, e.g. `make db-up migrate`) and AWS credentials with
Bedrock access to the embedding and LLM models (it calls the real models, so it costs a little:
roughly one Titan call per chunk and one Claude call per question per configuration).

Examples (from backend/):
    python -m evals.run_rag_eval                                  # defaults: chunk 1500, top-k 8
    python -m evals.run_rag_eval --chunk-chars 800 1500 --top-k 4 8 12
    python -m evals.run_rag_eval --no-answers --top-k 2 4 8 16    # retrieval only, cheapest

Results are printed and saved to evals/results/<timestamp>.json.
"""

import argparse
import json
import time
from datetime import UTC, datetime
from email.utils import formataddr, parseaddr
from pathlib import Path
from uuid import uuid4

from email_rag import repo
from email_rag.services import chunking, embeddings, llm
from email_rag.services.mime import ParsedEmail
from email_rag.services.rag import cited_indices
from evals.scoring import as_dicts, load_dataset, score_question, summarize

RESULTS_DIR = Path(__file__).with_name("results")


def build_chunks(email: dict, chunk_chars: int, overlap: int) -> list[str]:
    name, addr = parseaddr(email["from"])
    parsed = ParsedEmail(
        subject=email["subject"], sender=formataddr((name, addr)), recipients=email["to"],
        sent_at=datetime.fromisoformat(email["date"]), body=email["body"],
    )
    header = chunking.header_context(parsed)
    return [header + c for c in chunking.split_text(parsed.body, chunk_chars, overlap) or [""]]


def index_inbox(dataset: dict, chunk_chars: int, overlap: int) -> tuple[str, str, dict[str, str]]:
    """Creates an eval user + account and indexes every email. Returns ids and db->dataset map."""
    user = repo.upsert_user(f"rag-eval-{uuid4()}", "rag-eval@example.test")
    user_id = str(user["id"])
    account = repo.create_account(user_id, "rag-eval@example.test", "arn:eval")
    account_id = str(account["id"])

    db_to_dataset: dict[str, str] = {}
    for email in dataset["emails"]:
        email_id = repo.insert_email(
            user_id=user_id, account_id=account_id, provider_message_id=email["id"],
            thread_id=email["thread"], subject=email["subject"], sender=email["from"],
            recipients=email["to"], sent_at=datetime.fromisoformat(email["date"]),
            snippet=email["body"][:100], labels=["INBOX"], s3_key=f"eval/{email['id']}",
        )
        chunks = build_chunks(email, chunk_chars, overlap)
        repo.insert_chunks(user_id, account_id, email_id,
                           list(zip(chunks, embeddings.embed_many(chunks), strict=True)))
        db_to_dataset[email_id] = email["id"]
    return user_id, account_id, db_to_dataset


def run_config(dataset, user_id, db_to_dataset, top_k, question_vectors, with_answers):
    results = []
    for q in dataset["questions"]:
        start = time.perf_counter()
        chunks = repo.search_chunks(user_id, question_vectors[q["id"]], top_k)
        retrieval_seconds = time.perf_counter() - start
        retrieved = [db_to_dataset[str(c["email_id"])] for c in chunks]

        answer = answer_seconds = None
        cited: list[str] = []
        if with_answers:
            start = time.perf_counter()
            answer = llm.answer_question(q["question"], chunks) if chunks else ""
            answer_seconds = time.perf_counter() - start
            cited = [retrieved[i - 1] for i in sorted(cited_indices(answer))
                     if 1 <= i <= len(retrieved)]

        results.append(score_question(q, retrieved, answer, cited, retrieval_seconds, answer_seconds))
    return results


def print_table(rows: list[dict]) -> None:
    cols = ["chunk_chars", "top_k", "hit_rate", "recall", "mrr", "answer_accuracy",
            "citation_precision", "abstain_accuracy", "answer_p50_s", "answer_p90_s"]
    print(" | ".join(cols))
    print(" | ".join("---" for _ in cols))
    for row in rows:
        print(" | ".join("" if row.get(c) is None else str(row[c]) for c in cols))


def print_failures(results) -> None:
    for r in results:
        if r.retrieval_hit is False or r.answer_correct is False or r.abstained_correctly is False:
            print(f"  {r.id} {r.question!r}\n    expected={r.expected_emails} "
                  f"retrieved={r.retrieved_emails[:5]} cited={r.cited_emails}\n    answer={r.answer!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--chunk-chars", type=int, nargs="+", default=[chunking.CHUNK_CHARS])
    parser.add_argument("--overlap", type=int, default=chunking.OVERLAP_CHARS)
    parser.add_argument("--top-k", type=int, nargs="+", default=[8])
    parser.add_argument("--no-answers", action="store_true", help="score retrieval only (no Claude calls)")
    parser.add_argument("--keep", action="store_true", help="keep the eval user's data afterwards")
    parser.add_argument("--show-failures", action="store_true")
    args = parser.parse_args()

    dataset = load_dataset()
    question_vectors = {q["id"]: embeddings.embed(q["question"]) for q in dataset["questions"]}

    summary_rows, report = [], {"started_at": datetime.now(UTC).isoformat(), "configs": []}
    for chunk_chars in args.chunk_chars:
        user_id, _account_id, db_to_dataset = index_inbox(dataset, chunk_chars, args.overlap)
        try:
            for top_k in args.top_k:
                results = run_config(dataset, user_id, db_to_dataset, top_k, question_vectors,
                                     with_answers=not args.no_answers)
                row = {"chunk_chars": chunk_chars, "overlap": args.overlap, "top_k": top_k,
                       **summarize(results)}
                summary_rows.append(row)
                report["configs"].append({**row, "results": as_dicts(results)})
                if args.show_failures:
                    print(f"\nFailures for chunk_chars={chunk_chars}, top_k={top_k}:")
                    print_failures(results)
        finally:
            if not args.keep:
                repo.delete_user(user_id)

    print()
    print_table(summary_rows)
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
    out.write_text(json.dumps(report, indent=2, default=str))
    print(f"\nSaved {out}")


if __name__ == "__main__":
    main()
