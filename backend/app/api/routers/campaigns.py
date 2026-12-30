from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.bases import CampaignBase
from app.models.campaigns import Campaign, CampaignZoneAllocation
from app.models.dnd import DndList
from app.models.user import User
from app.services.audit import write_audit_log

router = APIRouter(prefix="/campaigns", tags=["campaigns"])

VALID_CHANNELS = {"SMS", "IVR", "DOCTOR"}
VALID_QUOTA_MODES = {"PERCENT", "ABSOLUTE"}


class CampaignOut(BaseModel):
    id: int
    name: str
    channels: list[str]
    status: str
    priority: int
    sender_id: str | None
    include_staff_notifications: bool
    approval_status: str = "PENDING_APPROVAL"
    automation_enabled: bool = False
    archived_at: datetime | None = None
    created_at: datetime | None = None
    campaign_type: str = "GENERAL"
    intent: str = "ACQUISITION"
    subscriber_policy: str = "EXCLUDE_SUBSCRIBED"
    lifecycle_segment: str | None = None

    model_config = {"from_attributes": True}


class ZoneAllocationIn(BaseModel):
    zone_code: str
    allocation_value: float
    # The base this quota draws from; omitted = the campaign's base_id.
    base_id: int | None = None


class CreateCampaignRequest(BaseModel):
    name: str
    description: str | None = None
    channels: list[str]
    base_id: int
    zone_allocations: list[ZoneAllocationIn]
    zone_quota_mode: str = "PERCENT"
    daily_target: int | None = None
    product_exclusion_codes: list[str] = []
    dnd_list_id: int | None = None
    cooldown_days: int = 7
    cooldown_category: str | None = None
    message_template: str | None = None
    priority: int = 100
    sender_id: str | None = None
    include_staff_notifications: bool = False
    channel_messages: dict[str, str] | None = None
    campaign_type: str = "GENERAL"
    intent: str = "ACQUISITION"
    subscriber_policy: str = "EXCLUDE_SUBSCRIBED"
    lifecycle_segment: str | None = None
    ab_config: dict | None = None
    series_config: dict | None = None

    @field_validator("channels")
    @classmethod
    def validate_channels(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("At least one channel is required")
        invalid = set(v) - VALID_CHANNELS
        if invalid:
            raise ValueError(f"Invalid channel(s): {invalid}. Must be one of {VALID_CHANNELS}")
        return v

    @field_validator("zone_quota_mode")
    @classmethod
    def validate_quota_mode(cls, v: str) -> str:
        if v not in VALID_QUOTA_MODES:
            raise ValueError(f"zone_quota_mode must be one of {VALID_QUOTA_MODES}")
        return v


@router.get(
    "", response_model=list[CampaignOut], dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))]
)
def list_campaigns(db: Session = Depends(get_db)) -> list[Campaign]:
    return db.query(Campaign).order_by(Campaign.created_at.desc()).all()


@router.get(
    "/{campaign_id}",
    response_model=CampaignOut,
    dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))],
)
def get_campaign(campaign_id: int, db: Session = Depends(get_db)) -> Campaign:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "campaign not found")
    return campaign


