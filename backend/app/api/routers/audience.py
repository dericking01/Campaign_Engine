from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.audience.eligibility import compute_eligibility_preview
from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.bases import BaseVersion
from app.models.campaigns import CampaignRun
from app.models.user import User
from app.services import audience_estimate
from app.services import strategy_service as ss

router = APIRouter(prefix="/audience", tags=["audience"])


class EligibilityPreviewRequest(BaseModel):
    base_version_id: int
    excluded_product_codes: list[str] = []
    campaign_category: str | None = None


class EligibilityPreviewResponse(BaseModel):
    total_candidates: int
    dnd_excluded: int
    subscriber_excluded: int
    cooldown_excluded: int
    frequency_excluded: int = 0
    final_eligible: int
    zone_breakdown: dict[str, int]


@router.post(
    "/preview",
    response_model=EligibilityPreviewResponse,
    dependencies=[Depends(require_action(Action.CAMPAIGN_CONFIGURE))],
)
def preview_eligibility(
    req: EligibilityPreviewRequest, db: Session = Depends(get_db)
) -> dict:
    """General-purpose Odoo-like dry-run: total candidates / DND excluded /
    subscriber excluded / cooldown excluded / final eligible / per-zone
    breakdown (requirements doc §20) - the set-based query design from
    docs/architecture.md §5. Not tied to a campaign yet (Phase 4 adds
    campaigns/campaign_runs and a persisted audience_members version of
    this same query) - callers specify the base version and exclusion
    scope directly.
    """
    base_version = db.get(BaseVersion, req.base_version_id)
    if base_version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "base version not found")

    return compute_eligibility_preview(
        db,
        base_version_id=req.base_version_id,
        excluded_product_codes=req.excluded_product_codes,
        campaign_category=req.campaign_category,
    )


class AudienceEstimateRequest(BaseModel):
    base_id: int
    excluded_product_codes: list[str] = []
    cooldown_category: str | None = None
    subscriber_policy: str = "EXCLUDE_SUBSCRIBED"
    lifecycle_segment: str | None = None
    # The campaign being edited: its own scheduled run is not counted against it.
    campaign_id: int | None = None


class ZoneClaimOut(BaseModel):
    campaign_id: int
    customers: int


class UpcomingCampaignOut(BaseModel):
    campaign_id: int
    campaign_name: str
    date: str
    state: str
    run_id: int | None
    approval_status: str
    customers: int


class ZoneEstimateOut(BaseModel):
    zone: str
    cycle_number: int
    base_members: int
    dnd: int
    already_subscribed: int
    not_subscribed: int
    lifecycle_not_matched: int
    cooldown: int
    frequency_cap: int
    rotation_consumed: int
    reusable_after_rotation: int
    upcoming_claims: int = 0
    claims: list[ZoneClaimOut] = []
    claims_approximate: bool = False
    available: int


class AudienceEstimateOut(BaseModel):
    base_id: int
    base_version_id: int
    member_count: int | None
    unzoned_members: int
    cooldown_category: str
    excluded_product_codes: list[str]
    subscriber_policy: str
    zones: list[ZoneEstimateOut]
    total_available: int
    upcoming_campaigns: list[UpcomingCampaignOut] = []
    computed_at: float
    duration_ms: int
    cached: bool


@router.post(
    "/estimate",
    response_model=AudienceEstimateOut,
    dependencies=[Depends(require_action(Action.CAMPAIGN_CONFIGURE))],
)
def estimate_audience(req: AudienceEstimateRequest, db: Session = Depends(get_db)) -> dict:
    """How many of each zone's customers a run of a campaign with these
    settings could select right now, and why the rest would be skipped.
    Uses the audience job's own breakdown, read-only; cached for 5 minutes."""
    if req.subscriber_policy not in ss.SUBSCRIBER_POLICIES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"subscriber_policy must be one of {ss.SUBSCRIBER_POLICIES}")
    if req.lifecycle_segment is not None and req.lifecycle_segment not in ss.LIFECYCLE_SEGMENTS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"lifecycle_segment must be one of {ss.LIFECYCLE_SEGMENTS}")
    try:
        return audience_estimate.estimate(
            db, base_id=req.base_id, excluded_product_codes=req.excluded_product_codes,
            cooldown_category=(req.cooldown_category or "").strip() or None,
            subscriber_policy=req.subscriber_policy, lifecycle_segment=req.lifecycle_segment,
            campaign_id=req.campaign_id,
        )
    except audience_estimate.NoCurrentVersion as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


class AudienceMemberOut(BaseModel):
    customer_msisdn: str
    zone: str
    eligible: bool


class AudienceMembersPage(BaseModel):
    items: list[AudienceMemberOut]
    total: int
    limit: int
    offset: int


@router.get("/runs/{run_id}/members", response_model=AudienceMembersPage)
def list_audience_members(
    run_id: int, limit: int = 100, offset: int = 0, db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_VIEW)),
) -> dict:
    """Answers "exactly which customers were selected" - server-side
    paginated (default page size 100, capped at 1000), never rendering
    millions of rows client-side.
    """
    if db.get(CampaignRun, run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "campaign run not found")
    limit = min(limit, 1000)
    from app.api.routers.messages import _can_view_pii, _msisdn

    pii = _can_view_pii(db, current_user)  # masked unless customer:pii_view

    total = db.execute(
        text("SELECT count(*) FROM campaign.audience_members WHERE campaign_run_id = :id"),
        {"id": run_id},
    ).scalar_one()
    rows = db.execute(
        text("""
            SELECT customer_msisdn, zone, eligible FROM campaign.audience_members
            WHERE campaign_run_id = :id
            ORDER BY customer_msisdn
            LIMIT :limit OFFSET :offset
        """),
        {"id": run_id, "limit": limit, "offset": offset},
    ).all()
    return {
        "items": [{"customer_msisdn": _msisdn(r.customer_msisdn, pii), "zone": r.zone, "eligible": r.eligible}
                  for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/attributes", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def audience_attributes(db: Session = Depends(get_db)) -> list[dict]:
    """Attributes the smart-rule builder may use, with their real source and
    whether data exists. Demographics that are not recorded are listed as
    unavailable, never inferred."""
    from app.services import strategy_service as ss

    return ss.attributes(db)
