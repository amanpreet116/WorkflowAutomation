"""Unit tests for the scheduled-trigger scanning logic (no DB / broker needed)."""

from __future__ import annotations

from datetime import datetime, timezone

from croniter import croniter

from app.workers.scheduler import active_cron


def _graph(cron=None, *, active=None, kind="scheduled_task"):
    config = {}
    if cron is not None:
        config["cron"] = cron
    if active is not None:
        config["active"] = active
    return {
        "nodes": [
            {"id": "s1", "type": "generic", "data": {"kind": kind, "config": config}}
        ],
        "edges": [],
    }


def test_active_cron_found():
    assert active_cron(_graph("*/5 * * * *")) == "*/5 * * * *"


def test_active_cron_none_without_scheduled_node():
    assert active_cron(_graph("* * * * *", kind="http_request")) is None


def test_active_cron_ignores_inactive():
    assert active_cron(_graph("* * * * *", active=False)) is None


def test_active_cron_ignores_empty_and_invalid():
    assert active_cron(_graph("")) is None
    assert active_cron(_graph("not a cron")) is None


def test_active_cron_empty_graph():
    assert active_cron({}) is None
    assert active_cron(None) is None


def test_cron_match_semantics():
    # "every minute" always matches; a specific time only matches that minute.
    now = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
    assert croniter.match("* * * * *", now)
    assert croniter.match("0 9 * * *", now)
    assert not croniter.match("0 10 * * *", now)
