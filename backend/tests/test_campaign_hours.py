from datetime import datetime, time, timezone

import pytest

from app.services import campaign_hours as ch


def eat(h, m, s=0):
    return datetime(2026, 12, 29, h - 3, m, s, tzinfo=timezone.utc) if h >= 3 else \
        datetime(2026, 12, 28, h + 21, m, s, tzinfo=timezone.utc)


@pytest.mark.parametrize(("h", "m", "s", "open_"), [
    (7, 59, 59, False), (8, 0, 0, True), (12, 0, 0, True), (18, 29, 59, True),
    (18, 30, 0, False), (23, 0, 0, False), (2, 0, 0, False),
])
def test_boundaries(h, m, s, open_):
    assert ch.is_open_at(eat(h, m, s)) is open_


def test_window_within_hours():
    assert ch.window_within_hours(time(8, 0), time(18, 30))
    assert ch.window_within_hours(time(9, 0), time(17, 0))
    assert not ch.window_within_hours(time(7, 59), time(12, 0))
    assert not ch.window_within_hours(time(8, 0), time(18, 31))
    assert not ch.window_within_hours(time(8, 0), time(20, 0))
    assert not ch.window_within_hours(None, time(12, 0))


@pytest.mark.real_campaign_hours
def test_fails_closed_when_time_unavailable(monkeypatch):
    def boom(db=None):
        raise RuntimeError("clock unavailable")
    monkeypatch.setattr(ch, "_now", boom)
    assert ch.is_open() is False
    with pytest.raises(ch.CampaignHoursClosed):
        ch.assert_open()
    assert ch.status()["open_now"] is False


@pytest.mark.real_campaign_hours
def test_status_reports_next_change(monkeypatch):
    monkeypatch.setattr(ch, "_now", lambda db=None: eat(19, 0))
    st = ch.status()
    assert st["open_now"] is False and st["opens"] == "08:00" and st["closes"] == "18:30"
    assert st["next_change"].startswith("2026-12-30T08:00")
