"""Mandatory campaign hours in the dispatcher: checked again after the
rate-limiter wait, immediately before the gateway request."""

import pytest

from tests.test_consumer_reliability import Msg


class _DB:
    def close(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def worker(monkeypatch):
    from app.workers import dispatch_worker as dw

    calls = {"sent": 0, "released": 0}
    monkeypatch.setattr(dw, "SessionLocal", lambda: _DB())
    monkeypatch.setattr(dw.ds, "claim_message", lambda db, **kw: object())
    monkeypatch.setattr(dw.ds, "verify_frequency", lambda db, claim: calls.setdefault("freq_ok", True))
    monkeypatch.setattr(dw, "_release", lambda claim: calls.__setitem__("released", calls["released"] + 1) or True)
    monkeypatch.setattr(dw.ds, "submit_claimed", lambda *a, **k: calls.__setitem__("sent", calls["sent"] + 1))
    monkeypatch.setattr(dw, "_record_outcome_with_retry", lambda *a: None)
    return dw, calls


def _cand():
    class C:
        message_id, campaign_run_id = 1, 1
    return C()


def test_window_closing_during_ratelimit_wait_holds_the_message(worker, monkeypatch):
    dw, calls = worker
    state = {"open": True}
    monkeypatch.setattr(dw.campaign_hours, "is_open", lambda db=None: state["open"])

    def slot(*a, **k):
        state["open"] = False  # 18:30 reached while waiting for a rate-limiter slot
        return True
    monkeypatch.setattr(dw, "acquire_blocking", slot)
    rec = dw.Record(Msg("t", 0, 1, {}), {"text": "x", "sender_id": "15723"})
    dw.submit_one(rec, _cand())
    assert calls["sent"] == 0 and calls["released"] == 1
    assert rec.resolved is False  # rewound: redelivered in the next permitted window, never skipped


def test_closed_before_claim_work_sends_nothing(worker, monkeypatch):
    dw, calls = worker
    monkeypatch.setattr(dw.campaign_hours, "is_open", lambda db=None: False)
    monkeypatch.setattr(dw, "acquire_blocking", lambda *a, **k: pytest.fail("no slot outside hours"))
    rec = dw.Record(Msg("t", 0, 1, {}), {"text": "x"})
    dw.submit_one(rec, _cand())
    assert calls["sent"] == 0 and rec.resolved is False


def test_open_window_sends(worker, monkeypatch):
    dw, calls = worker
    monkeypatch.setattr(dw.campaign_hours, "is_open", lambda db=None: True)
    monkeypatch.setattr(dw, "acquire_blocking", lambda *a, **k: True)
    rec = dw.Record(Msg("t", 0, 1, {}), {"text": "x"})
    dw.submit_one(rec, _cand())
    assert calls["sent"] == 1 and rec.resolved is True


def test_frequency_recheck_failure_holds_the_message(worker, monkeypatch):
    """Global frequency cap re-checked after the rate-limiter wait: if the
    reservation is no longer valid nothing is sent and the claim is released."""
    dw, calls = worker
    monkeypatch.setattr(dw.campaign_hours, "is_open", lambda db=None: True)
    monkeypatch.setattr(dw, "acquire_blocking", lambda *a, **k: True)
    monkeypatch.setattr(dw.ds, "verify_frequency", lambda db, claim: False)
    rec = dw.Record(Msg("t", 0, 1, {}), {"text": "x"})
    dw.submit_one(rec, _cand())
    assert calls["sent"] == 0 and calls["released"] == 1 and rec.resolved is False


def test_frequency_recheck_error_fails_closed(worker, monkeypatch):
    dw, calls = worker
    monkeypatch.setattr(dw.campaign_hours, "is_open", lambda db=None: True)
    monkeypatch.setattr(dw, "acquire_blocking", lambda *a, **k: True)

    class Claim:
        message_id = 1

    monkeypatch.setattr(dw.ds, "claim_message", lambda db, **kw: Claim())

    def boom(db, claim):
        raise ConnectionError("db down")
    monkeypatch.setattr(dw.ds, "verify_frequency", boom)
    rec = dw.Record(Msg("t", 0, 1, {}), {"text": "x"})
    dw.submit_one(rec, _cand())
    assert calls["sent"] == 0 and rec.resolved is False
