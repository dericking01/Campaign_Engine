"""Campaign Intelligence analytics (contracts: api_contracts.md). Aggregates
only - no customer identifiers are ever returned. format=csv exports need
reports:export."""

import csv
import hashlib
import io
import json
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_current_user, require_action
from app.core.logging import get_logger
from app.core.permissions import Action, role_can
from app.redis.client import get_redis
from app.models.user import User
from app.services import intelligence_service as svc
from app.services.rbac import get_role_actions

router = APIRouter(prefix="/intelligence", tags=["intelligence"])
VIEW = [Depends(require_action(Action.REPORTS_VIEW))]
logger = get_logger()

# Analytics change only when the analytics worker refreshes them (every
# 5 min), but a large campaign's page reads its whole message history (about
# 4 s per statement for a 1M-message run). Results are cached per endpoint,
# arguments and filters for CACHE_TTL_SECONDS, so a page is at most one
# refresh interval older than the analytics it shows (meta.refreshed_at says
# when those were refreshed). Aggregates only: no customer identifiers.
CACHE_KEY = "campaign:intelligence:{}"
CACHE_TTL_SECONDS = 300


def filters(from_: date | None = Query(None, alias="from"), to: date | None = None, product_code: str | None = None,
            zone: str | None = None, campaign_id: int | None = None, channel: str | None = None,
            campaign_type: str | None = None, intent: str | None = None) -> svc.Filters:
    try:
        return svc.Filters(from_=from_, to=to, product_code=product_code, zone=zone, campaign_id=campaign_id,
                           channel=channel, campaign_type=campaign_type, intent=intent)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


def _maybe_csv(fmt: str | None, rows: list[dict], name: str, db: Session, user: User, data: dict):
    if fmt != "csv":
        return data
    if not role_can(get_role_actions(db, user.role), Action.REPORTS_EXPORT):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "exporting requires reports:export")
    from app.services.audit import write_audit_log

    write_audit_log(db, actor_id=user.id, action="intelligence.export", entity_type="report", entity_id=name,
                    new_value={"rows": len(rows)})
    db.commit()
    buf = io.StringIO()
    cols = list(rows[0].keys()) if rows else ["empty"]
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: (v if not isinstance(v, (dict, list)) else str(v)) for k, v in r.items()})
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


def _cache_key(fn, args: tuple) -> str | None:
    try:
        parts = [fn.__name__]
        for a in args:
            parts.append(a.params() if isinstance(a, svc.Filters) else a)
        raw = json.dumps(parts, default=str, sort_keys=True)
        return CACHE_KEY.format(hashlib.sha256(raw.encode()).hexdigest()[:32])
    except Exception as exc:  # noqa: BLE001 - no cache, still correct
        logger.warning("intelligence.cache_key_failed", error=type(exc).__name__)
        return None


def _call(fn, db: Session, *a):
    key = _cache_key(fn, a)
    if key:
        try:
            raw = get_redis().get(key)
            if raw:
                return json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("intelligence.cache_read_failed", error=type(exc).__name__)
    try:
        data = jsonable_encoder(fn(db, *a))
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    if key:
        try:
            get_redis().set(key, json.dumps(data), ex=CACHE_TTL_SECONDS)
        except Exception as exc:  # noqa: BLE001
            logger.warning("intelligence.cache_write_failed", error=type(exc).__name__)
    return data


@router.get("/overview", dependencies=VIEW)
def overview(f: svc.Filters = Depends(filters), format: str | None = None, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    data = _call(svc.overview, db, f)
    return _maybe_csv(format, data["metrics"], "intelligence_overview", db, user, data)


@router.get("/campaigns", dependencies=VIEW)
def campaigns(f: svc.Filters = Depends(filters), format: str | None = None, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    data = _call(svc.campaigns, db, f)
    return _maybe_csv(format, data["rows"], "intelligence_campaigns", db, user, data)


@router.get("/campaigns/{campaign_id}", dependencies=VIEW)
def campaign_detail(campaign_id: int, f: svc.Filters = Depends(filters), format: str | None = None,
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    data = _call(svc.campaign_detail, db, campaign_id, f)
    return _maybe_csv(format, data["runs"], f"intelligence_campaign_{campaign_id}", db, user, data)


@router.get("/messages", dependencies=VIEW)
def messages(group_by: str = "template", f: svc.Filters = Depends(filters), format: str | None = None,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    data = _call(svc.messages, db, f, group_by)
    return _maybe_csv(format, data["rows"], f"intelligence_messages_{group_by}", db, user, data)


@router.get("/experiments/{campaign_id}", dependencies=VIEW)
def experiment(campaign_id: int, format: str | None = None, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    data = _call(svc.experiment, db, campaign_id)
    return _maybe_csv(format, data["variants"], f"experiment_{campaign_id}", db, user, data)


CHURN_GROUPS = ("product", "type", "variant", "template", "zone", "day", "horizon")


@router.get("/churn", dependencies=VIEW)
def churn(group_by: str = "product", f: svc.Filters = Depends(filters), format: str | None = None,
          db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Post-campaign churn among contacted subscribers; format=csv exports one breakdown."""
    if group_by not in CHURN_GROUPS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"group_by must be one of {list(CHURN_GROUPS)}")
    data = _call(svc.churn, db, f)
    key = {"day": "by_day", "horizon": "horizons"}.get(group_by, f"by_{group_by}")
    return _maybe_csv(format, data[key], f"intelligence_churn_{group_by}", db, user, data)
