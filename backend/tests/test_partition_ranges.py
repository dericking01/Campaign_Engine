from datetime import date

from app.maintenance.partitions import TABLES, expected_ranges

EVENTS = next(t for t in TABLES if t.name == "events")
ATTEMPTS = next(t for t in TABLES if t.name == "message_attempts")


def test_weekly_ranges_match_migration_window():
    r = expected_ranges(EVENTS, date(2026, 7, 7))
    assert r[0] == ("events_20260105", date(2026, 1, 5), date(2026, 1, 12))
    # 26 migration weeks end at 2026-07-06; the next one continues the cadence
    assert r[25] == ("events_20260629", date(2026, 6, 29), date(2026, 7, 6))
    assert r[26] == ("events_20260706", date(2026, 7, 6), date(2026, 7, 13))
    assert all(s.weekday() == 0 for _, s, _ in r)
    assert all(r[i][2] == r[i + 1][1] for i in range(len(r) - 1))


def test_monthly_ranges_cross_year():
    r = expected_ranges(ATTEMPTS, date(2028, 2, 1))
    names = [n for n, _, _ in r]
    assert names[0] == "message_attempts_202601"
    assert "message_attempts_202712" in names and "message_attempts_202801" in names
    assert ("message_attempts_202712", date(2027, 12, 1), date(2028, 1, 1)) in r
