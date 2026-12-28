from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.user import User
from app.services.audit import write_audit_log

router = APIRouter(prefix="/messages", tags=["messages"])

# Phase 4: only DEAD (every attempt definitively rejected) is retriable in
# one click. FAILED_UNCONFIRMED (the gateway may have accepted it) goes
# through POST /messages/runs/{run_id}/{message_id}/reconcile instead -
# never a blind retry.
MANUALLY_RETRIABLE_STATUSES = ("DEAD",)
RECONCILE_DECISIONS = ("GATEWAY_CONFIRMED_SENT", "GATEWAY_CONFIRMED_NOT_SENT", "UNRESOLVABLE")


def _can_view_pii(db: Session, user: User) -> bool:
    from app.core.permissions import role_can
    from app.services.rbac import get_role_actions

    return role_can(get_role_actions(db, user.role), Action.PII_VIEW)


def _msisdn(value: str, pii: bool) -> str:
    from app.core.redaction import mask_msisdn

    return value if pii else (mask_msisdn(value) or "")


class MessageOut(BaseModel):
    id: int
    customer_msisdn: str
    channel: str
    status: str
    attempt_count: int
    next_attempt_at: datetime | None


class MessagesPage(BaseModel):
    items: list[MessageOut]
    total: int
    limit: int
    offset: int


@router.get("/runs/{run_id}", response_model=MessagesPage)
def list_messages(
    run_id: int, status_filter: str | None = None, limit: int = 100, offset: int = 0, db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_VIEW)),
) -> dict:
    """Server-side paginated/filterable by status - never rendering
    millions of message rows client-side (requirements doc §25 UI note).
    MSISDNs are masked unless the role has customer:pii_view."""
    pii = _can_view_pii(db, current_user)
    limit = min(limit, 1000)
    params: dict = {"run_id": run_id, "limit": limit, "offset": offset}
    where = "campaign_run_id = :run_id"
    if status_filter:
        where += " AND status = :status_filter"
        params["status_filter"] = status_filter

    total = db.execute(text(f"SELECT count(*) FROM campaign.messages WHERE {where}"), params).scalar_one()
    rows = db.execute(
        text(f"""
            SELECT id, customer_msisdn, channel, status, attempt_count, next_attempt_at
            FROM campaign.messages
            WHERE {where}
            ORDER BY id
            LIMIT :limit OFFSET :offset
        """),
        params,
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "customer_msisdn": _msisdn(r.customer_msisdn, pii),
                "channel": r.channel,
                "status": r.status,
                "attempt_count": r.attempt_count,
                "next_attempt_at": r.next_attempt_at,
            }
            for r in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get(
    "/runs/{run_id}/summary",
    dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))],
)
def message_status_summary(run_id: int, db: Session = Depends(get_db)) -> dict:
    """Grouped counts by status - a single aggregate query, not a
    paginated row fetch, so this stays cheap on a run with millions of
    messages (the Execution Monitor polls this every few seconds)."""
    rows = db.execute(
        text("SELECT status, count(*) FROM campaign.messages WHERE campaign_run_id = :id GROUP BY status"),
        {"id": run_id},
    ).all()
    return {"counts": {r.status: r.count for r in rows}}


@router.post("/{message_id}/retry")
def retry_message(
    message_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_action(Action.CAMPAIGN_START_STOP)),
) -> dict:
    """Manual retry of a DEAD message (definitively rejected), after a fresh
    eligibility check (run running, DND, subscription, cooldown); the
    dispatcher re-checks eligibility again before submitting.
    Sets next_attempt_at to now so worker-retry-scheduler picks it up on
    its next poll (no direct Kafka publish here - keeps this endpoint as
    just a DB state change, consistent with "retry is DB-driven")."""
    _assert_resend_eligible(db, message_id, allowed=MANUALLY_RETRIABLE_STATUSES)
    result = db.execute(
        text("""
            UPDATE campaign.messages SET status = 'RETRYING', next_attempt_at = :now, updated_at = now()
            WHERE id = :id AND status = ANY(:statuses)
        """),
        {"id": message_id, "now": datetime.now(timezone.utc), "statuses": list(MANUALLY_RETRIABLE_STATUSES)},
    )
    if result.rowcount == 0:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"message {message_id} is not in a manually-retriable state"
        )
    write_audit_log(
        db, actor_id=current_user.id, action="message.manual_retry", entity_type="message", entity_id=str(message_id)
    )
    db.commit()
    return {"detail": f"Message {message_id} queued for retry."}


