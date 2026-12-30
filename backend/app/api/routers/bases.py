from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.bases import BaseVersion, CampaignBase
from app.services import audience_estimate, base_rotation

router = APIRouter(prefix="/bases", tags=["bases"])


class BaseOut(BaseModel):
    id: int
    name: str
    description: str | None
    is_active: bool

    model_config = {"from_attributes": True}


class BaseVersionOut(BaseModel):
    id: int
    base_id: int
    member_count: int | None
    is_current: bool
    committed_at: datetime | None

    model_config = {"from_attributes": True}


@router.get(
    "", response_model=list[BaseOut], dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))]
)
def list_bases(db: Session = Depends(get_db)) -> list[CampaignBase]:
    return db.query(CampaignBase).order_by(CampaignBase.name).all()


@router.get(
    "/{base_id}/versions",
    response_model=list[BaseVersionOut],
    dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))],
)
def list_base_versions(base_id: int, db: Session = Depends(get_db)) -> list[BaseVersion]:
    return (
        db.query(BaseVersion)
        .filter(BaseVersion.base_id == base_id)
        .order_by(BaseVersion.id.desc())
        .all()
    )


class BaseZoneOut(BaseModel):
    zone: str
    members: int


class BaseZonesOut(BaseModel):
    base_id: int
    base_version_id: int
    member_count: int | None
    zones: list[BaseZoneOut]
    unzoned_members: int


@router.get(
    "/{base_id}/zones",
    response_model=BaseZonesOut,
    dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))],
)
def base_zones(base_id: int, db: Session = Depends(get_db)) -> dict:
    """Zones the base's current version covers, with member counts: the
    campaign form offers zone quotas only for these."""
    try:
        return audience_estimate.base_zones(db, base_id)
    except audience_estimate.NoCurrentVersion as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.get("/rotation", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def bases_rotation(fresh: bool = False, db: Session = Depends(get_db)) -> dict:
    """Per base: completed rotations, current rotation progress, customers
    reserved by a running run, last use and a suggested next base."""
    return base_rotation.summary(db, use_cache=not fresh)


@router.get("/cooldown", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def bases_cooldown(fresh: bool = False) -> dict:
    """Per base: members in cooldown now and when they clear. Refreshed in
    the background every few minutes."""
    return base_rotation.cooldowns(fresh=fresh)


@router.get("/{base_id}/rotation-detail", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def base_rotation_detail(base_id: int, category: str = "GENERAL", db: Session = Depends(get_db)) -> dict:
    """Members already contacted through any base, and in cooldown now."""
    try:
        return base_rotation.detail(db, base_id, category=category.strip() or "GENERAL")
    except audience_estimate.NoCurrentVersion as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
