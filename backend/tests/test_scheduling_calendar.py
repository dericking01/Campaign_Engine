from datetime import date, datetime, time, timezone

from app.services import scheduling as cal

REC = {"schedule_type": "RECURRING", "weekdays": [1, 3, 5], "start_date": date(2027, 1, 1),
       "end_date": date(2027, 1, 31), "window_start": time(8, 0), "window_end": time(20, 0),
       "timezone": "Africa/Dar_es_Salaam"}
ONE = {"schedule_type": "ONE_TIME", "run_date": date(2027, 1, 6), "window_start": time(9, 0),
       "window_end": time(12, 0)}


def test_recurring_due_dates_respect_weekdays_and_range():
    assert cal.is_due(REC, date(2027, 1, 4))  # Monday
    assert not cal.is_due(REC, date(2027, 1, 5))  # Tuesday
    assert not cal.is_due(REC, date(2026, 12, 28))  # before start (Monday)
    assert not cal.is_due(REC, date(2027, 2, 1))  # after end (Monday)
    assert cal.next_planned_dates(REC, 3, date(2027, 1, 1)) == ["2027-01-01", "2027-01-04", "2027-01-06"]


def test_window_is_in_dar_es_salaam_time():
    ws, we = cal.window_bounds(REC, date(2027, 1, 4))
    assert ws.astimezone(timezone.utc).hour == 5 and we.astimezone(timezone.utc).hour == 17  # UTC+3
    assert cal.in_window(REC, datetime(2027, 1, 4, 5, 0, tzinfo=timezone.utc))
    assert not cal.in_window(REC, datetime(2027, 1, 4, 17, 0, tzinfo=timezone.utc))  # end is exclusive
    assert not cal.in_window(REC, datetime(2027, 1, 5, 9, 0, tzinfo=timezone.utc))  # not a due day


def test_one_time_and_finished():
    assert cal.is_due(ONE, date(2027, 1, 6)) and not cal.is_due(ONE, date(2027, 1, 7))
    assert not cal.is_finished(ONE, date(2027, 1, 6)) and cal.is_finished(ONE, date(2027, 1, 7))
    assert cal.is_finished(REC, date(2027, 2, 1)) and not cal.is_finished({**REC, "end_date": None}, date(2030, 1, 1))


def test_run_window_and_next_window_start():
    one = {**ONE, "continue_next_window": True, "timezone": "Africa/Dar_es_Salaam"}
    eat = cal.tz_of(one)
    # on its own day: before, inside, after its window
    assert cal.next_window_start(one, datetime(2027, 1, 6, 8, 0, tzinfo=eat)) == datetime(2027, 1, 6, 9, 0, tzinfo=eat)
    assert cal.run_window_open(one, datetime(2027, 1, 6, 10, 0, tzinfo=eat))
    # finished, carried over: the same window on the following days
    assert not cal.run_window_open(one, datetime(2027, 1, 7, 8, 30, tzinfo=eat))
    assert cal.next_window_start(one, datetime(2027, 1, 7, 8, 30, tzinfo=eat)) == datetime(2027, 1, 7, 9, 0, tzinfo=eat)
    assert cal.next_window_start(one, datetime(2027, 1, 7, 13, 0, tzinfo=eat)) == datetime(2027, 1, 8, 9, 0, tzinfo=eat)
    # finished without carry-over: never
    assert cal.next_window_start({**one, "continue_next_window": False}, datetime(2027, 1, 7, 8, 0, tzinfo=eat)) is None
    # recurring: next due day only
    assert cal.next_window_start(REC, datetime(2027, 1, 5, 9, 0, tzinfo=eat)) == datetime(2027, 1, 6, 8, 0, tzinfo=eat)