@router.post("", response_model=CampaignOut, status_code=status.HTTP_201_CREATED)
def create_campaign(
    req: CreateCampaignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_CREATE)),
) -> Campaign:
    """Creates a fully-configured campaign in one call (status=CONFIGURED
    directly) - a simplification from the documented DRAFT->CONFIGURED
    two-step lifecycle, since there's no partial-save UX yet. DRAFT remains
    a valid status for future incremental-save support.
    """
    _validate_config(db, req)

    campaign = Campaign(
        name=req.name,
        description=req.description,
        channels=req.channels,
        base_id=req.base_id,
        product_exclusion_codes=req.product_exclusion_codes,
        dnd_list_id=req.dnd_list_id,
        cooldown_days=req.cooldown_days,
        cooldown_category=req.cooldown_category,
        zone_quota_mode=req.zone_quota_mode,
        daily_target=req.daily_target,
        status="CONFIGURED",
        owner_id=current_user.id,
        message_template=req.message_template,
        channel_messages=req.channel_messages or None,
        priority=req.priority,
        sender_id=req.sender_id,
        include_staff_notifications=req.include_staff_notifications,
        campaign_type=req.campaign_type, intent=req.intent, subscriber_policy=req.subscriber_policy,
        lifecycle_segment=req.lifecycle_segment, ab_config=req.ab_config, series_config=req.series_config,
    )
    db.add(campaign)
    db.flush()
    _replace_allocations(db, campaign.id, req.zone_allocations, req.base_id)
    write_audit_log(
        db,
        actor_id=current_user.id,
        action="campaign.create",
        entity_type="campaign",
        entity_id=str(campaign.id),
        new_value={
            "name": campaign.name,
            "channels": campaign.channels,
            "base_id": campaign.base_id,
            "sender_id": campaign.sender_id,
            "include_staff_notifications": campaign.include_staff_notifications,
        },
    )
    db.commit()
    return campaign


def _replace_allocations(db: Session, campaign_id: int, allocations: list[ZoneAllocationIn],
                         default_base_id: int) -> None:
    db.execute(text("DELETE FROM campaign.campaign_zone_allocations WHERE campaign_id = :c"), {"c": campaign_id})
    db.flush()
    for alloc in allocations:
        db.add(CampaignZoneAllocation(campaign_id=campaign_id, base_id=alloc.base_id or default_base_id,
                                      zone_code=alloc.zone_code, allocation_value=alloc.allocation_value))
    db.flush()


def _validate_strategy(req) -> None:
    """Campaign type / business intent / subscriber policy (strategy_service)."""
    from app.services import strategy_service as ss

    if req.campaign_type not in ss.CAMPAIGN_TYPES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"campaign_type must be one of {ss.CAMPAIGN_TYPES}")
    if req.intent not in ss.INTENTS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"intent must be one of {ss.INTENTS}")
    if req.subscriber_policy not in ss.SUBSCRIBER_POLICIES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"subscriber_policy must be one of {ss.SUBSCRIBER_POLICIES}")
    if req.subscriber_policy == "TARGET_ACTIVE_SUBSCRIBERS":
        if not req.product_exclusion_codes:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "targeting active subscribers needs an explicit product (product codes)")
        if req.intent == "ACQUISITION":
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "acquisition campaigns exclude existing subscribers")
    if req.lifecycle_segment is not None:
        if req.lifecycle_segment not in ss.LIFECYCLE_SEGMENTS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"lifecycle_segment must be one of {ss.LIFECYCLE_SEGMENTS}")
        if not req.product_exclusion_codes:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "a lifecycle segment is defined per product")
        needs_target = req.lifecycle_segment != "FORMER"
        if needs_target != (req.subscriber_policy == "TARGET_ACTIVE_SUBSCRIBERS"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "FORMER customers are reached with EXCLUDE_SUBSCRIBED; NEW/ACTIVE/INACTIVE/"
                                "RECENTLY_ACTIVATED segments need TARGET_ACTIVE_SUBSCRIBERS")
    if req.campaign_type == "LIFECYCLE" and req.lifecycle_segment is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "LIFECYCLE campaigns need a lifecycle_segment")
    if req.campaign_type == "AB":
        h = float((req.ab_config or {}).get("holdout_pct") or 0)
        if not 0 <= h <= 50:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "ab_config.holdout_pct must be between 0 and 50")
    if req.campaign_type == "SERIES" and int((req.series_config or {}).get("step_gap_days") or 0) < 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "series_config.step_gap_days must be at least 1")


