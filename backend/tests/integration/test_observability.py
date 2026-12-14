"""GET /system/metrics snapshot and the worker healthcheck, against the
staging scratch DB and Redis DB 9."""

import json
import socket
import time

from app.observability import metrics, snapshot
from app.redis.client import get_redis
from app.scripts import worker_health
from app.workers.runtime import Heartbeat


def test_snapshot_reports_tps_workers_freshness_and_outbox(db, monkeypatch):
    for _ in range(7):
        metrics.incr("dispatch:SMS:gateway_requests", rate=True)
    Heartbeat("dispatch-sms", every=0).beat()
    snap = snapshot.snapshot(db)
    assert snap["redis"] == "ok"
    assert snap["throughput"]["SMS"]["limit_tps"] == 140
    assert snap["throughput"]["GLOBAL"]["limit_tps"] == 200
    assert any(w["worker_type"] == "dispatch-sms" and w["healthy"] for w in snap["workers"])
    assert {"unpublished", "oldest_unpublished_age_s"} <= set(snap["outbox"])
    assert isinstance(snap["projection_freshness"], list)
    assert isinstance(snap["active_runs"], list)


def test_worker_healthcheck(monkeypatch):
    monkeypatch.setenv("WORKER_TYPE", "itest-worker")
    assert worker_health.check() == 1  # no heartbeat yet
    Heartbeat("itest-worker", every=0).beat()
    assert worker_health.check() == 0
    key = f"worker:heartbeat:itest-worker:{socket.gethostname()}"
    get_redis().set(key, json.dumps({"ts": int(time.time()) - 600}), ex=60)
    assert worker_health.check() == 1  # stale
