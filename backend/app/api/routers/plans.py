"""Campaign planner (contracts: api_contracts.md "Planner")."""

import datetime as dt
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.user import User
from app.services import plan_service as ps
from app.services.audit import write_audit_log

router = APIRouter(tags=["planner"])
VIEW = [Depends(require_action(Action.CAMPAIGN_VIEW))]


class PlanIn(BaseModel):
    name: str
    description: str | None = None
    start_date: date
    end_date: date | None = None
    recurrence: str = "WEEKLY"


class PlanPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    recurrence: str | None = None


class EntryIn(BaseModel):
    campaign_id: int | None = None
    day_of_week: int | None = None
    day_of_month: int | None = None
    date: dt.date | None = None
    window_start: str | None = None
    window_end: str | None = None
    priority: int | None = None
    daily_target: int | None = None
    carry_over: str | None = None


class DuplicateIn(BaseModel):
    name: str | None = None
    start_date: date | None = None


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ps.PlanConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ps.PlanError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


def _audit(db, user, action, plan_id, value=None):
    write_audit_log(db, actor_id=user.id, action=action, entity_type="plan", entity_id=str(plan_id),
                    new_value=value)


@router.get("/plans", dependencies=VIEW)
def list_plans(db: Session = Depends(get_db)) -> list[dict]:
    return ps.list_plans(db)


@router.post("/plans", status_code=201)
def create_plan(req: PlanIn, db: Session = Depends(get_db),
                user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    pid = _call(ps.create_plan, db, req.model_dump(), user.id)
    _audit(db, user, "plan.create", pid, req.model_dump(mode="json"))
    db.commit()
    return ps.plan_out(db, pid)


@router.get("/plans/{plan_id}", dependencies=VIEW)
def get_plan(plan_id: int, db: Session = Depends(get_db)) -> dict:
    return _call(ps.get_plan, db, plan_id)


@router.put("/plans/{plan_id}")
def update_plan(plan_id: int, req: PlanPatch, db: Session = Depends(get_db),
                user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    _call(ps.update_plan, db, plan_id, req.model_dump(exclude_unset=True))
    _audit(db, user, "plan.update", plan_id, req.model_dump(mode="json", exclude_unset=True))
    db.commit()
    return ps.plan_out(db, plan_id)


@router.post("/plans/{plan_id}/entries", status_code=201)
def add_entry(plan_id: int, req: EntryIn, db: Session = Depends(get_db),
              user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    out = _call(ps.add_entry, db, plan_id, req.model_dump(), user.id)
    _audit(db, user, "plan.entry_add", plan_id, out)
    db.commit()
    return out


@router.put("/plans/{plan_id}/entries/{entry_id}")
def update_entry(plan_id: int, entry_id: int, req: EntryIn, db: Session = Depends(get_db),
                 user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    out = _call(ps.update_entry, db, plan_id, entry_id, req.model_dump(exclude_unset=True))
    _audit(db, user, "plan.entry_update", plan_id, out)
    db.commit()
    return out


@router.delete("/plans/{plan_id}/entries/{entry_id}")
def delete_entry(plan_id: int, entry_id: int, db: Session = Depends(get_db),
                 user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    _call(ps.delete_entry, db, plan_id, entry_id)
    _audit(db, user, "plan.entry_delete", plan_id, {"entry_id": entry_id})
    db.commit()
    return {"ok": True}


@router.post("/plans/{plan_id}/approve")
def approve_plan(plan_id: int, db: Session = Depends(get_db),
                 user: User = Depends(require_action(Action.CAMPAIGN_APPROVE))) -> dict:
    """One approval: approves each entry campaign's current configuration,
    authorises it for automation and binds the plan by hash."""
    from app.api.routers.campaigns import _assert_content_ready
    from app.campaigns.content import validate_messages

    _call(ps.approve_plan, db, plan_id, user, lambda d, c: _assert_content_ready(d, c, validate_messages))
    out = ps.plan_out(db, plan_id)
    _audit(db, user, "plan.approve", plan_id, {"approval": out["approval"]})
    db.commit()
    return out


@router.post("/plans/{plan_id}/{action}")
def plan_action(plan_id: int, action: str, db: Session = Depends(get_db),
                user: User = Depends(require_action(Action.CAMPAIGN_START_STOP))) -> dict:
    fn = {"pause": ps.pause_plan, "resume": ps.resume_plan, "cancel": ps.cancel_plan}.get(action)
    if fn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown plan action")
    _call(fn, db, plan_id, user.id)
    _audit(db, user, f"plan.{action}", plan_id)
    db.commit()
    return ps.plan_out(db, plan_id)


@router.post("/plans/{plan_id}/duplicate", status_code=201)
def duplicate_plan(plan_id: int, req: DuplicateIn, db: Session = Depends(get_db),
                   user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    pid = _call(ps.duplicate_plan, db, plan_id, req.name, req.start_date, user.id)
    _audit(db, user, "plan.duplicate", pid, {"from_plan": plan_id})
    db.commit()
    return ps.plan_out(db, pid)


@router.get("/plans/{plan_id}/executions", dependencies=VIEW)
def plan_executions(plan_id: int, from_: date | None = Query(None, alias="from"), to: date | None = None,
                    db: Session = Depends(get_db)) -> list[dict]:
    _call(ps.plan_out, db, plan_id)
    a, b = _range(from_, to)
    return _call(ps.calendar, db, a, b, plan_id=plan_id)["occurrences"]


@router.get("/planner/calendar", dependencies=VIEW)
def planner_calendar(from_: date | None = Query(None, alias="from"), to: date | None = None, db: Session = Depends(get_db)) -> dict:
    a, b = _range(from_, to)
    return _call(ps.calendar, db, a, b)


def _range(a: date | None, b: date | None) -> tuple[date, date]:
    from datetime import datetime, timedelta

    from app.services.campaign_hours import TZ

    a = a or datetime.now(TZ).date()
    return a, b or a + timedelta(days=13)