def _validate_config(db: Session, req: "CreateCampaignRequest") -> None:
    from app.campaigns.content import validate_messages, validate_sender_id

    err = validate_sender_id(req.sender_id)
    if err:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, err)
    unknown_ch = set(req.channel_messages or {}) - set(req.channels)
    if unknown_ch:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"content given for channel(s) not selected: {unknown_ch}")
    if req.message_template or req.channel_messages:
        _, errors = validate_messages(req.channels, req.message_template, req.channel_messages)
        if errors:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "; ".join(errors))
    _validate_strategy(req)
    if req.cooldown_days < 0 or req.cooldown_days > 365:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "cooldown_days must be between 0 and 365")
    if req.product_exclusion_codes:
        known = set(db.execute(text("SELECT code FROM campaign.customer_products WHERE code = ANY(:c) AND is_active"),
                               {"c": req.product_exclusion_codes}).scalars())
        missing = set(req.product_exclusion_codes) - known
        if missing:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown or inactive product exclusion(s): {missing}")
    base_ids = sorted({req.base_id} | {a.base_id for a in req.zone_allocations if a.base_id})
    for bid in base_ids:
        base = db.get(CampaignBase, bid)
        if base is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"base {bid} not found")
        current_version = db.execute(
            text("SELECT 1 FROM campaign.base_versions WHERE base_id = :id AND is_current"),
            {"id": bid},
        ).first()
        if current_version is None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"base {base.name} has no committed current version yet")

    if req.dnd_list_id is not None and db.get(DndList, req.dnd_list_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "dnd list not found")

    if not req.zone_allocations:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "At least one zone allocation is required")

    known_zones = {
        row[0]
        for row in db.execute(
            text("SELECT code FROM campaign.zone_configs WHERE code = ANY(:codes) AND is_active"),
            {"codes": [a.zone_code for a in req.zone_allocations]},
        ).all()
    }
    unknown = {a.zone_code for a in req.zone_allocations} - known_zones
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown or inactive zone code(s): {unknown}")
    keys = [(a.base_id or req.base_id, a.zone_code) for a in req.zone_allocations]
    if len(keys) != len(set(keys)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "each base and zone may have only one quota")
    if len(base_ids) > 1:
        # Several bases: every quota must name a zone its base covers.
        from app.services import audience_estimate

        covered = {bid: {z["zone"] for z in audience_estimate.base_zones(db, bid, own_transaction=False)["zones"]} for bid in base_ids}
        missing = sorted({f"{zone} (base {bid})" for bid, zone in keys if zone not in covered[bid]})
        if missing:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"the base has no members in: {', '.join(missing)}")

    if req.zone_quota_mode == "PERCENT":
        if not req.daily_target or req.daily_target <= 0:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "daily_target is required (and > 0) when zone_quota_mode is PERCENT"
            )
        total_pct = sum(a.allocation_value for a in req.zone_allocations)
        if total_pct > 100.0001:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Zone allocation percentages sum to {total_pct}, exceeding 100")




# ---------------------------------------------------------------------------
# Phase 4: full campaign management (detail, edit, duplicate, archive),
# approval, content preview and the execution schedule.
# ---------------------------------------------------------------------------

def _campaign_or_404(db: Session, campaign_id: int) -> Campaign:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "campaign not found")
    return campaign


def _schedule_row(db: Session, campaign_id: int) -> dict | None:
    row = db.execute(text("""
        SELECT id, schedule_type, run_date, weekdays, start_date, end_date, window_start, window_end, timezone,
               prepare_minutes_before, continue_next_window, catch_up_missed, status
        FROM campaign.schedules WHERE campaign_id = :c AND status IN ('ACTIVE','DISABLED') AND plan_id IS NULL
    """), {"c": campaign_id}).mappings().first()
    return dict(row) if row else None


