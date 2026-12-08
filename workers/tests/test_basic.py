import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("scrape_enabled", ["true", "false"])
def test_beat_schedule(scrape_enabled):
    result = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "from workers.app import celery_app; "
            "celery_app.loader.import_default_modules(); "
            "tasks = [entry['task'] for entry in celery_app.conf.beat_schedule.values()]; "
            "assert all(task in celery_app.tasks for task in tasks); "
            "print(*tasks, sep=chr(10))",
        ],
        env={**os.environ, "CELERY_SCRAPE_ENABLED": scrape_enabled},
        text=True,
    )

    expected = [
        "tasks.touch_heartbeat",
        "tasks.process_drip_campaign",
        "tasks.process_lead_digests",
        "tasks.process_outbox",
        "tasks.sweep_stale_jobs",
        "tasks.purge_expired_product_events",
    ]
    if scrape_enabled == "true":
        expected.append("tasks.scrape_jobs")
    assert sorted(result.splitlines()) == sorted(expected)
