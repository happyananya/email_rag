"""Render the latest RAG and feature-latency JSON results as Markdown and SVG charts."""

import argparse
import html
import json
from datetime import UTC, datetime
from pathlib import Path

RESULTS_DIR = Path(__file__).with_name("results")


def latest_result(kind: str) -> Path:
    candidates = sorted(RESULTS_DIR.glob("*.json"), reverse=True)
    for path in candidates:
        data = json.loads(path.read_text())
        is_latency = data.get("kind") == "feature_latency"
        if (kind == "latency" and is_latency) or (kind == "rag" and "configs" in data):
            return path
    raise FileNotFoundError(f"No {kind} result found in {RESULTS_DIR}")


def bar_chart(
    title: str,
    rows: list[tuple[str, float, str]],
    maximum: float,
    unit: str,
    output: Path,
) -> None:
    width, left, bar_width = 760, 180, 500
    height = 92 + len(rows) * 54
    elements = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">',
        '<style>text{font-family:system-ui,sans-serif;fill:#172033}.title{font-size:20px;font-weight:700}'
        '.label{font-size:14px}.value{font-size:14px;font-weight:700}.track{fill:#e9edf5}</style>',
        '<rect width="100%" height="100%" rx="12" fill="#fff"/>',
        f'<text class="title" x="24" y="36">{html.escape(title)}</text>',
    ]
    for index, (label, value, color) in enumerate(rows):
        y = 68 + index * 54
        fill_width = max(0, min(bar_width, bar_width * value / maximum))
        elements.extend(
            [
                f'<text class="label" x="24" y="{y + 18}">{html.escape(label)}</text>',
                f'<rect class="track" x="{left}" y="{y}" width="{bar_width}" height="22" rx="5"/>',
                f'<rect x="{left}" y="{y}" width="{fill_width:.1f}" height="22" rx="5" '
                f'fill="{color}"/>',
                f'<text class="value" x="{left + bar_width + 12}" y="{y + 17}">'
                f'{value:g}{html.escape(unit)}</text>',
            ]
        )
    elements.append("</svg>")
    output.write_text("\n".join(elements))


def percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rag", type=Path)
    parser.add_argument("--latency", type=Path)
    parser.add_argument("--endpoint", type=Path)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()

    output_dir = args.output_dir or RESULTS_DIR / "published"
    rag_path = args.rag or latest_result("rag")
    latency_path = args.latency or latest_result("latency")
    endpoint_path = args.endpoint or output_dir / "deployed-endpoint-results.json"
    rag = json.loads(rag_path.read_text())
    latency = json.loads(latency_path.read_text())
    endpoint = json.loads(endpoint_path.read_text()) if endpoint_path.exists() else None
    config = rag["configs"][0]

    output_dir.mkdir(parents=True, exist_ok=True)

    quality_rows = [
        ("Retrieval hit rate", config["hit_rate"] * 100, "#2357d9"),
        ("Retrieval recall", config["recall"] * 100, "#2357d9"),
        ("Answer accuracy", config["answer_accuracy"] * 100, "#2f855a"),
        ("Citation precision", config["citation_precision"] * 100, "#2f855a"),
        ("Abstention accuracy", config["abstain_accuracy"] * 100, "#2f855a"),
    ]
    bar_chart("RAG evaluation quality", quality_rows, 100, "%", output_dir / "rag-quality.svg")

    latency_rows = [
        ("Summary p50", latency["summary"]["p50_s"], "#2357d9"),
        ("Summary p90", latency["summary"]["p90_s"], "#6d8ce8"),
        ("Summary target", latency["summary"]["target_seconds"], "#9aa4b5"),
        ("Draft p50", latency["draft"]["p50_s"], "#2f855a"),
        ("Draft p90", latency["draft"]["p90_s"], "#62a77f"),
        ("Draft target", latency["draft"]["target_seconds"], "#9aa4b5"),
    ]
    maximum = max(value for _, value, _ in latency_rows) * 1.1
    bar_chart("Bedrock feature latency", latency_rows, maximum, "s", output_dir / "latency.svg")

    endpoint_section = ""
    endpoint_source = ""
    charts = ["rag-quality.svg", "latency.svg"]
    if endpoint:
        endpoint_rows = [
            ("Summary p50", endpoint["summary"]["p50_s"], "#2357d9"),
            ("Summary p90", endpoint["summary"]["p90_s"], "#6d8ce8"),
            ("Summary target", endpoint["summary"]["target_s"], "#9aa4b5"),
            ("Draft p50", endpoint["draft"]["p50_s"], "#2f855a"),
            ("Draft p90", endpoint["draft"]["p90_s"], "#62a77f"),
            ("Draft target", endpoint["draft"]["target_s"], "#9aa4b5"),
            ("Ask p50", endpoint["ask"]["p50_s"], "#8b5cf6"),
            ("Ask p90", endpoint["ask"]["p90_s"], "#a78bfa"),
        ]
        endpoint_maximum = max(value for _, value, _ in endpoint_rows) * 1.1
        bar_chart(
            "Deployed endpoint latency",
            endpoint_rows,
            endpoint_maximum,
            "s",
            output_dir / "deployed-endpoint-latency.svg",
        )
        charts.append("deployed-endpoint-latency.svg")
        deployed_summary = endpoint["summary"]
        deployed_draft = endpoint["draft"]
        deployed_ask = endpoint["ask"]
        deployed_summary_row = (
            f'| Summary | {deployed_summary["requests"]} | {deployed_summary["errors"]} | '
            f'{percent(deployed_summary["within_target_rate"])} | '
            f'{deployed_summary["mean_s"]:.2f} s | {deployed_summary["p50_s"]:.2f} s | '
            f'{deployed_summary["p90_s"]:.2f} s | {deployed_summary["max_s"]:.2f} s | '
            f'< {deployed_summary["target_s"]:g} s |'
        )
        deployed_draft_row = (
            f'| Draft reply | {deployed_draft["requests"]} | {deployed_draft["errors"]} | '
            f'{percent(deployed_draft["within_target_rate"])} | '
            f'{deployed_draft["mean_s"]:.2f} s | {deployed_draft["p50_s"]:.2f} s | '
            f'{deployed_draft["p90_s"]:.2f} s | {deployed_draft["max_s"]:.2f} s | '
            f'< {deployed_draft["target_s"]:g} s |'
        )
        deployed_ask_row = (
            f'| Ask | {deployed_ask["requests"]} | {deployed_ask["errors"]} | — | '
            f'{deployed_ask["mean_s"]:.2f} s | {deployed_ask["p50_s"]:.2f} s | '
            f'{deployed_ask["p90_s"]:.2f} s | {deployed_ask["max_s"]:.2f} s | Not specified |'
        )
        endpoint_section = f"""
## Deployed endpoint latency

These measurements use an authenticated browser and the live AWS application. They include API
Gateway, Cognito authorization, Lambda, storage access, Bedrock, response handling and UI rendering.
Only aggregate timings were retained; no mailbox or generated content was saved.

| Feature | Requests | Errors | Within target | Mean | p50 | p90 | Maximum | Target |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{deployed_summary_row}
{deployed_draft_row}
{deployed_ask_row}

![Deployed endpoint latency](deployed-endpoint-latency.svg)
"""
        endpoint_source = "- Deployed endpoint results: `deployed-endpoint-results.json`"

    summary = latency["summary"]
    draft = latency["draft"]
    summary_row = (
        f'| Summary | {summary["requests"]} | {summary["errors"]} | '
        f'{percent(summary["within_target_rate"])} | {summary["mean_s"]:.2f} s | '
        f'{summary["p50_s"]:.2f} s | {summary["p90_s"]:.2f} s | '
        f'{summary["max_s"]:.2f} s | < {summary["target_seconds"]:g} s |'
    )
    draft_row = (
        f'| Draft reply | {draft["requests"]} | {draft["errors"]} | '
        f'{percent(draft["within_target_rate"])} | {draft["mean_s"]:.2f} s | '
        f'{draft["p50_s"]:.2f} s | {draft["p90_s"]:.2f} s | '
        f'{draft["max_s"]:.2f} s | < {draft["target_seconds"]:g} s |'
    )

    report = f"""# Email RAG evaluation results

Generated: {datetime.now(UTC).isoformat()}

## Methodology

- RAG evaluation: 18 synthetic emails and {config['questions']} questions, including two
  questions whose answers are absent from the inbox.
- Retrieval configuration: {config['chunk_chars']}-character chunks, {config['overlap']}-character
  overlap, top-{config['top_k']} retrieval, Titan Text Embeddings V2 and Claude Haiku 4.5.
- Feature latency: {latency['runs_per_feature']} requests per feature using representative synthetic
  threads and the same service functions used by the application API.
- Deployed endpoint latency: ten summaries on distinct uncached threads, ten drafts and ten inbox
  questions through an authenticated browser session. No mailbox content was retained.
- All measurements are single-client observations from one run, not a concurrency or load test.

## RAG quality

| Metric | Result |
| --- | ---: |
| Retrieval hit rate | {percent(config['hit_rate'])} |
| Retrieval recall | {percent(config['recall'])} |
| Mean reciprocal rank | {config['mrr']:.3f} |
| Answer accuracy | {percent(config['answer_accuracy'])} |
| Citation precision | {percent(config['citation_precision'])} |
| Abstention accuracy | {percent(config['abstain_accuracy'])} |
| Answer latency p50 | {config['answer_p50_s']:.2f} s |
| Answer latency p90 | {config['answer_p90_s']:.2f} s |

![RAG quality](rag-quality.svg)

## Summary and draft latency

| Feature | Requests | Errors | Within target | Mean | p50 | p90 | Maximum | Target |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{summary_row}
{draft_row}

![Feature latency](latency.svg)

{endpoint_section}

## Interpretation

The synthetic evaluation demonstrates retrieval coverage, grounded answers, citations, abstention,
and interactive feature latency for the tested configuration. The deployed run also demonstrates
the latency targets in one authenticated warm session. These results do not establish production
availability, concurrent-user throughput, or behavior for every real-world mailbox.

## Source results

- Complete RAG results: `rag-results.json`
- Complete feature latency results: `feature-latency-results.json`
{endpoint_source}
"""
    (output_dir / "evaluation-report.md").write_text(report)
    (output_dir / "rag-results.json").write_text(json.dumps(rag, indent=2))
    (output_dir / "feature-latency-results.json").write_text(json.dumps(latency, indent=2))
    (output_dir / "evaluation-results.json").write_text(
        json.dumps(
            {
                "generated_at": datetime.now(UTC).isoformat(),
                "rag_source": rag_path.name,
                "latency_source": latency_path.name,
                "endpoint_source": endpoint_path.name if endpoint else None,
                "report": "evaluation-report.md",
                "charts": charts,
            },
            indent=2,
        )
    )
    print(f"Saved report and charts to {output_dir}")


if __name__ == "__main__":
    main()
