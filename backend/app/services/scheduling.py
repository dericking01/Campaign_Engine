"""Pure calendar logic for campaign schedules (no I/O - unit tested).

A schedule is ONE_TIME (run_date), RECURRING (ISO weekdays 1=Mon..7=Sun) or
MONTHLY (days of month; a day past the month's end falls on its last day),
the latter two with optional start_date/end_date. Each due date has one execution window
[window_start, window_end) in the schedule's timezone (default
Africa/Dar_es_Salaam, UTC+3, no DST)."""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Africa/Dar_es_Salaam"


def _g(s, k, default=None):
    return s.get(k, default) if isinstance(s, dict) else getattr(s, k, default)


def tz_of(s) -> ZoneInfo:
    return ZoneInfo(_g(s, "timezone") or DEFAULT_TZ)


def is_due(s, d: date) -> bool:
    if _g(s, "schedule_type") == "ONE_TIME":
        return _g(s, "run_date") == d
    start, end = _g(s, "start_date"), _g(s, "end_date")
    if start and d < start:
        return False
    if end and d > end:
        return False
    if _g(s, "schedule_type") == "MONTHLY":
        last = calendar.monthrange(d.year, d.month)[1]
        return d.day in {min(int(x), last) for x in (_g(s, "month_days") or [])}
    return d.isoweekday() in (_g(s, "weekdays") or [])


def window_bounds(s, d: date) -> tuple[datetime, datetime]:
    tz = tz_of(s)
    ws = _g(s, "window_start") or time(8, 0)
    we = _g(s, "window_end") or time(18, 30)
    return datetime.combine(d, ws, tz), datetime.combine(d, we, tz)


def in_window(s, now: datetime) -> bool:
    d = now.astimezone(tz_of(s)).date()
    if not is_due(s, d):
        return False
    ws, we = window_bounds(s, d)
    return ws <= now < we


def is_finished(s, today: date) -> bool:
    """No due date remains on or after today."""
    if _g(s, "schedule_type") == "ONE_TIME":
        return _g(s, "run_date") is None or _g(s, "run_date") < today
    end = _g(s, "end_date")
    return end is not None and end < today


def carry_over_window_open(s, now: datetime) -> bool:
    """A finished schedule (no due date left) with continue_next_window keeps
    its run paused at window close going: the run continues in the
    schedule's daily window on the following days until it completes."""
    d = now.astimezone(tz_of(s)).date()
    if not _g(s, "continue_next_window") or not is_finished(s, d):
        return False
    ws, we = window_bounds(s, d)
    return ws <= now < we


def run_window_open(s, now: datetime) -> bool:
    """May a run of this schedule send at ``now``? Its own window on a due
    date, or the daily carry-over window once the schedule has finished.
    The window-close pauser and the start/resume guard both use this, so a
    start or resume that is accepted is never paused again moments later."""
    return in_window(s, now) or carry_over_window_open(s, now)


def next_window_start(s, now: datetime) -> datetime | None:
    """When a run of this schedule may next send, if ever (None: finished
    and not carried over). Mirrors run_window_open."""
    d0 = now.astimezone(tz_of(s)).date()
    for i in range(400):
        d = d0 + timedelta(days=i)
        if is_finished(s, d):
            if not _g(s, "continue_next_window"):
                return None
        elif not is_due(s, d):
            continue
        ws = window_bounds(s, d)[0]
        if now < ws:
            return ws
    return None


def next_planned_dates(s, n: int = 5, from_date: date | None = None) -> list[str]:
    if s is None:
        return []
    d = from_date or datetime.now(tz_of(s)).date()
    out: list[str] = []
    for _ in range(400):
        if is_finished(s, d) or len(out) >= n:
            break
        if is_due(s, d):
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out
