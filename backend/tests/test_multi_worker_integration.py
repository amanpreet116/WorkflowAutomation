"""Opt-in validation of workflow execution across three Celery replicas.

Run with the complete Docker stack and API available:
    WFP_MULTI_WORKER_TEST=1 pytest tests/test_multi_worker_integration.py -v
"""

from __future__ import annotations

import concurrent.futures
import os
import time
import uuid

import httpx
import pytest

from app.workers.celery_app import celery_app

pytestmark = pytest.mark.skipif(
    os.environ.get("WFP_MULTI_WORKER_TEST") != "1",
    reason="requires the three-worker Docker integration stack",
)

API_URL = os.environ.get("WFP_BASE_URL", "http://127.0.0.1:8000")
RABBITMQ_API_URL = os.environ.get(
    "WFP_RABBITMQ_API_URL", "http://127.0.0.1:15672/api"
)
RABBITMQ_USER = os.environ.get("RABBITMQ_USER", "workflow")
RABBITMQ_PASSWORD = os.environ.get("RABBITMQ_PASSWORD", "workflow")

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled", "skipped"}


def _branched_graph(index: int) -> dict:
    nodes = [
        {
            "id": "start",
            "type": "generic",
            "data": {"kind": "scheduled_task", "label": "Start", "config": {}},
        }
    ]
    edges = []
    for branch in range(4):
        branch_id = f"branch-{branch}"
        nodes.append(
            {
                "id": branch_id,
                "type": "generic",
                "data": {
                    "kind": "placeholder",
                    "label": f"Run {index} branch {branch}",
                    "config": {},
                },
            }
        )
        edges.append(
            {"id": f"start-{branch}", "source": "start", "target": branch_id}
        )
    nodes.append(
        {
            "id": "join",
            "type": "generic",
            "data": {"kind": "placeholder", "label": "Join", "config": {}},
        }
    )
    edges.extend(
        {"id": f"branch-{branch}-join", "source": f"branch-{branch}", "target": "join"}
        for branch in range(4)
    )
    return {"nodes": nodes, "edges": edges}


def _worker_totals() -> dict[str, int]:
    stats = celery_app.control.inspect(timeout=5).stats() or {}
    return {
        worker: sum(data.get("total", {}).values())
        for worker, data in stats.items()
    }


def _wait_for_runs(client: httpx.Client, workflow_runs: list[tuple[str, str]]) -> list[dict]:
    deadline = time.monotonic() + 120
    remaining = set(workflow_runs)
    details: dict[tuple[str, str], dict] = {}
    while remaining and time.monotonic() < deadline:
        for workflow_id, run_id in list(remaining):
            response = client.get(f"/workflows/{workflow_id}/runs/{run_id}")
            response.raise_for_status()
            detail = response.json()
            if detail["status"] in TERMINAL_STATUSES:
                details[(workflow_id, run_id)] = detail
                remaining.remove((workflow_id, run_id))
        if remaining:
            time.sleep(0.5)
    assert not remaining, f"runs did not finish within 120 seconds: {remaining}"
    return [details[key] for key in workflow_runs]


def test_five_concurrent_branched_workflows_use_all_worker_replicas():
    before = _worker_totals()
    assert len(before) == 3, f"expected exactly 3 Celery workers, found {before}"

    consumers = httpx.get(
        f"{RABBITMQ_API_URL}/consumers",
        auth=(RABBITMQ_USER, RABBITMQ_PASSWORD),
        timeout=10,
    )
    consumers.raise_for_status()
    worker_consumers = [
        item for item in consumers.json() if item.get("queue", {}).get("name") == "celery"
    ]
    assert len(worker_consumers) >= 3, (
        f"RabbitMQ reports fewer than 3 consumers on the celery queue: {worker_consumers}"
    )

    with httpx.Client(base_url=API_URL, timeout=15) as client:
        email = f"multi-worker-{uuid.uuid4().hex[:10]}@example.com"
        password = "testpass123"
        register = client.post("/auth/register", json={"email": email, "password": password})
        register.raise_for_status()
        login = client.post("/auth/login", json={"email": email, "password": password})
        login.raise_for_status()
        client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

        workflows = []
        for index in range(5):
            response = client.post(
                "/workflows",
                json={"name": f"multi-worker-{index}", "graph_json": _branched_graph(index)},
            )
            response.raise_for_status()
            workflows.append(response.json()["id"])

        def trigger(workflow_id: str) -> tuple[str, str]:
            response = client.post(f"/workflows/{workflow_id}/run")
            response.raise_for_status()
            return workflow_id, response.json()["id"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            workflow_runs = list(pool.map(trigger, workflows))

        details = _wait_for_runs(client, workflow_runs)

    for detail in details:
        assert detail["status"] == "succeeded", detail
        executions = detail["node_executions"]
        assert len(executions) == 6
        assert len({execution["node_id"] for execution in executions}) == 6
        assert all(execution["status"] == "succeeded" for execution in executions)
        assert all(execution["retry_count"] == 0 for execution in executions)
        assert all(execution["started_at"] is not None for execution in executions)
        assert all(execution["finished_at"] is not None for execution in executions)

    after = _worker_totals()
    deltas = {worker: after.get(worker, 0) - count for worker, count in before.items()}
    assert all(delta > 0 for delta in deltas.values()), (
        f"tasks were not distributed across every worker replica: {deltas}"
    )
