

def test_monthly_days_clamp_to_month_end():
    from datetime import date

    from app.services.scheduling import is_due, next_planned_dates

    s = {"schedule_type": "MONTHLY", "month_days": [31], "start_date": date(2027, 1, 1), "end_date": None,
         "timezone": None}
    assert is_due(s, date(2027, 2, 28)) and not is_due(s, date(2027, 2, 27)) and is_due(s, date(2027, 4, 30))
    assert next_planned_dates(s, 3, date(2027, 1, 1)) == ["2027-01-31", "2027-02-28", "2027-03-31"]
