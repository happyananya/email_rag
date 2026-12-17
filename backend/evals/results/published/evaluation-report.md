# Email RAG evaluation results

Generated: 2026-12-17T05:09:22.171506+00:00

## Methodology

- RAG evaluation: 18 synthetic emails and 24 questions, including two
  questions whose answers are absent from the inbox.
- Retrieval configuration: 1500-character chunks, 200-character
  overlap, top-8 retrieval, Titan Text Embeddings V2 and Claude Haiku 4.5.
- Feature latency: 10 requests per feature using representative synthetic
  threads and the same service functions used by the application API.
- Deployed endpoint latency: ten summaries on distinct uncached threads, ten drafts and ten inbox
  questions through an authenticated browser session. No mailbox content was retained.
- All measurements are single-client observations from one run, not a concurrency or load test.

## RAG quality

| Metric | Result |
| --- | ---: |
| Retrieval hit rate | 100.0% |
| Retrieval recall | 100.0% |
| Mean reciprocal rank | 0.909 |
| Answer accuracy | 100.0% |
| Citation precision | 97.7% |
| Abstention accuracy | 100.0% |
| Answer latency p50 | 0.90 s |
| Answer latency p90 | 1.01 s |

![RAG quality](rag-quality.svg)

## Summary and draft latency

| Feature | Requests | Errors | Within target | Mean | p50 | p90 | Maximum | Target |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Summary | 10 | 0 | 100.0% | 0.99 s | 0.92 s | 1.13 s | 1.19 s | < 10 s |
| Draft reply | 10 | 0 | 100.0% | 0.83 s | 0.82 s | 0.97 s | 0.98 s | < 15 s |

![Feature latency](latency.svg)


## Deployed endpoint latency

These measurements use an authenticated browser and the live AWS application. They include API
Gateway, Cognito authorization, Lambda, storage access, Bedrock, response handling and UI rendering.
Only aggregate timings were retained; no mailbox or generated content was saved.

| Feature | Requests | Errors | Within target | Mean | p50 | p90 | Maximum | Target |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Summary | 10 | 0 | 100.0% | 2.09 s | 1.96 s | 2.60 s | 3.75 s | < 10 s |
| Draft reply | 10 | 0 | 100.0% | 1.30 s | 1.20 s | 1.55 s | 2.28 s | < 15 s |
| Ask | 10 | 0 | — | 3.44 s | 3.31 s | 3.94 s | 3.94 s | Not specified |

![Deployed endpoint latency](deployed-endpoint-latency.svg)


## Interpretation

The synthetic evaluation demonstrates retrieval coverage, grounded answers, citations, abstention,
and interactive feature latency for the tested configuration. The deployed run also demonstrates
the latency targets in one authenticated warm session. These results do not establish production
availability, concurrent-user throughput, or behavior for every real-world mailbox.

## Source results

- Complete RAG results: `rag-results.json`
- Complete feature latency results: `feature-latency-results.json`
- Deployed endpoint results: `deployed-endpoint-results.json`
