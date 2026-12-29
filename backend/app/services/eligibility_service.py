"""Eligibility rules shared by audience generation, run start (queueing)
and pre-submission dispatch checks (Phase 2 §8/§9, E-1..E-5).

A customer is ineligible for a campaign if any of these hold, checked in
this precedence order (the first match is the recorded reason):

1. DND            - any active campaign.dnd_records row for the MSISDN
                    (all active DND lists apply, as before).
2. ALREADY_SUBSCRIBED - campaign.customer_subscription_state.is_subscribed
                    for any product in campaigns.product_exclusion_codes
                    (default campaigns use the generic AFYACALL_SUBSCRIBER
                    product; per-product codes are available but never
                    switched on silently - see docs/decisions.md).
3. COOLDOWN       - campaign.cooldown_state for the campaign's cooldown
                    category (NULL category -> 'GENERAL') with
                    cooldown_until > now(), excluding cooldown written by
                    the same run (a run's own SMS acceptance must not
                    suppress its IVR/Doctor messages to the same customer).

Active staff contacts (compliance copies) bypass eligibility and never
receive cooldown.

Fail closed: if a campaign excludes subscribers and the subscriber
projection for any excluded product is stale (older than
settings.subscription_projection_max_age_hours, or never synced), the
caller must not generate/queue/submit - see projection_freshness().
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services import frequency_service as freq

from app.core.config import get_settings

settings = get_settings()

DEFAULT_COOLDOWN_CATEGORY = "GENERAL"
REASON_DND = "DND"
REASON_SUBSCRIBED = "ALREADY_SUBSCRIBED"
REASON_NOT_SUBSCRIBED = "NOT_SUBSCRIBED"  # TARGET_ACTIVE_SUBSCRIBERS: subscription ended
REASON_COOLDOWN = "COOLDOWN"
REASON_FREQUENCY = freq.REASON_FREQUENCY


class ProjectionStale(RuntimeError):
    def __init__(self, stale: dict[str, str]):
        self.stale = stale
        super().__init__("subscriber projection stale: " + ", ".join(f"{k} ({v})" for k, v in stale.items()))


def cooldown_category(raw: str | None) -> str:
    return raw or DEFAULT_COOLDOWN_CATEGORY


# --- projection freshness ------------------------------------------------

_fresh_cache: dict[tuple, tuple[float, dict]] = {}
_fresh_lock = threading.Lock()


def projection_freshness(db: Session, product_codes: list[str], *, cache_seconds: float = 0) -> dict[str, str]:
    """Returns {product_code: reason} for every excluded product whose
    projection is stale or has never synced successfully; {} = fresh.

    cache_seconds caches the sync *timestamps*, never the verdict: the age
    is recomputed against the current time on every call, so a cached
    "fresh" can never outlive the configured maximum age; and a cached
    timestamp that reads stale is re-read from the database before the
    verdict, so a healed projection is seen immediately."""
    codes = tuple(sorted(set(product_codes or [])))
    if not codes or not settings.eligibility_fail_closed_when_stale:
        return {}
    if cache_seconds:
        with _fresh_lock:
            hit = _fresh_cache.get(codes)
        if hit and time.time() - hit[0] < cache_seconds:
            stale = _stale_from(hit[1])
            if not stale:
                return stale
            # A cached timestamp that now reads stale is always re-read: a
            # sync that healed the projection must be seen at once (an
            # outdated cached timestamp would otherwise re-pause a run that
            # was just resumed).
    last = _read_last_success(db, codes)
    if cache_seconds:
        with _fresh_lock:
            _fresh_cache[codes] = (time.time(), last)
    return _stale_from(last)


def _read_last_success(db: Session, codes: tuple) -> dict[str, datetime | None]:
    rows = db.execute(
        text("""
            SELECT p.code, s.last_success_at
            FROM unnest(CAST(:codes AS text[])) AS p(code)
            LEFT JOIN campaign.subscription_sync_status s ON s.product_code = p.code
        """),
        {"codes": list(codes)},
    ).all()
    return {r.code: r.last_success_at for r in rows}


def _stale_from(last: dict[str, datetime | None]) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    stale: dict[str, str] = {}
    for code, ts in last.items():
        if ts is None:
            stale[code] = "never synced"
        else:
            age_h = (now - ts).total_seconds() / 3600
            if age_h > settings.subscription_projection_max_age_hours:
                stale[code] = f"last success {age_h:.1f}h ago"
    return stale


def assert_projection_fresh(db: Session, product_codes: list[str]) -> None:
    stale = projection_freshness(db, product_codes)
    if stale:
        raise ProjectionStale(stale)


# --- pre-submission check (dispatch hot path, batched) --------------------


@dataclass(frozen=True, slots=True)
class DispatchCandidate:
    message_id: int
    campaign_run_id: int
    status: str
    run_status: str
    customer_msisdn: str
    channel: str
    campaign_id: int
    cooldown_category: str
    cooldown_days: int
    product_exclusion_codes: tuple[str, ...]
    is_staff: bool
    reason: str | None  # first failing eligibility rule, None = eligible


_AT_CAP_M = freq.at_cap_exists("m.customer_msisdn", exclude_message="(m.campaign_run_id, m.id)")


def load_dispatch_candidates(db: Session, campaign_run_id: int, message_ids: list[int]) -> list[DispatchCandidate]:
    """One round trip for a batch of one run's messages: current message +
    run status and every eligibility rule. Scoped to a single run so the
    messages HASH partition is pruned to one partition."""
    rows = db.execute(
        text("""
            SELECT m.id, m.campaign_run_id, m.status, r.status AS run_status, m.customer_msisdn, m.channel,
                   c.id AS campaign_id, COALESCE(c.cooldown_category, :default_cat) AS cat,
                   c.cooldown_days, c.product_exclusion_codes,
                   EXISTS (SELECT 1 FROM campaign.staff_contacts sc
                           WHERE sc.msisdn = m.customer_msisdn AND sc.is_active) AS is_staff,
                   EXISTS (SELECT 1 FROM campaign.dnd_records d
                           WHERE d.customer_msisdn = m.customer_msisdn AND d.is_active) AS is_dnd,
                   c.subscriber_policy = 'TARGET_ACTIVE_SUBSCRIBERS' AS target,
                   EXISTS (SELECT 1 FROM campaign.customer_subscription_state s
                           WHERE s.customer_msisdn = m.customer_msisdn AND s.is_subscribed
                             AND s.product_code = ANY(c.product_exclusion_codes)) AS proj_subscribed,
                   EXISTS (SELECT 1 FROM campaign.customer_subscription_state s
                           WHERE s.customer_msisdn = m.customer_msisdn AND s.is_subscribed
                             AND s.product_code = ANY(c.product_exclusion_codes))
                   -- Final source check (DISPATCH_FINAL_SUBSCRIBER_CHECK): the live
                   -- subscriber table, for customers who subscribed since the last
                   -- projection refresh. Uses uk_subscribers_msisdn_plan.
                   OR (:final_check AND EXISTS (
                           SELECT 1 FROM campaign.customer_products p
                           JOIN subscription.subscribers b
                             ON b.customer_msisdn = m.customer_msisdn AND b.plan_code LIKE p.plan_code_pattern
                           WHERE p.code = ANY(c.product_exclusion_codes) AND p.is_active)) AS is_subscribed,
                   (:final_check AND NOT EXISTS (
                           SELECT 1 FROM campaign.customer_products p
                           JOIN subscription.subscribers b
                             ON b.customer_msisdn = m.customer_msisdn AND b.plan_code LIKE p.plan_code_pattern
                           WHERE p.code = ANY(c.product_exclusion_codes) AND p.is_active)) AS live_unsubscribed,
                   EXISTS (SELECT 1 FROM campaign.cooldown_state cd
                           WHERE cd.customer_msisdn = m.customer_msisdn
                             AND cd.campaign_category = COALESCE(c.cooldown_category, :default_cat)
                             AND cd.cooldown_until > now()
                             AND cd.last_campaign_run_id IS DISTINCT FROM m.campaign_run_id) AS in_cooldown,
                   {at_cap} AS at_cap
            FROM campaign.messages m
            JOIN campaign.campaign_runs r ON r.id = m.campaign_run_id
            JOIN campaign.campaigns c ON c.id = r.campaign_id
            WHERE m.campaign_run_id = :rid AND m.id = ANY(CAST(:ids AS bigint[]))
        """.replace("{at_cap}", _AT_CAP_M)),
        {"rid": campaign_run_id, "ids": message_ids, "default_cat": DEFAULT_COOLDOWN_CATEGORY,
         "final_check": settings.dispatch_final_subscriber_check},
    ).all()
    out = []
    for r in rows:
        reason = None
        if not r.is_staff:
            if r.is_dnd:
                reason = REASON_DND
            elif r.target and (not r.proj_subscribed or r.live_unsubscribed):
                # Ending a subscription is never permission for marketing.
                reason = REASON_NOT_SUBSCRIBED
            elif not r.target and r.is_subscribed:
                reason = REASON_SUBSCRIBED
            elif r.in_cooldown:
                reason = REASON_COOLDOWN
            elif r.at_cap:
                reason = REASON_FREQUENCY
        out.append(
            DispatchCandidate(
                message_id=r.id,
                campaign_run_id=r.campaign_run_id,
                status=r.status,
                run_status=r.run_status,
                customer_msisdn=r.customer_msisdn,
                channel=r.channel,
                campaign_id=r.campaign_id,
                cooldown_category=r.cat,
                cooldown_days=r.cooldown_days,
                product_exclusion_codes=tuple(r.product_exclusion_codes or ()),
                is_staff=r.is_staff,
                reason=reason,
            )
        )
    return out


# --- set-based checks (run start / queueing) ------------------------------


def suppress_ineligible_created_messages(db: Session, campaign_run_id: int) -> dict[str, int]:
    """At run start: CREATED messages whose customer became ineligible
    since audience generation are marked SUPPRESSED with the reason
    (precedence DND > ALREADY_SUBSCRIBED > COOLDOWN > FREQUENCY_CAP). Staff copies are
    exempt. Returns counts per reason. Caller commits."""
    counts: dict[str, int] = {}
    common = """
        UPDATE campaign.messages m
        SET status = 'SUPPRESSED', suppression_reason = :reason, updated_at = now()
        FROM campaign.campaign_runs r JOIN campaign.campaigns c ON c.id = r.campaign_id
        WHERE m.campaign_run_id = :rid AND r.id = :rid AND m.status = 'CREATED'
          AND NOT EXISTS (SELECT 1 FROM campaign.staff_contacts sc
                          WHERE sc.msisdn = m.customer_msisdn AND sc.is_active)
          AND {predicate}
    """
    predicates = {
        REASON_DND: """EXISTS (SELECT 1 FROM campaign.dnd_records d
                               WHERE d.customer_msisdn = m.customer_msisdn AND d.is_active)""",
        REASON_SUBSCRIBED: """c.subscriber_policy <> 'TARGET_ACTIVE_SUBSCRIBERS'
                              AND EXISTS (SELECT 1 FROM campaign.customer_subscription_state s
                                      WHERE s.customer_msisdn = m.customer_msisdn AND s.is_subscribed
                                        AND s.product_code = ANY(c.product_exclusion_codes))""",
        REASON_NOT_SUBSCRIBED: """c.subscriber_policy = 'TARGET_ACTIVE_SUBSCRIBERS'
                              AND NOT EXISTS (SELECT 1 FROM campaign.customer_subscription_state s
                                      WHERE s.customer_msisdn = m.customer_msisdn AND s.is_subscribed
                                        AND s.product_code = ANY(c.product_exclusion_codes))""",
        REASON_COOLDOWN: """EXISTS (SELECT 1 FROM campaign.cooldown_state cd
                                    WHERE cd.customer_msisdn = m.customer_msisdn
                                      AND cd.campaign_category = COALESCE(c.cooldown_category, :default_cat)
                                      AND cd.cooldown_until > now()
                                      AND cd.last_campaign_run_id IS DISTINCT FROM m.campaign_run_id)""",
        # Set-based: one pass over the ledger instead of a correlated sum per
        # message. At run start none of this run's messages is claimed yet, so
        # ignoring the run's own ledger rows matches _AT_CAP_M; the cap is
        # enforced atomically again when each message is claimed.
        REASON_FREQUENCY: f"""m.customer_msisdn IN (
                SELECT cf.customer_msisdn FROM campaign.contact_frequency cf
                WHERE {freq.active('cf')} AND cf.campaign_run_id IS DISTINCT FROM :rid
                GROUP BY cf.customer_msisdn HAVING sum(cf.weight) >= {freq.FREQUENCY_CAP})""",
    }
    for reason, pred in predicates.items():
        n = db.execute(
            text(common.format(predicate=pred)),
            {"rid": campaign_run_id, "reason": reason, "default_cat": DEFAULT_COOLDOWN_CATEGORY},
        ).rowcount
        counts[reason] = n
    return counts
