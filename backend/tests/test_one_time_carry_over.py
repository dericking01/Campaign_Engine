"""A ONE_TIME schedule whose run was paused at window close: carried on the
next days when continue_next_window, otherwise stopped; the schedule only
completes once no such run remains, and never creates a new run."""

from datetime import date, datetime, time, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.services import automation_service as auto
from app.services import campaign_service as cs
from app.services import dispatch_service as ds
from app.services import scheduling as cal

EAT = ZoneInfo("Africa/Dar_es_Salaam")
RUN_DAY = date(2027, 1, 6)
SCHED = {"id": 7, "campaign_id": 3, "schedule_type": "ONE_TIME", "run_date": RUN_DAY, "window_start": time(8, 0),
         "window_end": time(18, 30), "timezone": "Africa/Dar_es_Salaam", "prepare_minutes_before": 30,
         "continue_next_window": True, "catch_up_missed": False, "plan_id": None}
CARRY = {"id": 11, "run_date": RUN_DAY, "status": "PAUSED", "status_reason": auto.WINDOW_CLOSED, "schedule_id": 7}


def at(hh, mm, day):
    return datetime.combine(day, time(hh, mm), EAT).astimezone(timezone.utc)


class _Res:
    def __init__(self, row=None):
        self.row, self.rowcount = row, 1

    def mappings(self):
        return self

    def first(self):
        return self.row


class FakeDB:
    def __init__(self, carry):
        self.carry, self.sql = carry, []

    def execute(self, stmt, params=None):
        s = str(stmt)
        self.sql.append(s)
        if "run_date < :d" in s or "ANY(:s)" in s:
            return _Res(self.carry)
        return _Res()

    def get(self, model, pk):
        return SimpleNamespace(id=pk, automation_enabled=True, campaign_type="STANDARD", product_exclusion_codes=[])

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def calls(monkeypatch):
    out = {"record": [], "resume": [], "stop": []}
    monkeypatch.setattr(auto, "record", lambda db, s, d, a, r=None, detail=None, **k: out["record"].append(a) or True)
    monkeypatch.setattr(cs, "assert_runnable", lambda db, c: None)
    monkeypatch.setattr(ds, "resume_run", lambda db, rid, actor: out["resume"].append(rid))
    monkeypatch.setattr(ds, "stop_run", lambda db, rid, actor: out["stop"].append(rid) or True)
    return out


def test_carry_over_window_open_only_after_a_finished_one_time_day():
    nxt = date(2027, 1, 7)
    assert cal.carry_over_window_open(SCHED, at(9, 0, nxt))
    assert not cal.carry_over_window_open(SCHED, at(18, 30, nxt))  # end exclusive
    assert not cal.carry_over_window_open(SCHED, at(7, 59, nxt))
    assert not cal.carry_over_window_open(SCHED, at(9, 0, RUN_DAY))  # its own day: in_window covers it
    assert not cal.carry_over_window_open({**SCHED, "continue_next_window": False}, at(9, 0, nxt))


def test_finished_one_time_resumes_carry_over_next_day(calls):
    db = FakeDB(CARRY)
    auto._handle_schedule(db, SCHED, at(8, 1, date(2027, 1, 7)))
    assert calls["resume"] == [11] and calls["stop"] == []
    assert "SCHEDULE_COMPLETED" not in calls["record"]
    assert not any("run_date = :d" in s and "SELECT id, status" in s for s in db.sql)  # never a new run


def test_finished_one_time_waits_outside_window(calls):
    db = FakeDB(CARRY)
    auto._handle_schedule(db, SCHED, at(19, 0, date(2027, 1, 7)))
    assert calls["resume"] == [] and calls["stop"] == []
    assert "SCHEDULE_COMPLETED" not in calls["record"]


def test_finished_one_time_without_continue_stops_and_completes(calls):
    db = FakeDB(CARRY)
    auto._handle_schedule(db, {**SCHED, "continue_next_window": False}, at(0, 0, date(2027, 1, 7)))
    assert calls["stop"] == [11] and calls["resume"] == []
    assert calls["record"] == ["CARRYOVER_STOPPED", "SCHEDULE_COMPLETED"]


def test_finished_one_time_without_carry_completes(calls):
    db = FakeDB(None)
    auto._handle_schedule(db, SCHED, at(0, 0, date(2027, 1, 7)))
    assert calls["record"] == ["SCHEDULE_COMPLETED"] and calls["resume"] == calls["stop"] == []


def test_running_carry_over_keeps_schedule_open(calls):
    db = FakeDB({**CARRY, "status": "RUNNING", "status_reason": None})
    auto._handle_schedule(db, SCHED, at(9, 0, date(2027, 1, 7)))
    assert "SCHEDULE_COMPLETED" not in calls["record"] and calls["stop"] == [] and calls["resume"] == []
    assert not any("SET status = 'COMPLETED'" in s for s in db.sql)
