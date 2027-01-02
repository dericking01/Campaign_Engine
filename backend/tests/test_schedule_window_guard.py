from datetime import date, datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.services import dispatch_service as ds
from app.services import settings_service
from app.services.campaign_service import CampaignNotRunnable

EAT = ZoneInfo("Africa/Dar_es_Salaam")
SCHED = {"schedule_type": "ONE_TIME", "run_date": date(2027, 1, 1), "weekdays": None, "month_days": None,
         "start_date": None, "end_date": None, "window_start": time(14, 51), "window_end": time(18, 30),
         "timezone": "Africa/Dar_es_Salaam", "continue_next_window": True}


class _DB:
    def __init__(self, sched):
        self.sched = sched

    def execute(self, *a, **k):
        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: self.sched))


def _check(monkeypatch, now, run=None, sched=SCHED):
    monkeypatch.setattr(settings_service, "automation_now", lambda db: now)
    ds._assert_schedule_window(_DB(sched), run or SimpleNamespace(trigger="SCHEDULE", schedule_id=9), "resume")


def test_resume_outside_window_is_refused_with_when(monkeypatch):
    with pytest.raises(CampaignNotRunnable) as e:
        _check(monkeypatch, datetime(2027, 1, 2, 12, 30, tzinfo=EAT))
    assert "sends only 14:51-18:30" in str(e.value) and "resume automatically at 14:51 today" in str(e.value)


def test_resume_inside_carry_over_window_is_allowed(monkeypatch):
    _check(monkeypatch, datetime(2027, 1, 2, 15, 0, tzinfo=EAT))


def test_manual_runs_are_not_window_bound(monkeypatch):
    _check(monkeypatch, datetime(2027, 1, 2, 12, 30, tzinfo=EAT), run=SimpleNamespace(trigger="MANUAL", schedule_id=None))


def test_ended_schedule_without_carry_over_says_so(monkeypatch):
    with pytest.raises(CampaignNotRunnable) as e:
        _check(monkeypatch, datetime(2027, 1, 2, 15, 0, tzinfo=EAT), sched={**SCHED, "continue_next_window": False})
    assert "will not resume by itself" in str(e.value)
