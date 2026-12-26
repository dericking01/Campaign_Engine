from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.user import User

router = APIRouter(prefix="/dnd", tags=["dnd"])


class DndListOut(BaseModel):
    id: int
    name: str
    version: int
    is_active: bool
    record_count: int

    model_config = {"from_attributes": True}


@router.get(
    "/lists", response_model=list[DndListOut], dependencies=[Depends(require_action(Action.CAMPAIGN_VIEW))]
)
def list_dnd_lists(db: Session = Depends(get_db)) -> list[DndListOut]:
    # DND lists are created exclusively via the import pipeline
    # (POST /imports/upload or /imports/drop-path/create with
    # import_kind=DND, then approve with dnd_list_name) - there is no
    # separate "create an empty list" endpoint, mirroring how bases are
    # only ever created by committing an import.
    rows = db.execute(
        text("""
            SELECT l.id, l.name, l.version, l.is_active, count(r.id) AS record_count
            FROM campaign.dnd_lists l
            LEFT JOIN campaign.dnd_records r ON r.dnd_list_id = l.id
            GROUP BY l.id
            ORDER BY l.name, l.version DESC
        """)
    ).mappings().all()
    return [DndListOut(**row) for row in rows]


class DndToggle(BaseModel):
    reason: str
    deactivate_other_versions: bool = False


def _set_list_active(db: Session, list_id: int, active: bool) -> None:
    db.execute(text("UPDATE campaign.dnd_lists SET is_active = :a, updated_at = now(), "
                    "effective_from = CASE WHEN :a THEN now() ELSE effective_from END, "
                    "effective_to = CASE WHEN :a THEN NULL ELSE now() END WHERE id = :id"),
               {"a": active, "id": list_id})
    # dnd_records.is_active is what dispatch eligibility reads (partial index).
    db.execute(text("UPDATE campaign.dnd_records SET is_active = :a WHERE dnd_list_id = :id AND is_active <> :a"),
               {"a": active, "id": list_id})


@router.post("/lists/{list_id}/{action}")
def toggle_dnd_list(list_id: int, action: str, req: DndToggle, db: Session = Depends(get_db),
                    current_user: User = Depends(require_action(Action.DND_MANAGE))) -> dict:
    """activate | deactivate a DND list version. Records of every active
    list suppress a customer on every campaign. activate with
    deactivate_other_versions=true makes this version the only active one
    of its name (a replacement list). Deactivation requires a reason and
    is audited - it makes previously suppressed customers contactable."""
    from fastapi import HTTPException, status

    from app.services.audit import write_audit_log

    if action not in ("activate", "deactivate"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown action")
    if len(req.reason.strip()) < 5:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "a reason is required")
    row = db.execute(text("SELECT id, name, version, is_active FROM campaign.dnd_lists WHERE id = :id FOR UPDATE"),
                     {"id": list_id}).mappings().first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "DND list not found")
    others: list[int] = []
    if action == "activate":
        _set_list_active(db, list_id, True)
        if req.deactivate_other_versions:
            others = db.execute(text("SELECT id FROM campaign.dnd_lists WHERE name = :n AND id <> :id AND is_active"),
                                {"n": row["name"], "id": list_id}).scalars().all()
            for o in others:
                _set_list_active(db, o, False)
    else:
        _set_list_active(db, list_id, False)
    write_audit_log(db, actor_id=current_user.id, action=f"dnd_list.{action}", entity_type="dnd_list",
                    entity_id=str(list_id), old_value={"is_active": row["is_active"]},
                    new_value={"is_active": action == "activate", "deactivated_versions": others},
                    reason=req.reason.strip())
    db.commit()
    return {"id": list_id, "is_active": action == "activate", "deactivated_versions": others}
