"""Rotation engine v2 - persistent cycle membership (Phase 2 §7, D-2).

For each (base, zone) there is a current cycle number (rotation_state).
A customer is *available* in the current cycle unless their
rotation_members row says they were consumed in this zone's current cycle
(RESERVED/CONTACTED/AMBIGUOUS/FAILED) or they are RESERVED by any
unfinished run. Selection takes the first ``quota`` available, eligible
customers of the zone in MSISDN order (deterministic, resumable: the same
inputs always give the same selection, and progress lives in the database,
not in an offset into a list that shifts when the base changes).

* Added customers (new base version) are simply available in the current
  cycle; removed customers are never selected again; zone moves are
  handled because the consumed check matches the zone.
* Temporarily ineligible customers (DND, subscribed, cooldown) are skipped
  for now but stay available - they are selected later in the same cycle
  once eligible again, so temporary ineligibility never becomes a
  permanent skip.
* Rollover: when the current cycle has no available eligible customer left
  (and actually consumed someone), the cycle number advances and the rest
  of the quota is filled from the new cycle (never re-picking anyone this
  run already holds).
* Partial/exhausted zones: the run gets what is available; the shortfall
  is recorded in the audience snapshot's exclusion_breakdown.

Concurrency/correctness: each zone is one transaction holding a Postgres
transaction-scoped advisory lock per base (released automatically on
commit, rollback or connection loss - there is no lock that can expire
mid-generation the way the old Redis lock could). The primary key
(base_id, customer_msisdn) plus the guarded upsert (never steals a
RESERVED row) is the final guard even without the lock.

finalize_run() resolves a finished run's reservations from its messages.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.services.eligibility_service import DEFAULT_COOLDOWN_CATEGORY
from app.services import frequency_service as freq

logger = get_logger(component="rotation_engine")

CONSUMING_STATES = ("RESERVED", "CONTACTED", "AMBIGUOUS", "FAILED")
# Per statement of a zone's selection. The largest zone so far (1.5M of
# 3.6M) took under 3 minutes in total; a statement past this is on a bad
# plan, and failing lets the audience worker retry it with a fresh one.
STATEMENT_TIMEOUT = "10min"


@dataclass
class ZoneRotationResult:
    zone: str
    quota: int
    selected: int
    cycle_number: int
    rolled_over: bool
    breakdown: dict = field(default_factory=dict)

    @property
    def shortfall(self) -> int:
        return max(0, self.quota - self.selected)


def zone_already_processed(db: Session, campaign_run_id: int, zone: str, base_id: int | None = None) -> bool:
    """With base_id, only members selected from that base count (a campaign
    may draw the same zone from several bases)."""
    return bool(
        db.execute(
            text("""
                SELECT EXISTS (SELECT 1 FROM campaign.audience_members
                               WHERE campaign_run_id = :run_id AND zone = :zone
                                 AND (CAST(:base_id AS bigint) IS NULL OR base_id = :base_id))
            """),
            {"run_id": campaign_run_id, "zone": zone, "base_id": base_id},
        ).scalar()
    )


def _lock_base(db: Session, base_id: int) -> None:
    db.execute(text("SET LOCAL lock_timeout = '15min'"))
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('campaign.rotation:' || :b, 0))"),
               {"b": str(base_id)})


def _current_cycle(db: Session, base_id: int, zone: str) -> int:
    db.execute(
        text("""
            INSERT INTO campaign.rotation_state (base_id, zone, last_offset, cycle_number, cycle_started_at, algorithm)
            VALUES (:base_id, :zone, 0, 1, now(), 'membership_v2')
            ON CONFLICT (base_id, zone) DO NOTHING
        """),
        {"base_id": base_id, "zone": zone},
    )
    return db.execute(
        text("SELECT cycle_number FROM campaign.rotation_state WHERE base_id = :b AND zone = :z FOR UPDATE"),
        {"b": base_id, "z": zone},
    ).scalar_one()


# Eligibility + availability predicate over base_members bm (shared by the
# breakdown and the selection so they can never disagree).
_DND = "EXISTS (SELECT 1 FROM campaign.dnd_records d WHERE d.customer_msisdn = bm.customer_msisdn AND d.is_active)"
_SUB = """EXISTS (SELECT 1 FROM campaign.customer_subscription_state s
                  WHERE s.customer_msisdn = bm.customer_msisdn AND s.is_subscribed
                    AND s.product_code = ANY(CAST(:excluded AS text[])))"""
_COOL = """EXISTS (SELECT 1 FROM campaign.cooldown_state cd
                   WHERE cd.customer_msisdn = bm.customer_msisdn AND cd.campaign_category = :category
                     AND cd.cooldown_until > now())"""
_FREQ = freq.at_cap_exists("bm.customer_msisdn")
# TARGET_ACTIVE_SUBSCRIBERS inverts the subscriber rule: only active
# subscribers of the targeted products qualify (never the default).
_LIFECYCLE = """EXISTS (SELECT 1 FROM campaign.customer_lifecycle_stage ls
                        JOIN campaign.customer_products p ON p.code = ANY(CAST(:excluded AS text[]))
                                                         AND ls.plan_code LIKE p.plan_code_pattern
                        WHERE ls.customer_msisdn = bm.customer_msisdn AND ls.stage = :segment)"""


def _sub_rule(policy: str) -> str:
    return f"NOT {_SUB}" if policy == "TARGET_ACTIVE_SUBSCRIBERS" else _SUB


def _lifecycle_rule(segment: str | None) -> str:
    return f"NOT {_LIFECYCLE}" if segment else "false"
_CONSUMED = """EXISTS (SELECT 1 FROM campaign.rotation_members rm
                       WHERE rm.base_id = :base_id AND rm.customer_msisdn = bm.customer_msisdn
                         AND (rm.state = 'RESERVED'
                              OR (rm.zone = :zone AND rm.cycle_number = :cycle AND rm.state <> 'RELEASED')))"""



def _classified_sql(policy: str, segment: str | None) -> str:
    """One row per zone member of the base version with ``c``, the first
    matching exclusion rule (0 = available). Shared by the breakdown and the
    selection so they can never disagree. Every rule is a hash anti-join
    against a pre-filtered set: one pass over the zone instead of a
    correlated index probe per member, which made selecting 1M of a
    3.6M-member zone take over 40 minutes (production, 2026-12-29)."""
    sub_case = "sub.m IS NULL" if policy == "TARGET_ACTIVE_SUBSCRIBERS" else "sub.m IS NOT NULL"
    life_case = _lifecycle_rule(segment)
    return ("""                SELECT bm.customer_msisdn, CASE WHEN dnd.m IS NOT NULL THEN 1 WHEN {sub_case} THEN 2
                            WHEN {life_case} THEN 6 WHEN cd.m IS NOT NULL THEN 3 WHEN fq.m IS NOT NULL THEN 5
                            WHEN rm.m IS NOT NULL THEN 4 ELSE 0 END AS c
                FROM campaign.base_members bm
                LEFT JOIN (SELECT DISTINCT customer_msisdn AS m FROM campaign.dnd_records
                           WHERE is_active) dnd ON dnd.m = bm.customer_msisdn
                LEFT JOIN (SELECT DISTINCT customer_msisdn AS m FROM campaign.customer_subscription_state
                           WHERE is_subscribed AND product_code = ANY(CAST(:excluded AS text[]))) sub
                       ON sub.m = bm.customer_msisdn
                LEFT JOIN (SELECT customer_msisdn AS m FROM campaign.cooldown_state
                           WHERE campaign_category = :category AND cooldown_until > now()) cd
                       ON cd.m = bm.customer_msisdn
                LEFT JOIN ({at_cap_set}) fq ON fq.m = bm.customer_msisdn
                LEFT JOIN (SELECT customer_msisdn AS m FROM campaign.rotation_members
                           WHERE base_id = :base_id
                             AND (state = 'RESERVED'
                                  OR (zone = :zone AND cycle_number = :cycle AND state <> 'RELEASED'))) rm
                       ON rm.m = bm.customer_msisdn
                WHERE bm.base_version_id = :bv AND bm.territory = :zone"""
            .replace("{at_cap_set}", freq.AT_CAP_SET).replace("{sub_case}", sub_case)
            .replace("{life_case}", life_case))


def zone_breakdown(db: Session, *, base_id: int, base_version_id: int, zone: str, cycle: int,
                   excluded: list[str], category: str, policy: str = "EXCLUDE_SUBSCRIBED",
                   segment: str | None = None) -> dict:
    """Non-overlapping counts for the zone's base members: each member is
    counted once, under the first matching rule in the precedence
    DND > ALREADY_SUBSCRIBED > COOLDOWN > FREQUENCY_CAP > ROTATION_CONSUMED; 'available' =
    none matched. Sums to base_members. Under TARGET_ACTIVE_SUBSCRIBERS the
    subscriber rule is inverted and counted as not_subscribed; a lifecycle
    segment adds lifecycle_not_matched after it."""
    target = policy == "TARGET_ACTIVE_SUBSCRIBERS"
    row = db.execute(
        text("""
            SELECT count(*) AS base_members,
                   count(*) FILTER (WHERE c = 1) AS dnd,
                   count(*) FILTER (WHERE c = 2 AND NOT :target) AS already_subscribed,
                   count(*) FILTER (WHERE c = 2 AND :target) AS not_subscribed,
                   count(*) FILTER (WHERE c = 6) AS lifecycle_not_matched,
                   count(*) FILTER (WHERE c = 3) AS cooldown,
                   count(*) FILTER (WHERE c = 5) AS frequency_cap,
                   count(*) FILTER (WHERE c = 4) AS rotation_consumed,
                   count(*) FILTER (WHERE c = 0) AS available
            FROM (
                {classified}
            ) x
        """.replace("{classified}", _classified_sql(policy, segment))),
        {"base_id": base_id, "bv": base_version_id, "zone": zone, "cycle": cycle, "excluded": excluded,
         "category": category, "target": target, **({"segment": segment} if segment else {})},
    ).one()
    return dict(row._mapping)


def _select_into(db: Session, *, campaign_run_id: int, base_id: int, base_version_id: int, zone: str, cycle: int,
                 quota: int, excluded: list[str], category: str, policy: str = "EXCLUDE_SUBSCRIBED",
                 segment: str | None = None) -> int:
    if quota <= 0:
        return 0
    # Two steps, not one INSERT ... WITH cand AS (SELECT ...): a statement
    # that writes cannot run in parallel, and the planner expects the
    # classified selection to return a few thousand rows, so the single
    # statement could run on a plan that reserved ~130 customers a second
    # (run 13, 2027-01-02: 20 minutes for 671k; the same selection alone
    # takes 14 s). The selection into a temporary table is a plain, parallel
    # query; the reservation then reads a small, analysed table.
    # A statement that still goes wrong fails after STATEMENT_TIMEOUT and the
    # audience worker retries the zone (nothing of it was committed).
    db.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    db.execute(text("DROP TABLE IF EXISTS pg_temp.zone_candidates"))
    db.execute(
        text(f"""
            CREATE TEMP TABLE zone_candidates ON COMMIT DROP AS
            SELECT x.customer_msisdn FROM (
{_classified_sql(policy, segment)}
            ) x
            WHERE x.c = 0
              AND NOT EXISTS (SELECT 1 FROM campaign.audience_members am
                              WHERE am.campaign_run_id = :run_id AND am.customer_msisdn = x.customer_msisdn)
            ORDER BY x.customer_msisdn
            LIMIT :quota
        """),
        {"run_id": campaign_run_id, "base_id": base_id, "bv": base_version_id, "zone": zone, "cycle": cycle,
         "quota": quota, "excluded": excluded, "category": category, **({"segment": segment} if segment else {})},
    )
    db.execute(text("ANALYZE zone_candidates"))
    return db.execute(
        text("""
            WITH reserved AS (
                INSERT INTO campaign.rotation_members
                    (base_id, customer_msisdn, zone, cycle_number, state, campaign_run_id, updated_at)
                SELECT :base_id, customer_msisdn, :zone, :cycle, 'RESERVED', :run_id, now() FROM zone_candidates
                ON CONFLICT (base_id, customer_msisdn) DO UPDATE
                SET zone = EXCLUDED.zone, cycle_number = EXCLUDED.cycle_number, state = 'RESERVED',
                    campaign_run_id = EXCLUDED.campaign_run_id, updated_at = now()
                WHERE campaign.rotation_members.state <> 'RESERVED'
                RETURNING customer_msisdn
            )
            INSERT INTO campaign.audience_members (campaign_run_id, customer_msisdn, zone, base_id, eligible,
                                                   rotation_cycle)
            SELECT :run_id, customer_msisdn, :zone, :base_id, true, :cycle FROM reserved
            ON CONFLICT (campaign_run_id, customer_msisdn) DO NOTHING
        """),
        {"run_id": campaign_run_id, "base_id": base_id, "zone": zone, "cycle": cycle},
    ).rowcount


def rotate_zone(
    db: Session,
    *,
    campaign_run_id: int,
    base_id: int,
    base_version_id: int,
    zone: str,
    quota: int,
    excluded_product_codes: list[str],
    cooldown_category: str | None,
    subscriber_policy: str = "EXCLUDE_SUBSCRIBED",
    lifecycle_segment: str | None = None,
) -> ZoneRotationResult:
    """Selects up to ``quota`` customers of ``zone`` for the run, in the
    caller's transaction (caller commits). Takes the per-base advisory lock."""
    excluded = list(excluded_product_codes or [])
    category = cooldown_category or DEFAULT_COOLDOWN_CATEGORY
    _lock_base(db, base_id)
    cycle = _current_cycle(db, base_id, zone)
    if zone_already_processed(db, campaign_run_id, zone, base_id):
        # Another audience worker (redelivery after a rebalance) filled this
        # zone while we waited for the base lock: never select it twice.
        n = db.execute(text("SELECT count(*) FROM campaign.audience_members WHERE campaign_run_id = :r "
                            "AND zone = :z AND base_id = :b"),
                       {"r": campaign_run_id, "z": zone, "b": base_id}).scalar_one()
        logger.warning("rotation.zone_already_filled", campaign_run_id=campaign_run_id, zone=zone, base_id=base_id)
        return ZoneRotationResult(zone=zone, quota=quota, selected=int(n), cycle_number=cycle, rolled_over=False)
    rules = dict(policy=subscriber_policy, segment=lifecycle_segment)
    breakdown = zone_breakdown(db, base_id=base_id, base_version_id=base_version_id, zone=zone, cycle=cycle,
                               excluded=excluded, category=category, **rules)
    common = dict(campaign_run_id=campaign_run_id, base_id=base_id, base_version_id=base_version_id, zone=zone,
                  excluded=excluded, category=category, **rules)
    from app.services import run_progress

    run_progress.step(campaign_run_id, "select", zone=zone, base_members=breakdown.get("base_members"),
                      available=breakdown.get("available"))
    selected = _select_into(db, cycle=cycle, quota=quota, **common)
    rolled_over = False
    if selected < quota:
        consumed_this_cycle = db.execute(
            text("""
                SELECT EXISTS (SELECT 1 FROM campaign.rotation_members
                               WHERE base_id = :b AND zone = :z AND cycle_number = :c
                                 AND state IN ('CONTACTED','AMBIGUOUS','FAILED','RESERVED'))
            """),
            {"b": base_id, "z": zone, "c": cycle},
        ).scalar()
        if consumed_this_cycle:
            cycle += 1
            rolled_over = True
            db.execute(
                text("""
                    UPDATE campaign.rotation_state
                    SET cycle_number = :c, cycle_started_at = now(), algorithm = 'membership_v2', updated_at = now()
                    WHERE base_id = :b AND zone = :z
                """),
                {"b": base_id, "z": zone, "c": cycle},
            )
            selected += _select_into(db, cycle=cycle, quota=quota - selected, **common)
    db.execute(
        text("""
            UPDATE campaign.rotation_state
            SET total_eligible_at_cycle_start = COALESCE(:avail, total_eligible_at_cycle_start),
                algorithm = 'membership_v2', updated_at = now()
            WHERE base_id = :b AND zone = :z
        """),
        {"b": base_id, "z": zone, "avail": breakdown["available"] if not rolled_over else None},
    )
    result = ZoneRotationResult(zone=zone, quota=quota, selected=selected, cycle_number=cycle,
                                rolled_over=rolled_over, breakdown=breakdown)
    logger.info("rotation.zone_rotated", campaign_run_id=campaign_run_id, zone=zone, quota=quota, selected=selected,
                cycle_number=cycle, rolled_over=rolled_over, available_before=breakdown["available"])
    return result


