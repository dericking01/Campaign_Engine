"""Unit tests: trusted-proxy client IP resolution and auth throttling
(including the Redis-down policy), with an in-memory Redis stand-in."""

from types import SimpleNamespace

import pytest
import redis

from app.core import client_ip as cip
from app.core.config import get_settings
from app.services import auth_throttle as th


def _req(peer, headers=None):
    return SimpleNamespace(client=SimpleNamespace(host=peer) if peer else None,
                           headers={k.lower(): v for k, v in (headers or {}).items()})


@pytest.fixture
def proxies(monkeypatch):
    def set_(value):
        monkeypatch.setattr(get_settings(), "trusted_proxy_cidrs", value)
        cip._networks.cache_clear()
    yield set_
    cip._networks.cache_clear()


def test_headers_ignored_without_trusted_proxies(proxies):
    proxies("")
    r = _req("10.250.250.9", {"X-Real-IP": "203.0.113.7", "X-Forwarded-For": "198.51.100.1"})
    assert cip.client_ip(r) == "10.250.250.9"


def test_headers_ignored_from_untrusted_peer(proxies):
    proxies("10.250.250.0/24")
    r = _req("192.0.2.50", {"X-Real-IP": "203.0.113.7"})
    assert cip.client_ip(r) == "192.0.2.50"


def test_x_real_ip_from_trusted_proxy(proxies):
    proxies("10.250.250.0/24")
    assert cip.client_ip(_req("10.250.250.9", {"X-Real-IP": "203.0.113.7"})) == "203.0.113.7"


def test_forwarded_for_rightmost_untrusted_hop(proxies):
    proxies("10.250.250.0/24,172.16.0.0/12")
    r = _req("10.250.250.9", {"X-Forwarded-For": "1.2.3.4, 203.0.113.7, 172.17.0.1"})
    assert cip.client_ip(r) == "203.0.113.7"  # a spoofed leftmost entry is not used


def test_garbage_header_falls_back_to_peer(proxies):
    proxies("10.250.250.0/24")
    assert cip.client_ip(_req("10.250.250.9", {"X-Real-IP": "not-an-ip"})) == "10.250.250.9"


class FakeRedis:
    def __init__(self):
        self.data: dict[str, int] = {}
        self.down = False

    def _guard(self):
        if self.down:
            raise redis.ConnectionError("down")

    def eval(self, _script, _n, key, window):
        self._guard()
        self.data[key] = self.data.get(key, 0) + 1
        return [self.data[key], int(window)]

    def pipeline(self):
        outer = self

        class P:
            def __init__(self):
                self.ops = []

            def get(self, k):
                self.ops.append(("get", k))

            def ttl(self, k):
                self.ops.append(("ttl", k))

            def execute(self):
                outer._guard()
                return [outer.data.get(k) if op == "get" else 60 for op, k in self.ops]
        return P()

    def delete(self, key):
        self._guard()
        self.data.pop(key, None)


@pytest.fixture
def fake(monkeypatch):
    f = FakeRedis()
    monkeypatch.setattr(th, "get_redis", lambda: f)
    th._local.clear()
    s = get_settings()
    monkeypatch.setattr(s, "login_max_failures_per_identifier", 3)
    monkeypatch.setattr(s, "otp_max_requests_per_user", 2)
    return f


def test_identifier_locks_after_failures_and_resets_on_success(fake):
    for _ in range(3):
        th.check("login:id", "ops@example.test")
        th.record_failure("login:id", "ops@example.test")
    with pytest.raises(th.Throttled) as e:
        th.check("login:id", "ops@example.test")
    assert e.value.retry_after >= 1
    th.check("login:id", "other@example.test")  # other identifiers unaffected
    th.reset("login:id", "ops@example.test")
    th.check("login:id", "ops@example.test")


def test_keys_do_not_contain_identifier(fake):
    th.record_failure("login:id", "ops@example.test")
    assert all("example" not in k for k in fake.data)


def test_otp_requests_capped(fake):
    th.hit("otp:user", "user:1", fail_closed=True)
    th.hit("otp:user", "user:1", fail_closed=True)
    with pytest.raises(th.Throttled):
        th.hit("otp:user", "user:1", fail_closed=True)


def test_otp_paths_fail_closed_when_redis_down(fake):
    fake.down = True
    with pytest.raises(th.ThrottleUnavailable):
        th.hit("otp:user", "user:1", fail_closed=True)
    with pytest.raises(th.ThrottleUnavailable):
        th.hit("otp:verify", "203.0.113.7", fail_closed=True)


def test_login_falls_back_to_local_limiter_when_redis_down(fake):
    fake.down = True
    for _ in range(3):
        th.check("login:id", "ops@example.test")
        th.record_failure("login:id", "ops@example.test")
    with pytest.raises(th.Throttled):
        th.check("login:id", "ops@example.test")
    th.reset("login:id", "ops@example.test")  # tolerates Redis being down
    th.check("login:id", "ops@example.test")
