from datetime import datetime, timezone

import pytest

NOON_EAT = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)  # 12:00 Africa/Dar_es_Salaam


@pytest.fixture(autouse=True)
def campaign_hours_open(request, monkeypatch):
    """Existing tests run inside the mandatory campaign hours; tests that
    exercise the hours themselves use the `real_campaign_hours` marker."""
    if request.node.get_closest_marker("real_campaign_hours"):
        yield
        return
    from app.services import campaign_hours

    monkeypatch.setattr(campaign_hours, "_now", lambda db=None: NOON_EAT)
    yield


def pytest_configure(config):
    config.addinivalue_line("markers", "real_campaign_hours: do not pin the campaign-hours clock")