def finalize_run(db: Session, campaign_run_id: int) -> dict:
    """Resolves the run's RESERVED memberships from its messages (caller
    commits). Per customer, across channels:
    any SENT -> CONTACTED; else any FAILED_UNCONFIRMED -> AMBIGUOUS;
    else a permanent gateway rejection -> FAILED; else (suppressed,
    cancelled, never queued, transient retries exhausted) -> RELEASED."""
    rows = db.execute(
        text("""
            WITH agg AS (
                SELECT customer_msisdn,
                       bool_or(status = 'SENT') AS sent,
                       bool_or(status = 'FAILED_UNCONFIRMED') AS ambiguous,
                       bool_or(status = 'DEAD' AND last_outcome = 'REJECTED_PERMANENT') AS rejected
                FROM campaign.messages WHERE campaign_run_id = :run
                GROUP BY customer_msisdn
            )
            UPDATE campaign.rotation_members rm
            SET state = CASE WHEN agg.sent THEN 'CONTACTED' WHEN agg.ambiguous THEN 'AMBIGUOUS'
                             WHEN agg.rejected THEN 'FAILED' ELSE 'RELEASED' END,
                updated_at = now()
            FROM agg
            WHERE rm.campaign_run_id = :run AND rm.state = 'RESERVED' AND rm.customer_msisdn = agg.customer_msisdn
            RETURNING rm.state
        """),
        {"run": campaign_run_id},
    ).all()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.state] = counts.get(r.state, 0) + 1
    released_unqueued = db.execute(
        text("""
            UPDATE campaign.rotation_members SET state = 'RELEASED', updated_at = now()
            WHERE campaign_run_id = :run AND state = 'RESERVED'
        """),
        {"run": campaign_run_id},
    ).rowcount
    counts["RELEASED"] = counts.get("RELEASED", 0) + released_unqueued
    logger.info("rotation.run_finalized", campaign_run_id=campaign_run_id, **counts)
    return counts
