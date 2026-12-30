from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.user import User
from app.services.audit import write_audit_log
from app.services.subscription_service import UnknownProduct, sync_status, sync_subscriptions

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


class SyncRequest(BaseModel):
    product_code: str = "AFYACALL_SUBSCRIBER"


class SyncResult(BaseModel):
    product_code: str
    upserted: int
    unsubscribed: int
    subscribed: int
    duration_ms: int


class SyncStatusOut(BaseModel):
    product_code: str
    label: str
    plan_code_pattern: str | None
    last_success_at: datetime | None
    last_attempt_at: datetime | None
    last_error: str | None
    last_duration_ms: int | None
    subscribed_count: int | None
    age_seconds: float | None


@router.get("/status", response_model=list[SyncStatusOut],
            dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def status_(db: Session = Depends(get_db)) -> list[dict]:
    """Projection freshness per product (eligibility fails closed when stale)."""
    return sync_status(db)


@router.post("/sync", response_model=SyncResult)
def sync(
    req: SyncRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.SYSTEM_CONFIGURE)),
) -> dict:
    """Runs synchronously: one set-based transaction inside Postgres (seconds
    even for 2M+ source rows). Atomic - on failure the previous projection is
    kept and the failure is recorded in subscription_sync_status.
    product_code must be a configured product (customer_products with a
    plan_code_pattern): AFYACALL_SUBSCRIBER (any plan, the default exclusion)
    or the per-product AFYACALL_IVR / AFYACALL_SMS_TIPS / AFYACALL_DOCTOR.
    """
    try:
        result = sync_subscriptions(db, req.product_code)
    except UnknownProduct as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    write_audit_log(
        db,
        actor_id=current_user.id,
        action="subscription.sync",
        entity_type="customer_product",
        entity_id=req.product_code,
        new_value=result,
    )
    db.commit()
    return result
