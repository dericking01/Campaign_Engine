"""Campaign creation and audience-generation orchestration - Phase 4.

generate_audience() is the resumable entry point invoked by
worker-audience: iterates the campaign's configured zone allocations,
skipping any zone that already has rows for this campaign_run_id (see
app.rotation.engine's module docstring for why that's a valid and
sufficient resumability check). Phase 2: concurrency is guarded inside
the engine by a Postgres advisory lock per base (no Redis lock), and the
snapshot records a non-overlapping exclusion breakdown per zone.
"""

import math
from datetime import date, datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.campaigns import Campaign, CampaignRun, CampaignZoneAllocation
from app.rotation.engine import rotate_zone, zone_already_processed
from app.services import run_progress, table_stats

logger = get_logger(component="campaign_service")

ACTIVE_RUN_STATUSES = ("PENDING", "AUDIENCE_GENERATING", "READY", "SCHEDULED", "RUNNING", "PAUSED")


class CampaignNotRunnable(ValueError):
    """The campaign cannot get a new run or start one (archived, not approved,
    configuration changed since approval, or another run active)."""


def active_run_id(db: Session, campaign_id: int) -> int | None:
    return db.execute(
        text("SELECT id FROM campaign.campaign_runs WHERE campaign_id = :c AND status = ANY(:s) LIMIT 1"),
        {"c": campaign_id, "s": list(ACTIVE_RUN_STATUSES)},
    ).scalar()


def campaign_config(db: Session, campaign: Campaign) -> dict:
    """Everything that changes what is sent, to whom or when - the input of
    the approval hash (app.campaigns.content.config_hash)."""
    allocs = db.execute(
        text("SELECT zone_code, allocation_value, base_id FROM campaign.campaign_zone_allocations "
             "WHERE campaign_id = :c ORDER BY zone_code, base_id"), {"c": campaign.id}).all()
    sched = db.execute(
        text("""SELECT schedule_type, run_date, weekdays, start_date, end_date, window_start, window_end,
                       timezone, prepare_minutes_before, continue_next_window, catch_up_missed
                FROM campaign.schedules WHERE campaign_id = :c AND status IN ('ACTIVE','DISABLED')
                  AND plan_id IS NULL"""),
        {"c": campaign.id}).mappings().first()
    cfg = {
        "channels": sorted(campaign.channels or []), "base_id": campaign.base_id,
        "product_exclusion_codes": sorted(campaign.product_exclusion_codes or []),
        "dnd_list_id": campaign.dnd_list_id, "cooldown_days": campaign.cooldown_days,
        "cooldown_category": campaign.cooldown_category, "zone_quota_mode": campaign.zone_quota_mode,
        "daily_target": campaign.daily_target, "message_template": campaign.message_template,
        "channel_messages": campaign.channel_messages or {}, "sender_id": campaign.sender_id,
        "include_staff_notifications": campaign.include_staff_notifications,
        # The base joins an entry only when it is not the campaign's own, so
        # single-base campaigns keep their approval across this change.
        "allocations": [[a.zone_code, float(a.allocation_value)]
                        + ([a.base_id] if a.base_id != campaign.base_id else []) for a in allocs],
        "schedule": dict(sched) if sched else None,
    }
    # Strategy keys join the hash only when used, so campaigns approved
    # before Campaign Intelligence keep their approval across the upgrade.
    strategy = {"campaign_type": campaign.campaign_type, "intent": campaign.intent,
                "subscriber_policy": campaign.subscriber_policy, "lifecycle_segment": campaign.lifecycle_segment,
                "ab_config": campaign.ab_config, "series_config": campaign.series_config}
    if strategy != {"campaign_type": "GENERAL", "intent": "ACQUISITION", "subscriber_policy": "EXCLUDE_SUBSCRIBED",
                    "lifecycle_segment": None, "ab_config": None, "series_config": None}:
        cfg["strategy"] = strategy
    variants = strategy_variants(db, campaign.id)
    if variants:
        cfg["variants"] = variants
    return cfg


def strategy_variants(db: Session, campaign_id: int) -> list:
    from app.services.strategy_service import config_snapshot

    return config_snapshot(db, campaign_id)


