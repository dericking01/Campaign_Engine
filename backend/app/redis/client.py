"""One lazily-created Redis client per process (thread-safe connection pool).

Short socket timeouts so a dead Redis surfaces as a fast exception (which
the dispatch path turns into fail-closed behaviour) instead of a hang.
"""

from __future__ import annotations

import threading

import redis

from app.core.config import get_settings

settings = get_settings()
_client: redis.Redis | None = None
_lock = threading.Lock()


def get_redis() -> redis.Redis:
    global _client
    with _lock:
        if _client is None:
            _client = redis.Redis(
                host=settings.redis_host,
                port=settings.redis_port,
                db=settings.redis_db,
                socket_timeout=2.0,
                socket_connect_timeout=2.0,
                health_check_interval=15,
            )
        return _client
