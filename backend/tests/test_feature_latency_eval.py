from evals.run_feature_latency_eval import build_threads, percentile, summarize_samples


def test_percentile_and_summary_metrics():
    samples = [
        {"seconds": 1.0, "error": None},
        {"seconds": 2.0, "error": None},
        {"seconds": 8.0, "error": None},
        {"seconds": 0.2, "error": "timeout"},
    ]

    assert percentile([1.0, 2.0, 8.0], 50) == 2.0
    assert summarize_samples(samples, 10.0) == {
        "requests": 4,
        "successful": 3,
        "errors": 1,
        "target_seconds": 10.0,
        "within_target": 3,
        "within_target_rate": 1.0,
        "min_s": 1.0,
        "mean_s": 3.667,
        "p50_s": 2.0,
        "p90_s": 8.0,
        "max_s": 8.0,
    }


def test_build_threads_groups_messages_in_date_order():
    dataset = {
        "emails": [
            {
                "thread": "one",
                "from": "Later <later@example.test>",
                "date": "2026-01-02T00:00:00+00:00",
                "subject": "Re: Test",
                "body": "Second",
            },
            {
                "thread": "one",
                "from": "Earlier <earlier@example.test>",
                "date": "2026-01-01T00:00:00+00:00",
                "subject": "Test",
                "body": "First",
            },
            {
                "thread": "two",
                "from": "Other <other@example.test>",
                "date": "2026-01-03T00:00:00+00:00",
                "subject": "Other",
                "body": "Only",
            },
        ]
    }

    threads = build_threads(dataset)

    assert [thread_id for thread_id, _ in threads] == ["one", "two"]
    assert [email["body"] for email in threads[0][1]] == ["First", "Second"]