def approval_state(db: Session, campaign: Campaign) -> dict:
    from app.campaigns.content import config_hash

    current = config_hash(campaign_config(db, campaign))
    approved = campaign.approval_status == "APPROVED" and campaign.approved_config_hash == current
    changed = campaign.approval_status == "APPROVED" and not approved
    return {"approved": approved, "changed_since_approval": changed, "config_hash": current}


def assert_runnable(db: Session, campaign: Campaign) -> None:
    """Gate for every run start (manual or scheduled): the campaign must be
    approved and unchanged since approval."""
    if campaign.archived_at is not None:
        raise CampaignNotRunnable("campaign is archived")
    st = approval_state(db, campaign)
    if st["changed_since_approval"]:
        raise CampaignNotRunnable("campaign configuration changed since approval - re-approval required")
    if not st["approved"]:
        raise CampaignNotRunnable(f"campaign is not approved (status {campaign.approval_status})")


def invalidate_approval_if_changed(db: Session, campaign: Campaign) -> bool:
    """After an edit: an approved campaign whose configuration changed goes
    back to PENDING_APPROVAL (and loses automation authorisation)."""
    st = approval_state(db, campaign)
    if st["changed_since_approval"]:
        campaign.approval_status = "PENDING_APPROVAL"
        campaign.automation_enabled = False
        return True
    return False


def _current_base_version_id(db: Session, base_id: int) -> int:
    version = db.execute(
        text("SELECT id FROM campaign.base_versions WHERE base_id = :base_id AND is_current"),
        {"base_id": base_id},
    ).first()
    if version is None:
        raise ValueError(f"base {base_id} has no current committed version")
    return version.id


QuotaKey = tuple[str, int]  # (zone_code, base_id)


def _resolve_zone_quotas(campaign: Campaign, allocations: list[CampaignZoneAllocation]) -> dict[QuotaKey, int]:
    """Quotas per (zone, base). PERCENT mode: allocation_value is a
    percentage of daily_target, rounded down except the last allocation (by
    zone code then base id, for determinism) absorbs the rounding remainder
    so quotas sum to exactly daily_target rather than drifting under it.
    ABSOLUTE mode: allocation_value is already the row count."""
    if campaign.zone_quota_mode == "ABSOLUTE":
        return {(a.zone_code, a.base_id): int(a.allocation_value) for a in allocations}

    if not campaign.daily_target:
        raise ValueError("daily_target is required when zone_quota_mode is PERCENT")

    ordered = sorted(allocations, key=lambda a: (a.zone_code, a.base_id))
    quotas: dict[QuotaKey, int] = {}
    running_total = 0
    for i, alloc in enumerate(ordered):
        key = (alloc.zone_code, alloc.base_id)
        if i == len(ordered) - 1:
            quotas[key] = campaign.daily_target - running_total
        else:
            share = math.floor(campaign.daily_target * float(alloc.allocation_value) / 100)
            quotas[key] = share
            running_total += share
    return quotas


def scale_quotas(quotas: dict, target: int) -> dict:
    """A plan entry's daily_target: the campaign's zone split scaled to the
    target (largest remainder, ties by zone code), summing to exactly it."""
    total = sum(quotas.values())
    if total <= 0:
        return quotas
    raw = {z: target * q / total for z, q in quotas.items()}
    out = {z: math.floor(v) for z, v in raw.items()}
    for z in sorted(raw, key=lambda z: (-(raw[z] - out[z]), z))[: target - sum(out.values())]:
        out[z] += 1
    return out


def create_run_and_request_audience(db: Session, campaign_id: int, run_date: date, *,
                                    schedule_id: int | None = None, trigger: str = "MANUAL") -> CampaignRun:
    """Creates the campaign_run row and writes the outbox event that
    triggers worker-audience - the API-side half of the flow, mirroring
    how imports request staging. Refused for archived campaigns and while
    another run of the campaign is active (also DB-enforced)."""
    from app.services.outbox import write_event

    campaign = db.get(Campaign, campaign_id)
    if campaign is None or campaign.archived_at is not None:
        raise CampaignNotRunnable("campaign is archived or does not exist")
    if active_run_id(db, campaign_id) is not None:
        raise CampaignNotRunnable("another run of this campaign is still active")
    campaign_run = CampaignRun(campaign_id=campaign_id, run_date=run_date, status="PENDING",
                               schedule_id=schedule_id, trigger=trigger)
    db.add(campaign_run)
    db.flush()

    write_event(
        db,
        aggregate_type="campaign_run",
        aggregate_id=str(campaign_run.id),
        event_type="audience.generate_requested",
        payload={"campaign_run_id": campaign_run.id},
        kafka_topic="campaign.audience.events",
        kafka_key=str(campaign_run.id),
    )
    db.commit()
    return campaign_run


