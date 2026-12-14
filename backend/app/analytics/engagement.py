"""Reusable engagement primitives - requirements doc §32's "existing promo
analytics" definitions, generalized to take an arbitrary MSISDN set + time
window rather than being hardcoded to one campaign or one promotion. Any
caller (a campaign rollup, an ad-hoc date-range report, a future
promotion-specific screen) can reuse the same functions.

Exact definitions from the requirements doc:
    APU (Active Promo Users): users who interacted at least once
    HGU (Highly Engaged Users): users with >5 SMS in chat_history during
                                 the window
    Engagement Rate: HGU / APU
    Average chatbot messages: total interactions / unique interacting users

Data source: chat.chat_history (owned by the existing AfyaCall chatbot
service, not this schema - campaign_app has read-only SELECT, see
deploy/scripts/bootstrap_db.sh). session_id encodes "{msisdn}-{dd-mm-yyyy}"
- verified live against 2.08M real rows: 99.99% match this format, and
100% of those have a canonical 255XXXXXXXXX MSISDN (see docs/decisions.md).
The ~0.01% that don't (test/synthetic session ids like "conv_<ts>_<rand>")
are excluded by the format regex itself - tolerated, not hard-failed on,
same principle as the Phase 2 import parser. Only message->>'type'='human'
rows count as "SMS" (customer-sent), never the bot's own replies.

No literal per-message timestamp exists on chat_history - only the date
embedded in session_id, which is exactly the granularity the doc's "grouped
by day" / "average active days" metrics need.
"""

from datetime import date, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

_SESSION_ID_FORMAT = r"^[0-9]{9,15}-[0-9]{2}-[0-9]{2}-[0-9]{4}$"


def _window_days(window_start: datetime | date, window_end: datetime | date) -> list[str]:
    """session_id date suffixes ("dd-mm-yyyy") for every day in the window."""
    d0 = window_start.date() if isinstance(window_start, datetime) else window_start
    d1 = window_end.date() if isinstance(window_end, datetime) else window_end
    days = []
    while d0 <= d1:
        days.append(d0.strftime("%d-%m-%Y"))
        d0 += timedelta(days=1)
    return days


def _audience_source(msisdns: list[str] | None, audience_run_id: int | None) -> tuple[str, dict]:
    """The audience as SQL: a sub-select on campaign.audience_members (no
    multi-million-element array shipped from Python) or, for ad-hoc
    callers, an explicit array."""
    if audience_run_id is not None:
        return (
            "SELECT customer_msisdn FROM campaign.audience_members WHERE campaign_run_id = :run_id AND eligible",
            {"run_id": audience_run_id},
        )
    return "SELECT unnest(CAST(:msisdns AS text[])) AS customer_msisdn", {"msisdns": list(msisdns or [])}


_EMPTY_CHAT = {
    "apu": 0, "hgu": 0, "engagement_rate": None, "avg_messages_per_user": None,
    "avg_active_days_per_user": None, "days_active_distribution": {},
}


def compute_chat_engagement(
    db: Session,
    msisdns: list[str] | None,
    window_start: datetime | date,
    window_end: datetime | date,
    *,
    audience_run_id: int | None = None,
) -> dict:
    """Phase 2 §12, application-level only (chat.chat_history is an external
    table with only a primary key; no index may be added to it). The single
    unavoidable sequential scan is made cheap per row:
    1. the window's dates are matched as session_id suffixes first - a plain
       string comparison that discards almost every row before any regex,
       split or JSON parse;
    2. the audience is a hashed semi-join on a sub-select instead of
       ``= ANY(<array of up to millions of MSISDNs>)`` bound from Python;
    3. aggregation happens in SQL; only per-day-count buckets come back.
    """
    if audience_run_id is None and not msisdns:
        return dict(_EMPTY_CHAT)
    days = _window_days(window_start, window_end)
    if not days:
        return dict(_EMPTY_CHAT)
    audience_sql, params = _audience_source(msisdns, audience_run_id)

    rows = db.execute(
        text(f"""
            WITH audience AS MATERIALIZED ({audience_sql}),
            windowed AS (
                SELECT split_part(session_id, '-', 1) AS msisdn, right(session_id, 10) AS day
                FROM chat.chat_history
                WHERE right(session_id, 10) = ANY(CAST(:days AS text[]))
                  AND session_id ~ '{_SESSION_ID_FORMAT}'
                  AND message->>'type' = 'human'
            ),
            per_user AS (
                SELECT w.msisdn, count(*) AS message_count, count(DISTINCT w.day) AS active_days
                FROM windowed w
                WHERE w.msisdn IN (SELECT customer_msisdn FROM audience)
                GROUP BY w.msisdn
            )
            SELECT active_days, count(*) AS users, sum(message_count)::bigint AS messages,
                   count(*) FILTER (WHERE message_count > 5) AS hgu
            FROM per_user GROUP BY active_days
        """),
        {**params, "days": days},
    ).all()

    apu = sum(r.users for r in rows)
    hgu = sum(r.hgu for r in rows)
    total_messages = sum(r.messages for r in rows)
    total_active_days = sum(r.active_days * r.users for r in rows)
    return {
        "apu": apu,
        "hgu": hgu,
        "engagement_rate": (hgu / apu) if apu else None,
        "avg_messages_per_user": (total_messages / apu) if apu else None,
        "avg_active_days_per_user": (total_active_days / apu) if apu else None,
        "days_active_distribution": {str(r.active_days): r.users for r in sorted(rows, key=lambda r: r.active_days)},
    }


def compute_provider_engagement(
    db: Session,
    msisdns: list[str] | None,
    window_start: datetime,
    window_end: datetime,
    *,
    audience_run_id: int | None = None,
    audience_size: int | None = None,
) -> dict:
    """Doctor/provider-discovery engagement - the closest real proxy for
    "doctor calls" available in the source database (provider_appearances
    = a provider surfaced in a search result; provider_impressions = the
    customer actually viewed one). There is no telephony call log to
    attribute to - see docs/decisions.md for why this is honestly labeled
    "provider engagement" rather than "doctor calls". Uses the existing
    appeared_at/viewed_at indexes for the window and a semi-join for the
    audience."""
    if audience_run_id is None and not msisdns:
        return {"audience_size": 0, "engaged_count": 0, "engagement_rate": None, "total_events": 0}
    audience_sql, params = _audience_source(msisdns, audience_run_id)

    row = db.execute(
        text(f"""
            WITH audience AS MATERIALIZED ({audience_sql}),
            events AS (
                SELECT customer_msisdn FROM provider.provider_appearances
                WHERE appeared_at BETWEEN :start AND :end
                UNION ALL
                SELECT customer_msisdn FROM provider.provider_impressions
                WHERE viewed_at BETWEEN :start AND :end
            )
            SELECT count(DISTINCT customer_msisdn) AS engaged, count(*) AS total FROM events
            WHERE customer_msisdn IN (SELECT customer_msisdn FROM audience)
        """),
        {**params, "start": window_start, "end": window_end},
    ).one()

    size = audience_size if audience_size is not None else len(msisdns or [])
    return {
        "audience_size": size,
        "engaged_count": row.engaged,
        "engagement_rate": (row.engaged / size) if size else None,
        "total_events": row.total,
    }