def _assert_resend_eligible(db: Session, message_id: int, *, allowed: tuple[str, ...]) -> dict:
    from app.services import eligibility_service as elig

    row = db.execute(text("SELECT id, campaign_run_id, status FROM campaign.messages WHERE id = :id"),
                     {"id": message_id}).mappings().first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "message not found")
    if row["status"] not in allowed:
        raise HTTPException(status.HTTP_409_CONFLICT, f"message is {row['status']}, not {'/'.join(allowed)}")
    [cand] = elig.load_dispatch_candidates(db, row["campaign_run_id"], [message_id]) or [None]
    if cand is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "message not found")
    if cand.run_status != "RUNNING":
        raise HTTPException(status.HTTP_409_CONFLICT, f"run is {cand.run_status} - a resend needs a RUNNING run")
    if cand.reason:
        raise HTTPException(status.HTTP_409_CONFLICT, f"customer is no longer eligible: {cand.reason}")
    stale = elig.projection_freshness(db, list(cand.product_exclusion_codes))
    if stale:
        raise HTTPException(status.HTTP_409_CONFLICT, str(elig.ProjectionStale(stale)))
    return dict(row)


@router.get("/runs/{run_id}/unconfirmed")
def list_unconfirmed(run_id: int, limit: int = 200, offset: int = 0, db: Session = Depends(get_db),
                     current_user: User = Depends(require_action(Action.MESSAGE_RECONCILE))) -> dict:
    """The FAILED_UNCONFIRMED review queue with the evidence needed to
    reconcile each message against gateway records: every attempt (time,
    claim, error, gateway response) and any earlier decision."""
    pii = _can_view_pii(db, current_user)
    rows = db.execute(text("""
        SELECT m.id, m.customer_msisdn, m.channel, m.attempt_count, m.updated_at,
               rc.decision, rc.reason, rc.created_at AS reconciled_at,
               COALESCE((SELECT json_agg(json_build_object(
                   'attempt_number', a.attempt_number, 'attempted_at', a.attempted_at, 'outcome', a.outcome,
                   'kannel_port', a.kannel_port, 'http_status', a.http_status,
                   'gateway_response', LEFT(a.kannel_response_body, 300))
                   ORDER BY a.attempt_number)
                FROM campaign.message_attempts a
                WHERE a.campaign_run_id = m.campaign_run_id AND a.message_id = m.id), '[]') AS attempts
        FROM campaign.messages m
        LEFT JOIN campaign.message_reconciliations rc
               ON rc.message_id = m.id AND rc.campaign_run_id = m.campaign_run_id
        WHERE m.campaign_run_id = :r AND (m.status = 'FAILED_UNCONFIRMED' OR rc.id IS NOT NULL)
        ORDER BY m.id LIMIT :n OFFSET :o
    """), {"r": run_id, "n": min(limit, 1000), "o": offset}).mappings().all()
    total = db.execute(text("SELECT count(*) FROM campaign.messages WHERE campaign_run_id = :r "
                            "AND status = 'FAILED_UNCONFIRMED'"), {"r": run_id}).scalar()
    items = [{**dict(r), "customer_msisdn": _msisdn(r["customer_msisdn"], pii)} for r in rows]
    return {"items": items, "unreconciled_total": total}


class ReconcileRequest(BaseModel):
    decision: str
    evidence: str
    reason: str
    resend: bool = False
    confirm: str | None = None  # must be "RESEND" when resend=true


