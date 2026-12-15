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
