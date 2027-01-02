from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.campaigns import Campaign, CampaignRun
from app.models.user import User
from app.services.campaign_service import create_run_and_request_audience
from app.services.dispatch_service import pause_run as _pause_run
from app.services.dispatch_service import request_run_start
from app.services.dispatch_service import resume_run as _resume_run
from app.services.dispatch_service import stop_run as _stop_run

router = APIRouter(prefix="/campaign-runs", tags=["campaign-runs"])


class CampaignRunOut(BaseModel):
    id: int
    campaign_id: int
    run_date: date
    status: str
    status_reason: str | None = None
    started_at: datetime | None
    completed_at: datetime | None
    stats: dict | None = None

    model_config = {"from_attributes": True}


class CreateRunRequest(BaseModel):
    campaign_id: int
    run_date: date


@router.get(
    "", response_model=list[CampaignRunOut], dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))]
)
def list_runs(db: Session = Depends(get_db)) -> list[CampaignRun]:
    return db.query(CampaignRun).order_by(CampaignRun.run_date.desc()).limit(200).all()


@router.get("/upcoming", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def upcoming_runs(db: Session = Depends(get_db)) -> dict:
    """Scheduled campaigns with no run yet: when each will be prepared, or
    why the scheduler is not preparing it (approval, missed start, skip)."""
    from app.services import upcoming_runs as up

    out = up.upcoming(db)
    db.rollback()
    return out


@router.get(
    "/{run_id}", response_model=CampaignRunOut, dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))]
)
def get_run(run_id: int, db: Session = Depends(get_db)) -> CampaignRun:
    run = db.get(CampaignRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "campaign run not found")
    return run


@router.get("/{run_id}/progress", dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))])
def get_run_progress(run_id: int, db: Session = Depends(get_db)) -> dict:
    """Live preparation and sending progress: every step with its state and
    duration, the audience query running now, and an estimate of the
    audience build time from earlier large runs."""
    from app.services import run_progress

    out = run_progress.read(db, run_id)
    db.rollback()
    if out is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "campaign run not found")
    return out


@router.post("", response_model=CampaignRunOut, status_code=status.HTTP_201_CREATED)
def create_run(
    req: CreateRunRequest,
    db: Session = Depends(get_db),
    _: None = Depends(require_action(Action.CAMPAIGN_CONFIGURE)),
) -> CampaignRun:
    """Creates the campaign_run and writes the outbox event that triggers
    worker-audience to run the rotation engine - see
    app.services.campaign_service.create_run_and_request_audience. Poll
    GET /campaign-runs/{id} for status (PENDING -> AUDIENCE_GENERATING ->
    READY), then GET /audience/runs/{id}/members for the resulting rows.
    """
    campaign = db.get(Campaign, req.campaign_id)
    if campaign is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "campaign not found")
    existing = (
        db.query(CampaignRun)
        .filter(CampaignRun.campaign_id == req.campaign_id, CampaignRun.run_date == req.run_date)
        .first()
    )
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "a run already exists for this campaign and run_date")
    from sqlalchemy.exc import IntegrityError

    from app.services.campaign_service import CampaignNotRunnable

    try:
        return create_run_and_request_audience(db, req.campaign_id, req.run_date)
    except CampaignNotRunnable as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except IntegrityError as exc:  # concurrent request won the one-active-run index
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "another run of this campaign is still active") from exc


@router.post("/{run_id}/start")
def start_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_START_STOP)),
) -> dict:
    """Validates the run is READY/SCHEDULED and writes the outbox event
    that triggers worker-scheduler to materialize and publish this run's
    dispatch messages (app.services.dispatch_service.queue_run_messages) -
    the heavy lifting happens out-of-process, matching every other
    "trigger async work" endpoint in this API. Poll GET /campaign-runs/{id}
    for status (READY -> RUNNING)."""
    try:
        request_run_start(db, run_id, actor_id=current_user.id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return {"detail": "Run start requested; messages are being queued for dispatch."}


@router.post("/{run_id}/pause")
def pause_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_START_STOP)),
) -> dict:
    """RUNNING -> PAUSED. Dispatch workers check campaign_runs.status as
    part of their claim CAS (see app.services.dispatch_service.
    process_dispatch_message) - a still-QUEUED message for a paused run
    simply isn't claimed; in-flight SUBMITTING messages finish normally.
    No customer state is lost (requirements doc §29). RETRYING messages
    wait until the run resumes."""
    if not _pause_run(db, run_id, actor_id=current_user.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "run is not RUNNING")
    return {"detail": "Run paused."}


@router.post("/{run_id}/resume")
def resume_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_START_STOP)),
) -> dict:
    """PAUSED -> RUNNING; the dispatch feeder then releases every
    still-QUEUED message of this run again - continues from where it left
    off, never restarts. Refused (409) while the subscriber projection the
    campaign relies on is stale."""
    try:
        published = _resume_run(db, run_id, actor_id=current_user.id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    if published < 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "run is not PAUSED")
    return {"detail": f"Run resumed; {published} queued message(s) will continue sending."}


@router.post("/{run_id}/regenerate-audience")
def regenerate_audience(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE)),
) -> dict:
    """Retries audience generation for a run that FAILED before any message
    was created (e.g. refused because the subscriber projection was stale)."""
    from sqlalchemy import text

    from app.services.audit import write_audit_log
    from app.services.outbox import write_event

    ok = db.execute(
        text("""
            UPDATE campaign.campaign_runs SET status = 'PENDING', status_reason = NULL, updated_at = now()
            WHERE id = :id AND status = 'FAILED'
              AND NOT EXISTS (SELECT 1 FROM campaign.messages WHERE campaign_run_id = :id)
              AND NOT EXISTS (SELECT 1 FROM campaign.audience_snapshots WHERE campaign_run_id = :id)
        """),
        {"id": run_id},
    ).rowcount
    if not ok:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "only a FAILED run without audience/messages can be regenerated")
    write_event(db, aggregate_type="campaign_run", aggregate_id=str(run_id), event_type="audience.generate_requested",
                payload={"campaign_run_id": run_id}, kafka_topic="campaign.audience.events", kafka_key=str(run_id))
    write_audit_log(db, actor_id=current_user.id, action="campaign_run.regenerate_audience",
                    entity_type="campaign_run", entity_id=str(run_id))
    db.commit()
    return {"detail": "Audience regeneration requested."}


@router.post("/{run_id}/stop")
def stop_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_START_STOP)),
) -> dict:
    """READY/SCHEDULED/RUNNING/PAUSED -> CANCELLED (terminal). Every
    not-yet-submitted message (CREATED/QUEUED/RETRYING) is CANCELLED;
    in-flight SUBMITTING requests finish and record their real outcome.
    Rotation reservations of customers never contacted are released."""
    if not _stop_run(db, run_id, actor_id=current_user.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "run is not READY, SCHEDULED, RUNNING or PAUSED")
    return {"detail": "Run stopped."}