def generate_audience(db: Session, campaign_run_id: int) -> None:
    """Generates the run's audience zone by zone (one transaction per zone,
    see app.rotation.engine). Resumable: zones already holding rows for this
    run are skipped. Fails closed (run -> FAILED with status_reason) when
    the subscriber projection the campaign relies on is stale."""
    import json
    import time

    from app.observability import metrics
    from app.services import eligibility_service as elig

    run = db.get(CampaignRun, campaign_run_id)
    if run is None:
        raise ValueError(f"campaign_run {campaign_run_id} not found")
    if run.status not in ("PENDING", "AUDIENCE_GENERATING"):
        logger.info("audience.skip_already_processed", campaign_run_id=campaign_run_id, status=run.status)
        return

    campaign = db.get(Campaign, run.campaign_id)
    if campaign is None:
        raise ValueError(f"campaign {run.campaign_id} not found")

    run_progress.step(campaign_run_id, "freshness")
    stale = elig.projection_freshness(db, list(campaign.product_exclusion_codes or []))
    if stale:
        reason = f"audience generation refused: {elig.ProjectionStale(stale)}"
        db.execute(
            text("""UPDATE campaign.campaign_runs SET status = 'FAILED', status_reason = :r, updated_at = now()
                    WHERE id = :id AND status IN ('PENDING','AUDIENCE_GENERATING')"""),
            {"id": campaign_run_id, "r": reason[:500]},
        )
        db.commit()
        metrics.incr("eligibility:projection_stale_refusals")
        logger.error("audience.refused_projection_stale", campaign_run_id=campaign_run_id, stale=stale)
        return

    started = time.monotonic()
    db.execute(
        text("UPDATE campaign.campaign_runs SET status = 'AUDIENCE_GENERATING', updated_at = now() WHERE id = :id"),
        {"id": campaign_run_id},
    )
    db.commit()

    base_version_id = _current_base_version_id(db, campaign.base_id)
    versions: dict[int, int] = {campaign.base_id: base_version_id}
    allocations = (
        db.query(CampaignZoneAllocation).filter(CampaignZoneAllocation.campaign_id == campaign.id).all()
    )
    quotas = _resolve_zone_quotas(campaign, allocations)
    if run.schedule_id is not None:
        override = db.execute(text("SELECT daily_target FROM campaign.schedules WHERE id = :s"),
                              {"s": run.schedule_id}).scalar()
        if override:
            quotas = scale_quotas(quotas, int(override))

    inactive = {
        r.code
        for r in db.execute(
            text("SELECT code FROM campaign.zone_configs WHERE code = ANY(:codes) AND NOT is_active"),
            {"codes": sorted({z for z, _ in quotas})},
        )
    }
    # Snapshot keys: the zone, or "zone · base" when several bases share it.
    multi_base = len({b for _, b in quotas}) > 1
    shared = {z for z, _ in quotas if sum(1 for z2, _ in quotas if z2 == z) > 1}
    base_names = dict(db.execute(text("SELECT id, name FROM campaign.bases WHERE id = ANY(:ids)"),
                                 {"ids": sorted({b for _, b in quotas})}).all())
    zones: dict[str, dict] = {}
    for (zone, base_id), quota in sorted(quotas.items()):
        label = f"{zone} · {base_names.get(base_id, base_id)}" if zone in shared else zone
        tag = {"zone": zone, "base_id": base_id} if multi_base else {}
        if zone in inactive:
            # A deactivated zone is not targeted; recorded, never silent.
            zones[label] = {**tag, "quota": quota, "selected": 0, "shortfall": quota, "skipped": "ZONE_INACTIVE"}
            logger.warning("audience.zone_inactive_skipped", campaign_run_id=campaign_run_id, zone=zone)
            continue
        if zone_already_processed(db, campaign_run_id, zone, base_id if multi_base else None):
            logger.info("audience.zone_already_done", campaign_run_id=campaign_run_id, zone=zone, base_id=base_id)
            continue
        if base_id not in versions:
            versions[base_id] = _current_base_version_id(db, base_id)
        # Fresh planner statistics before each zone's single large statement
        # (an earlier zone's reservations or a bulk delete can make them stale).
        table_stats.refresh_if_stale(db)
        z_started = time.monotonic()
        # Tags this zone's transaction for the run monitor (reset at commit).
        db.execute(text("SELECT set_config('application_name', :n, true)"),
                   {"n": run_progress.APP_NAME.format(campaign_run_id)})
        run_progress.step(campaign_run_id, "breakdown", zone=label, quota=quota)
        result = rotate_zone(
            db,
            campaign_run_id=campaign_run_id,
            base_id=base_id,
            base_version_id=versions[base_id],
            zone=zone,
            quota=quota,
            excluded_product_codes=campaign.product_exclusion_codes,
            cooldown_category=campaign.cooldown_category,
            subscriber_policy=campaign.subscriber_policy or "EXCLUDE_SUBSCRIBED",
            lifecycle_segment=campaign.lifecycle_segment,
        )
        db.commit()
        zones[label] = {**tag, **result.breakdown, "quota": quota, "selected": result.selected,
                       "shortfall": result.shortfall, "cycle": result.cycle_number,
                       "rolled_over": result.rolled_over, "seconds": round(time.monotonic() - z_started, 2)}

    run_progress.step(campaign_run_id, "snapshot")
    snapshot_exists = db.execute(
        text("SELECT 1 FROM campaign.audience_snapshots WHERE campaign_run_id = :id"),
        {"id": campaign_run_id},
    ).first()
    if snapshot_exists is None:
        totals = db.execute(
            text("""
                SELECT count(*) AS total, count(*) FILTER (WHERE eligible) AS eligible
                FROM campaign.audience_members WHERE campaign_run_id = :id
            """),
            {"id": campaign_run_id},
        ).one()
        keys = ("base_members", "dnd", "already_subscribed", "not_subscribed", "lifecycle_not_matched", "cooldown", "frequency_cap", "rotation_consumed", "available",
                "quota", "selected", "shortfall")
        breakdown = {
            "definition": "Per zone, each base member is counted once under the first matching rule "
                          "(DND > ALREADY_SUBSCRIBED or NOT_SUBSCRIBED > LIFECYCLE_NOT_MATCHED > COOLDOWN > FREQUENCY_CAP > ROTATION_CONSUMED); 'available' matched none. "
                          "Counts are taken before selection; categories do not overlap and sum to base_members.",
            "zones": zones,
            "totals": {k: sum(z.get(k, 0) for z in zones.values()) for k in keys},
            "generation_seconds": round(time.monotonic() - started, 2),
        }
        db.execute(
            text("""
                INSERT INTO campaign.audience_snapshots
                    (campaign_run_id, base_version_id, dnd_list_id, generated_at,
                     total_candidates, total_eligible, exclusion_breakdown)
                VALUES (:run_id, :base_version_id, :dnd_list_id, :generated_at, :total, :eligible,
                        CAST(:breakdown AS jsonb))
            """),
            {
                "run_id": campaign_run_id,
                "base_version_id": base_version_id,
                "dnd_list_id": campaign.dnd_list_id,
                "generated_at": datetime.now(timezone.utc),
                "total": breakdown["totals"]["base_members"],
                "eligible": totals.eligible,
                "breakdown": json.dumps(breakdown),
            },
        )

    db.execute(
        text("""
            UPDATE campaign.campaign_runs SET
                status = 'READY', status_reason = NULL,
                audience_snapshot_id = (SELECT id FROM campaign.audience_snapshots WHERE campaign_run_id = :id),
                updated_at = now()
            WHERE id = :id
        """),
        {"id": campaign_run_id},
    )
    db.commit()
    run_progress.step(campaign_run_id, "waiting_start")
    elapsed = time.monotonic() - started
    metrics.observe("audience:generation", elapsed)
    logger.info("audience.generated", campaign_run_id=campaign_run_id,
                total_selected=sum(z["selected"] for z in zones.values()), seconds=round(elapsed, 2))