@router.get("/{campaign_id}/detail", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def campaign_detail(campaign_id: int, db: Session = Depends(get_db)) -> dict:
    from app.campaigns.content import validate_messages
    from app.services.campaign_service import active_run_id, approval_state
    from app.services.scheduling import next_planned_dates

    c = _campaign_or_404(db, campaign_id)
    allocs = db.execute(text("SELECT zone_code, allocation_value, base_id FROM campaign.campaign_zone_allocations "
                             "WHERE campaign_id = :c ORDER BY zone_code, base_id"), {"c": c.id}).mappings().all()
    content_info, content_errors, effective, source = _content_state(db, c, validate_messages)
    sched = _schedule_row(db, c.id)
    executions = db.execute(text("""
        SELECT planned_date, action, campaign_run_id, detail, created_at FROM campaign.schedule_executions
        WHERE campaign_id = :c ORDER BY created_at DESC LIMIT 30
    """), {"c": c.id}).mappings().all()
    return {
        "id": c.id, "name": c.name, "description": c.description, "channels": c.channels, "base_id": c.base_id,
        "product_exclusion_codes": c.product_exclusion_codes, "dnd_list_id": c.dnd_list_id,
        "cooldown_days": c.cooldown_days, "cooldown_category": c.cooldown_category,
        "zone_quota_mode": c.zone_quota_mode, "daily_target": c.daily_target, "status": c.status,
        "message_template": c.message_template, "channel_messages": c.channel_messages or {},
        "priority": c.priority, "sender_id": c.sender_id, "include_staff_notifications": c.include_staff_notifications,
        "zone_allocations": [{"zone_code": a.zone_code, "allocation_value": float(a.allocation_value),
                              "base_id": a.base_id} for a in allocs],
        "base_ids": sorted({c.base_id} | {a.base_id for a in allocs}),
        "bases": [dict(r) for r in db.execute(
            text("SELECT id, name FROM campaign.bases WHERE id = ANY(:ids) ORDER BY id = :primary DESC, name"),
            {"ids": sorted({c.base_id} | {a.base_id for a in allocs}), "primary": c.base_id}).mappings()],
        "approval_status": c.approval_status, "approved_by": c.approved_by, "approved_at": c.approved_at,
        "approval_note": c.approval_note, "automation_enabled": c.automation_enabled, "archived_at": c.archived_at,
        "approval": approval_state(db, c), "active_run_id": active_run_id(db, c.id),
        "content": content_info, "content_errors": content_errors,
        "content_source": source, "effective_messages": effective,
        "schedule": sched, "next_planned_dates": next_planned_dates(sched, 5) if sched else [],
        "schedule_executions": [dict(e) for e in executions],
        "campaign_type": c.campaign_type, "intent": c.intent, "subscriber_policy": c.subscriber_policy,
        "lifecycle_segment": c.lifecycle_segment, "ab_config": c.ab_config, "series_config": c.series_config,
        "variants": _variants(db, c.id),
    }


class ContentPreviewRequest(BaseModel):
    channels: list[str]
    message_template: str | None = None
    channel_messages: dict[str, str] | None = None
    sender_id: str | None = None


@router.post("/content-preview", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def content_preview(req: ContentPreviewRequest) -> dict:
    """Encoding, characters and SMS segment count per channel, plus
    validation errors - used live by the campaign editor."""
    from app.campaigns.content import validate_messages, validate_sender_id

    info, errors = validate_messages(req.channels, req.message_template, req.channel_messages)
    sender_err = validate_sender_id(req.sender_id)
    if sender_err:
        errors.append(sender_err)
    return {"channels": info, "errors": errors}


@router.put("/{campaign_id}", response_model=CampaignOut)
def update_campaign(
    campaign_id: int,
    req: CreateCampaignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE)),
) -> Campaign:
    """Edits the configuration. Refused while a run of the campaign is
    active (the run would otherwise mix old and new configuration). An
    approved campaign whose configuration changes returns to
    PENDING_APPROVAL and loses automation authorisation."""
    from app.services.campaign_service import active_run_id, campaign_config, invalidate_approval_if_changed

    c = _campaign_or_404(db, campaign_id)
    if c.archived_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "campaign is archived")
    if active_run_id(db, c.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "a run of this campaign is active - stop or finish it first")
    _validate_config(db, req)
    old = campaign_config(db, c)
    for f in ("name", "description", "channels", "base_id", "product_exclusion_codes", "dnd_list_id", "cooldown_days",
              "cooldown_category", "zone_quota_mode", "daily_target", "message_template", "priority", "sender_id",
              "include_staff_notifications", "campaign_type", "intent", "subscriber_policy", "lifecycle_segment",
              "ab_config", "series_config"):
        setattr(c, f, getattr(req, f))
    c.channel_messages = req.channel_messages or None
    _replace_allocations(db, c.id, req.zone_allocations, req.base_id)
    reapproval = invalidate_approval_if_changed(db, c)
    write_audit_log(db, actor_id=current_user.id, action="campaign.update", entity_type="campaign",
                    entity_id=str(c.id), old_value=old, new_value={**campaign_config(db, c),
                                                                   "approval_reset": reapproval})
    db.commit()
    return c


