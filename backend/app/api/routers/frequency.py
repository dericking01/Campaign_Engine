"""Global frequency protection: operational summary and per-customer
investigation (PII permission; every lookup is audited)."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action, role_can
from app.models.user import User
from app.services import frequency_service as freq
from app.services.audit import write_audit_log
from app.services.rbac import get_role_actions
from app.ingestion.normalizers import normalize_msisdn

router = APIRouter(prefix="/frequency", tags=["frequency"])


@router.get("/summary", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def frequency_summary(db: Session = Depends(get_db)) -> dict:
    out = freq.summary(db)
    db.rollback()
    return out


@router.get("/customers/{msisdn}")
def frequency_customer(msisdn: str, db: Session = Depends(get_db),
                       current_user: User = Depends(require_action(Action.CAMPAIGN_VIEW))) -> dict:
    if not role_can(get_role_actions(db, current_user.role), Action.PII_VIEW):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "customer lookup requires the customer:pii_view permission")
    number = normalize_msisdn(msisdn).msisdn
    if not number:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "not a valid Tanzanian MSISDN")
    out = freq.customer(db, number)
    write_audit_log(db, actor_id=current_user.id, action="frequency.customer_lookup", entity_type="customer",
                    entity_id=number[:5] + "****" + number[-3:])
    db.commit()
    return out
