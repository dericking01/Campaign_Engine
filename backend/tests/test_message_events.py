"""Throttled completion checks (D-7)."""


def test_completion_check_throttle(monkeypatch):
    from app.workers import message_events_worker as mew

    mew._last_check.clear()
    assert mew.should_check(1, now=100.0) is True
    assert mew.should_check(1, now=101.0) is False  # within the throttle window
    assert mew.should_check(2, now=101.0) is True  # other runs unaffected
    assert mew.should_check(1, now=100.0 + mew.settings.completion_check_min_interval_seconds + 0.1) is True