@router.post("/{campaign_id}/duplicate", response_model=CampaignOut, status_code=status.HTTP_201_CREATED)
def duplicate_campaign(
    campaign_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_CREATE)),
) -> Campaign:
    """Copies configuration and allocations (not the schedule, approval or
    automation authorisation) into a new campaign pending approval."""
    c = _campaign_or_404(db, campaign_id)
    copy = Campaign(
        name=f"{c.name} (copy)", description=c.description, channels=list(c.channels), base_id=c.base_id,
        product_exclusion_codes=list(c.product_exclusion_codes or []), dnd_list_id=c.dnd_list_id,
        cooldown_days=c.cooldown_days, cooldown_category=c.cooldown_category, zone_quota_mode=c.zone_quota_mode,
        daily_target=c.daily_target, status="CONFIGURED", owner_id=current_user.id,
        message_template=c.message_template, channel_messages=c.channel_messages, priority=c.priority,
        sender_id=c.sender_id, include_staff_notifications=c.include_staff_notifications,
        campaign_type=c.campaign_type, intent=c.intent, subscriber_policy=c.subscriber_policy,
        lifecycle_segment=c.lifecycle_segment, ab_config=c.ab_config, series_config=c.series_config,
    )
    db.add(copy)
    db.flush()
    db.execute(text("""
        INSERT INTO campaign.campaign_variants (campaign_id, variant_key, channel, template_version_id, body, variables,
            priority, weight, is_fallback, is_control, series_step, rule)
        SELECT :new, variant_key, channel, template_version_id, body, variables, priority, weight, is_fallback,
               is_control, series_step, rule FROM campaign.campaign_variants WHERE campaign_id = :old
    """), {"new": copy.id, "old": c.id})
    db.execute(text("""
        INSERT INTO campaign.campaign_zone_allocations (campaign_id, base_id, zone_code, allocation_value)
        SELECT :new, base_id, zone_code, allocation_value FROM campaign.campaign_zone_allocations
        WHERE campaign_id = :old
    """), {"new": copy.id, "old": c.id})
    write_audit_log(db, actor_id=current_user.id, action="campaign.duplicate", entity_type="campaign",
                    entity_id=str(copy.id), new_value={"source_campaign_id": c.id})
    db.commit()
    return copy


