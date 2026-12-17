"""Measure Bedrock latency for the user-facing summary and draft features.

The benchmark uses representative synthetic threads from ``evals/dataset.json`` and calls the
same service functions used by the API. Results are printed and saved as timestamped JSON under
``evals/results``. Calls alternate order between runs to reduce summary-first ordering bias.
"""

import argparse
import json
import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from email_rag.config import settings
from email_rag.services import llm
from evals.scoring import load_dataset

RESULTS_DIR = Path(__file__).with_name("results")


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))
    return ordered[index]


def summarize_samples(samples: list[dict[str, Any]], target_seconds: float) -> dict[str, Any]:
    successful = [sample for sample in samples if sample["error"] is None]
    durations = [sample["seconds"] for sample in successful]
    if not durations:
        return {
            "requests": len(samples),
            "successful": 0,
            "errors": len(samples),
            "target_seconds": target_seconds,
        }
    within_target = sum(duration < target_seconds for duration in durations)
    return {
        "requests": len(samples),
        "successful": len(successful),
        "errors": len(samples) - len(successful),
        "target_seconds": target_seconds,
        "within_target": within_target,
        "within_target_rate": round(within_target / len(durations), 3),
        "min_s": round(min(durations), 3),
        "mean_s": round(statistics.fmean(durations), 3),
        "p50_s": round(percentile(durations, 50), 3),
        "p90_s": round(percentile(durations, 90), 3),
        "max_s": round(max(durations), 3),
    }


def build_threads(dataset: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for email in dataset["emails"]:
        grouped.setdefault(email["thread"], []).append(
            {
                "sender": email["from"],
                "sent_at": email["date"],
                "subject": email["subject"],
                "body": email["body"],
            }
        )
    for emails in grouped.values():
        emails.sort(key=lambda email: email["sent_at"])
    # Put multi-message threads first, then use a stable name order for reproducible sampling.
    return sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))


def measure(
    feature: str,
    thread_id: str,
    emails: list[dict[str, Any]],
    call: Callable[[], str],
) -> dict[str, Any]:
    started = time.perf_counter()
    output = ""
    error = None
    try:
        output = call()
    except Exception as exc:  # Preserve failed requests as benchmark evidence.
        error = f"{type(exc).__name__}: {exc}"
    seconds = time.perf_counter() - started
    return {
        "feature": feature,
        "thread_id": thread_id,
        "message_count": len(emails),
        "input_chars": sum(len(email["body"]) for email in emails),
        "output_chars": len(output),
        "seconds": round(seconds, 3),
        "error": error,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=10, help="requests per feature")
    parser.add_argument("--summary-target", type=float, default=10.0)
    parser.add_argument("--draft-target", type=float, default=15.0)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    threads = build_threads(load_dataset())
    started_at = datetime.now(UTC)
    samples: dict[str, list[dict[str, Any]]] = {"summary": [], "draft": []}

    for index in range(args.runs):
        thread_id, emails = threads[index % len(threads)]
        calls = [
            (
                "summary",
                lambda current=emails: llm.summarize_thread(current),
            ),
            (
                "draft",
                lambda current=emails: llm.draft_reply(current, "professional", "short"),
            ),
        ]
        if index % 2:
            calls.reverse()
        for feature, call in calls:
            sample = measure(feature, thread_id, emails, call)
            samples[feature].append(sample)
            status = sample["error"] or f'{sample["seconds"]:.3f}s'
            print(f"{index + 1:02d}/{args.runs} {feature:<7} {thread_id:<18} {status}")

    report = {
        "kind": "feature_latency",
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "model_id": settings().llm_model_id,
        "region": settings().aws_region,
        "dataset": "evals/dataset.json (synthetic)",
        "runs_per_feature": args.runs,
        "summary": summarize_samples(samples["summary"], args.summary_target),
        "draft": summarize_samples(samples["draft"], args.draft_target),
        "samples": samples,
    }

    print("\nfeature | requests | errors | target_s | within_target | p50_s | p90_s | max_s")
    print("--- | --- | --- | --- | --- | --- | --- | ---")
    for feature in ("summary", "draft"):
        row = report[feature]
        print(
            f'{feature} | {row["requests"]} | {row["errors"]} | {row["target_seconds"]} | '
            f'{row.get("within_target_rate", 0):.1%} | {row.get("p50_s", "")} | '
            f'{row.get("p90_s", "")} | {row.get("max_s", "")}'
        )

    RESULTS_DIR.mkdir(exist_ok=True)
    output = RESULTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-feature-latency.json"
    output.write_text(json.dumps(report, indent=2))
    print(f"\nSaved {output}")


if __name__ == "__main__":
    main()