@router.post("/runs/{run_id}/{message_id}/reconcile")
def reconcile_message(run_id: int, message_id: int, req: ReconcileRequest, db: Session = Depends(get_db),
                      current_user: User = Depends(require_action(Action.MESSAGE_RECONCILE))) -> dict:
    """Explicit FAILED_UNCONFIRMED reconciliation (one decision per message,
    recorded with evidence, reason and actor):

    GATEWAY_CONFIRMED_SENT      gateway records show acceptance -> SENT
    GATEWAY_CONFIRMED_NOT_SENT  gateway records show it was never accepted;
                                stays FAILED_UNCONFIRMED unless resend=true
                                with confirm="RESEND", which re-queues it
                                after a fresh eligibility check
    UNRESOLVABLE                no evidence either way; never resent
    """
    if req.decision not in RECONCILE_DECISIONS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"decision must be one of {RECONCILE_DECISIONS}")
    if len(req.evidence.strip()) < 10 or len(req.reason.strip()) < 10:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "evidence and reason (at least 10 characters) are required")
    if req.resend and (req.decision != "GATEWAY_CONFIRMED_NOT_SENT" or req.confirm != "RESEND"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            'a resend needs decision GATEWAY_CONFIRMED_NOT_SENT and confirm="RESEND"')
    msg = db.execute(text("SELECT id, status FROM campaign.messages WHERE id = :m AND campaign_run_id = :r "
                          "FOR UPDATE"), {"m": message_id, "r": run_id}).mappings().first()
    if msg is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "message not found")
    if msg["status"] != "FAILED_UNCONFIRMED":
        raise HTTPException(status.HTTP_409_CONFLICT, f"message is {msg['status']}, not FAILED_UNCONFIRMED")
    if db.execute(text("SELECT 1 FROM campaign.message_reconciliations WHERE message_id = :m AND campaign_run_id = :r"),
                  {"m": message_id, "r": run_id}).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "message already reconciled")
    if req.resend:
        _assert_resend_eligible(db, message_id, allowed=("FAILED_UNCONFIRMED",))
    new_status = {"GATEWAY_CONFIRMED_SENT": "SENT"}.get(req.decision, "FAILED_UNCONFIRMED")
    if req.resend:
        new_status = "RETRYING"
    db.execute(text("""
        INSERT INTO campaign.message_reconciliations
            (message_id, campaign_run_id, decision, evidence, reason, resend_requested, actor_id)
        VALUES (:m, :r, :d, :e, :why, :rs, :a)
    """), {"m": message_id, "r": run_id, "d": req.decision, "e": req.evidence.strip(), "why": req.reason.strip(),
           "rs": req.resend, "a": current_user.id})
    if new_status != "FAILED_UNCONFIRMED":
        db.execute(text("UPDATE campaign.messages SET status = :s, next_attempt_at = CASE WHEN :s = 'RETRYING' "
                        "THEN now() ELSE next_attempt_at END, updated_at = now() "
                        "WHERE id = :m AND campaign_run_id = :r AND status = 'FAILED_UNCONFIRMED'"),
                   {"s": new_status, "m": message_id, "r": run_id})
    # Frequency ledger follows the evidence: confirmed acceptance is a contact;
    # confirmed non-acceptance releases the conservative hold (a resend then
    # needs a fresh reservation); UNRESOLVABLE keeps it counted.
    from app.services import frequency_service as freq
    if req.decision == "GATEWAY_CONFIRMED_SENT":
        freq.set_state_for_message(db, run_id, message_id, "CONTACTED", only_from=("AMBIGUOUS",))
    elif req.decision == "GATEWAY_CONFIRMED_NOT_SENT":
        freq.set_state_for_message(db, run_id, message_id, "RELEASED", only_from=("AMBIGUOUS",))
    write_audit_log(db, actor_id=current_user.id, action="message.reconcile", entity_type="message",
                    entity_id=f"{run_id}:{message_id}", new_value={"decision": req.decision, "resend": req.resend,
                                                                   "status": new_status},
                    reason=req.reason.strip())
    db.commit()
    return {"message_id": message_id, "decision": req.decision, "status": new_status}