@router.post("/{campaign_id}/archive", response_model=CampaignOut)
def archive_campaign(campaign_id: int, db: Session = Depends(get_db),
                     current_user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> Campaign:
    """Archives (history kept): refused while a run is active; cancels the
    schedule and removes automation authorisation."""
    from app.services.campaign_service import active_run_id

    c = _campaign_or_404(db, campaign_id)
    if active_run_id(db, c.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "a run of this campaign is active - stop or finish it first")
    c.archived_at = datetime.now(timezone.utc)
    c.automation_enabled = False
    db.execute(text("UPDATE campaign.schedules SET status = 'CANCELLED', is_active = false, updated_at = now() "
                    "WHERE campaign_id = :c AND status IN ('ACTIVE','DISABLED')"), {"c": c.id})
    write_audit_log(db, actor_id=current_user.id, action="campaign.archive", entity_type="campaign",
                    entity_id=str(c.id))
    db.commit()
    return c


@router.post("/{campaign_id}/unarchive", response_model=CampaignOut)
def unarchive_campaign(campaign_id: int, db: Session = Depends(get_db),
                       current_user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> Campaign:
    c = _campaign_or_404(db, campaign_id)
    c.archived_at = None
    c.approval_status = "PENDING_APPROVAL"
    write_audit_log(db, actor_id=current_user.id, action="campaign.unarchive", entity_type="campaign",
                    entity_id=str(c.id))
    db.commit()
    return c


class ApprovalRequest(BaseModel):
    note: str | None = None
    automation_enabled: bool = False


@router.post("/{campaign_id}/approve", response_model=CampaignOut)
def approve_campaign(campaign_id: int, req: ApprovalRequest, db: Session = Depends(get_db),
                     current_user: User = Depends(require_action(Action.CAMPAIGN_APPROVE))) -> Campaign:
    """Approves the CURRENT configuration (stored as a hash: any later edit
    voids the approval). automation_enabled=true additionally authorises
    the scheduler to run this campaign unattended. With
    APPROVAL_REQUIRE_SECOND_PERSON the approver must differ from the owner."""
    from app.campaigns.content import validate_messages
    from app.core.config import get_settings
    from app.services.campaign_service import approval_state

    c = _campaign_or_404(db, campaign_id)
    if c.archived_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "campaign is archived")
    if get_settings().approval_require_second_person and c.owner_id == current_user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "the campaign owner cannot approve their own campaign")
    _assert_content_ready(db, c, validate_messages)
    if req.automation_enabled and _schedule_row(db, c.id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "configure a schedule before authorising automation")
    st = approval_state(db, c)
    c.approval_status = "APPROVED"
    c.approved_by = current_user.id
    c.approved_at = datetime.now(timezone.utc)
    c.approved_config_hash = st["config_hash"]
    c.approval_note = req.note
    c.automation_enabled = req.automation_enabled
    write_audit_log(db, actor_id=current_user.id, action="campaign.approve", entity_type="campaign",
                    entity_id=str(c.id), new_value={"config_hash": st["config_hash"], "note": req.note,
                                                    "automation_enabled": req.automation_enabled})
    db.commit()
    return c


def _variants(db: Session, campaign_id: int) -> list[dict]:
    from app.services import strategy_service as ss

    return ss.list_variants(db, campaign_id)


def _content_state(db: Session, c: Campaign, validate_messages) -> tuple[dict, list, dict, str]:
    """What each channel will send, for the campaign detail. Attached template
    variants take precedence over the campaign's own text (as at approval and
    dispatch), so a template-based campaign is not reported as missing
    content."""
    from app.services import strategy_service as ss

    variants = ss.list_variants(db, c.id)
    if not variants:
        info, errors = validate_messages(c.channels, c.message_template, c.channel_messages)
        bodies = {ch: (c.channel_messages or {}).get(ch) or c.message_template or "" for ch in c.channels}
        return info, errors, bodies, "TEXT"
    bodies: dict[str, str] = {}
    for v in variants:
        if not v["is_control"] and v["body_preview"]:
            bodies.setdefault(v["channel"], v["body_preview"])
    info, errors = validate_messages(c.channels, None, bodies)
    errors = [e.replace("message content is required", "no template attached") for e in errors]
    try:
        ss.validate(c, variants)
    except ss.StrategyError as exc:
        errors.append(str(exc))
    return info, errors, bodies, "TEMPLATE"


