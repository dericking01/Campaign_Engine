"""acquire_blocking discards a slot the caller woke too late for (no Redis needed)."""

from app.redis import ratelimit


class FakeClock:
    def __init__(self, oversleep):
        self.t = 0.0
        self.oversleep = list(oversleep)  # extra delay per sleep() call

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s + (self.oversleep.pop(0) if self.oversleep else 0.0)


def _patch(monkeypatch, clock, reservations):
    calls = []

    def reserve(channel):
        calls.append(clock.t)
        return reservations.pop(0)
    monkeypatch.setattr(ratelimit, "reserve", reserve)
    monkeypatch.setattr(ratelimit.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(ratelimit.time, "sleep", clock.sleep)
    ratelimit.stale_slots_taken()
    return calls


def test_on_time_slot_is_used(monkeypatch):
    clock = FakeClock([0.004])
    calls = _patch(monkeypatch, clock, [(True, 0.05)])
    assert ratelimit.acquire_blocking("SMS", 5.0, max_lateness_seconds=0.010) is True
    assert len(calls) == 1 and ratelimit.stale_slots_taken() == 0


def test_late_slot_is_discarded_and_a_new_one_reserved(monkeypatch):
    clock = FakeClock([0.030, 0.0])
    calls = _patch(monkeypatch, clock, [(True, 0.05), (True, 0.007)])
    assert ratelimit.acquire_blocking("SMS", 5.0, max_lateness_seconds=0.010) is True
    assert len(calls) == 2 and ratelimit.stale_slots_taken() == 1


def test_late_slot_kept_when_bound_disabled(monkeypatch):
    clock = FakeClock([0.030])
    calls = _patch(monkeypatch, clock, [(True, 0.05)])
    assert ratelimit.acquire_blocking("SMS", 5.0) is True
    assert len(calls) == 1


def test_gives_up_at_deadline_when_always_late(monkeypatch):
    clock = FakeClock([1.0] * 10)
    _patch(monkeypatch, clock, [(True, 0.5)] * 10)
    assert ratelimit.acquire_blocking("SMS", 2.0, max_lateness_seconds=0.010) is False
    assert ratelimit.stale_slots_taken() >= 1


def test_script_reloaded_after_redis_restart(monkeypatch):
    """A restarted Redis has no cached script: reserve() reloads it instead of
    failing closed forever (found by the staging redis_outage fault test)."""
    from redis.exceptions import NoScriptError

    class FakeRedis:
        def __init__(self):
            self.loaded = 0
            self.calls = 0

        def script_load(self, _):
            self.loaded += 1
            return f"sha{self.loaded}"

        def evalsha(self, sha, *a):
            self.calls += 1
            if sha == "sha1":
                raise NoScriptError("No matching script. Please use EVAL.")
            return [1, "0.0"]

    fake = FakeRedis()
    monkeypatch.setattr(ratelimit, "get_redis", lambda: fake)
    monkeypatch.setattr(ratelimit, "_script_sha", None)
    monkeypatch.setattr(ratelimit, "_limits", None)
    ratelimit.set_limits_for_tests({"SMS": 140.0}, 200.0)
    assert ratelimit.reserve("SMS") == (True, 0.0)
    assert fake.loaded == 2 and fake.calls == 2


def test_safety_margin_lowers_reserved_rates(monkeypatch):
    seen = {}

    class FakeRedis:
        def script_load(self, _):
            return "sha"

        def evalsha(self, sha, n, *a):
            seen["args"] = a[n:]
            return [1, "0.0"]

    monkeypatch.setattr(ratelimit, "get_redis", lambda: FakeRedis())
    monkeypatch.setattr(ratelimit, "_script_sha", None)
    monkeypatch.setattr(ratelimit, "_limits", None)
    monkeypatch.setattr(ratelimit.settings, "dispatch_tps_safety_margin_pct", 4.0)
    ratelimit.set_limits_for_tests({"SMS": 140.0}, 200.0)
    ratelimit.reserve("SMS")
    assert abs(seen["args"][0] - 134.4) < 1e-9 and abs(seen["args"][1] - 192.0) < 1e-9
    eff = ratelimit.effective_limits()
    assert eff["channels"]["SMS"] == {"configured": 140.0, "effective": 134.4}
