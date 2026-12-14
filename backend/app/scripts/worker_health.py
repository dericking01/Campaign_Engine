"""Container healthcheck for workers: healthy while this container's own
heartbeat (worker:heartbeat:<WORKER_TYPE>:<hostname>, written by
app.workers.runtime.Heartbeat) is fresh. A worker stuck in a loop, unable
to reach Redis, or dead-but-not-exited turns the container unhealthy.

    python -m app.scripts.worker_health --check
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time

MAX_AGE_S = int(os.environ.get("WORKER_HEARTBEAT_MAX_AGE_S", "45"))


def check() -> int:
    from app.redis.client import get_redis

    wtype = os.environ.get("WORKER_TYPE", "unknown")
    key = f"worker:heartbeat:{wtype}:{socket.gethostname()}"
    try:
        raw = get_redis().get(key)
    except Exception as exc:  # noqa: BLE001
        print(f"unhealthy: redis unavailable ({type(exc).__name__})")
        return 1
    if not raw:
        print(f"unhealthy: no heartbeat for {wtype}")
        return 1
    try:
        ts = float(json.loads(raw)["ts"]) if raw.startswith(b"{") else float(raw)
    except (ValueError, KeyError):
        print("unhealthy: unreadable heartbeat")
        return 1
    age = time.time() - ts
    if age > MAX_AGE_S:
        print(f"unhealthy: heartbeat {age:.0f}s old")
        return 1
    print(f"ok: {wtype} heartbeat {age:.0f}s old")
    return 0


if __name__ == "__main__":
    sys.exit(check() if "--check" in sys.argv else 2)