def _assert_content_ready(db: Session, c: Campaign, validate_messages) -> None:
    """Approval needs sendable content: approved template variants (validated
    for the campaign type), or the campaign's own per-channel text."""
    from app.services import strategy_service as ss

    variants = ss.list_variants(db, c.id)
    if variants:
        try:
            ss.validate(c, [{**v, "rule": v["rule"]} for v in variants])
        except ss.StrategyError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        unapproved = db.execute(text("""
            SELECT count(*) FROM campaign.campaign_variants cv
            JOIN campaign.message_template_versions tv ON tv.id = cv.template_version_id
            WHERE cv.campaign_id = :c AND tv.approved_at IS NULL"""), {"c": c.id}).scalar()
        if unapproved:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "every variant must use an approved template version")
        return
    if c.campaign_type in ("SMART", "AB", "SERIES"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{c.campaign_type} campaigns need message variants")
    _, errors = validate_messages(c.channels, c.message_template, c.channel_messages)
    if errors:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "; ".join(errors))


class VariantIn(BaseModel):
    key: str
    channel: str
    template_id: int | None = None
    template_version_id: int | None = None
    priority: int = 100
    weight: int = 0
    is_fallback: bool = False
    is_control: bool = False
    series_step: int | None = None
    rule: dict | None = None


@router.get("/{campaign_id}/variants", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def get_variants(campaign_id: int, db: Session = Depends(get_db)) -> list[dict]:
    _campaign_or_404(db, campaign_id)
    return _variants(db, campaign_id)


@router.put("/{campaign_id}/variants")
def put_variants(campaign_id: int, req: list[VariantIn], db: Session = Depends(get_db),
                 current_user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> list[dict]:
    """Replaces the campaign's variants - a material edit: an approved
    campaign returns to PENDING_APPROVAL (and any plan containing it is
    invalidated by its hash)."""
    from app.services import strategy_service as ss
    from app.services.campaign_service import active_run_id, campaign_config, invalidate_approval_if_changed

    c = _campaign_or_404(db, campaign_id)
    if c.archived_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "campaign is archived")
    if active_run_id(db, c.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "a run of this campaign is active - stop or finish it first")
    old = campaign_config(db, c)
    try:
        out = ss.save_variants(db, c, [v.model_dump() for v in req])
    except ss.StrategyError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    reapproval = invalidate_approval_if_changed(db, c)
    write_audit_log(db, actor_id=current_user.id, action="campaign.variants_update", entity_type="campaign",
                    entity_id=str(c.id), old_value={"variants": old.get("variants")},
                    new_value={"variants": campaign_config(db, c).get("variants"), "approval_reset": reapproval})
    db.commit()
    return out


@router.get("/{campaign_id}/variants/preview", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def preview_variants(campaign_id: int, db: Session = Depends(get_db)) -> dict:
    from app.services import strategy_service as ss

    c = _campaign_or_404(db, campaign_id)
    try:
        out = ss.preview(db, c)
    except ss.StrategyError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    db.rollback()
    return out


@router.post("/{campaign_id}/reject", response_model=CampaignOut)
def reject_campaign(campaign_id: int, req: ApprovalRequest, db: Session = Depends(get_db),
                    current_user: User = Depends(require_action(Action.CAMPAIGN_APPROVE))) -> Campaign:
    """Rejects (or withdraws an approval): no new run can start; the
    scheduler stops creating runs."""
    c = _campaign_or_404(db, campaign_id)
    c.approval_status = "REJECTED"
    c.automation_enabled = False
    c.approval_note = req.note
    write_audit_log(db, actor_id=current_user.id, action="campaign.reject", entity_type="campaign",
                    entity_id=str(c.id), new_value={"note": req.note})
    db.commit()
    return c


class ScheduleIn(BaseModel):
    schedule_type: str  # ONE_TIME | RECURRING
    run_date: date | None = None
    weekdays: list[int] | None = None  # ISO 1=Mon .. 7=Sun
    start_date: date | None = None
    end_date: date | None = None
    window_start: time = time(8, 0)
    window_end: time = time(18, 30)
    prepare_minutes_before: int = 30
    continue_next_window: bool = False
    catch_up_missed: bool = False

    @field_validator("schedule_type")
    @classmethod
    def _type(cls, v: str) -> str:
        if v not in ("ONE_TIME", "RECURRING"):
            raise ValueError("schedule_type must be ONE_TIME or RECURRING")
        return v


@router.put("/{campaign_id}/schedule")
def set_schedule(campaign_id: int, req: ScheduleIn, db: Session = Depends(get_db),
                 current_user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    """Creates or replaces the campaign's execution schedule (timezone
    Africa/Dar_es_Salaam). Changing a schedule voids an approval."""
    from app.services.campaign_service import invalidate_approval_if_changed

    c = _campaign_or_404(db, campaign_id)
    if c.archived_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "campaign is archived")
    if req.window_end <= req.window_start:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "window_end must be after window_start (same day)")
    from app.services import campaign_hours
    if not campaign_hours.window_within_hours(req.window_start, req.window_end):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "schedule window must lie within the permitted campaign hours 08:00-18:30 EAT")
    if req.schedule_type == "ONE_TIME" and req.run_date is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "run_date is required for a one-time schedule")
    if req.schedule_type == "RECURRING":
        if not req.weekdays or any(d < 1 or d > 7 for d in req.weekdays):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "weekdays (1=Mon..7=Sun) are required")
        if req.end_date and req.start_date and req.end_date < req.start_date:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "end_date is before start_date")
    if not 0 <= req.prepare_minutes_before <= 720:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "prepare_minutes_before must be 0-720")
    existing = _schedule_row(db, c.id)
    params = {**req.model_dump(), "c": c.id, "u": current_user.id,
              "weekdays": sorted(set(req.weekdays)) if req.weekdays else None}
    if existing:
        db.execute(text("""
            UPDATE campaign.schedules SET schedule_type = :schedule_type, run_date = :run_date, weekdays = :weekdays,
                start_date = :start_date, end_date = :end_date, window_start = :window_start,
                window_end = :window_end, prepare_minutes_before = :prepare_minutes_before,
                continue_next_window = :continue_next_window, catch_up_missed = :catch_up_missed,
                updated_at = now()
            WHERE id = :id
        """), {**params, "id": existing["id"]})
    else:
        db.execute(text("""
            INSERT INTO campaign.schedules (campaign_id, schedule_type, run_date, weekdays, start_date, end_date,
                window_start, window_end, prepare_minutes_before, continue_next_window, catch_up_missed,
                status, is_active, created_by)
            VALUES (:c, :schedule_type, :run_date, :weekdays, :start_date, :end_date, :window_start, :window_end,
                    :prepare_minutes_before, :continue_next_window, :catch_up_missed, 'ACTIVE', true, :u)
        """), params)
    db.flush()
    reapproval = invalidate_approval_if_changed(db, c)
    write_audit_log(db, actor_id=current_user.id, action="schedule.set", entity_type="campaign",
                    entity_id=str(c.id), new_value={**req.model_dump(mode="json"), "approval_reset": reapproval})
    db.commit()
    return {"schedule": _schedule_row(db, c.id), "approval_reset": reapproval}


@router.post("/{campaign_id}/schedule/{action}")
def schedule_action(campaign_id: int, action: str, db: Session = Depends(get_db),
                    current_user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    """enable | disable | cancel the schedule. Disable/cancel never touch a
    run already in progress (stop it from the execution monitor)."""
    target = {"enable": "ACTIVE", "disable": "DISABLED", "cancel": "CANCELLED"}.get(action)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown schedule action")
    sched = _schedule_row(db, campaign_id)
    if sched is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "campaign has no schedule")
    db.execute(text("UPDATE campaign.schedules SET status = :s, is_active = :a, updated_at = now() WHERE id = :id"),
               {"s": target, "a": target == "ACTIVE", "id": sched["id"]})
    write_audit_log(db, actor_id=current_user.id, action=f"schedule.{action}", entity_type="campaign",
                    entity_id=str(campaign_id))
    db.commit()
    return {"schedule_status": target}
