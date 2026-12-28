"""Message template library (contracts: api_contracts.md "Message templates")."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.campaigns.encoding import analyze
from app.core.db import get_db
from app.core.deps import require_action
from app.core.permissions import Action
from app.models.user import User
from app.services import template_service as ts
from app.services.audit import write_audit_log

router = APIRouter(prefix="/templates", tags=["templates"])
VIEW = [Depends(require_action(Action.CAMPAIGN_VIEW))]


class TemplateIn(BaseModel):
    name: str
    channel: str
    category: str | None = None
    product_code: str | None = None
    campaign_type: str | None = None
    language: str = "sw"
    body: str
    variables: dict[str, str] | None = None


class TemplatePatch(BaseModel):
    name: str | None = None
    category: str | None = None
    product_code: str | None = None
    campaign_type: str | None = None
    language: str | None = None
    body: str | None = None
    variables: dict[str, str] | None = None


class BodyIn(BaseModel):
    body: str


class PreviewIn(BaseModel):
    variables: dict[str, str] | None = None


class DuplicateIn(BaseModel):
    name: str | None = None


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("", dependencies=VIEW)
def list_templates(channel: str | None = None, language: str | None = None, q: str | None = None,
                   db: Session = Depends(get_db), status: str | None = None) -> list[dict]:  # noqa: A002
    return ts.list_templates(db, status=status, channel=channel, language=language, q=q)


@router.get("/variables", dependencies=VIEW)
def template_variables() -> list[dict]:
    return [{"name": k, **v} for k, v in ts.SYSTEM_VARIABLES.items()]


@router.post("/analyze", dependencies=VIEW)
def analyze_body(req: BodyIn) -> dict:
    return analyze(req.body)


@router.post("", status_code=201)
def create_template(req: TemplateIn, db: Session = Depends(get_db),
                    user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    try:
        tid = ts.create_template(db, req.model_dump(), user.id)
    except (ts.TemplateError, LookupError) as exc:
        db.rollback()
        raise _err(exc) from exc
    write_audit_log(db, actor_id=user.id, action="template.create", entity_type="template", entity_id=str(tid))
    db.commit()
    return ts.get_template(db, tid)


@router.get("/{template_id}", dependencies=VIEW)
def get_template(template_id: int, db: Session = Depends(get_db)) -> dict:
    try:
        return ts.get_template(db, template_id)
    except LookupError as exc:
        raise _err(exc) from exc


@router.put("/{template_id}")
def update_template(template_id: int, req: TemplatePatch, db: Session = Depends(get_db),
                    user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    try:
        new_version = ts.update_template(db, template_id, req.model_dump(exclude_unset=True), user.id)
    except (ts.TemplateError, LookupError) as exc:
        db.rollback()
        raise _err(exc) from exc
    write_audit_log(db, actor_id=user.id, action="template.update", entity_type="template",
                    entity_id=str(template_id), new_value={"new_version": new_version})
    db.commit()
    return ts.get_template(db, template_id)


@router.get("/{template_id}/versions", dependencies=VIEW)
def template_versions(template_id: int, db: Session = Depends(get_db)) -> list[dict]:
    return ts.versions(db, template_id)


@router.post("/{template_id}/approve")
def approve_template(template_id: int, db: Session = Depends(get_db),
                     user: User = Depends(require_action(Action.CAMPAIGN_APPROVE))) -> dict:
    try:
        ts.approve_template(db, template_id, user.id)
    except (ts.TemplateError, LookupError) as exc:
        db.rollback()
        raise _err(exc) from exc
    write_audit_log(db, actor_id=user.id, action="template.approve", entity_type="template",
                    entity_id=str(template_id))
    db.commit()
    return ts.get_template(db, template_id)


@router.post("/{template_id}/archive")
def archive_template(template_id: int, db: Session = Depends(get_db),
                     user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    try:
        ts.archive_template(db, template_id)
    except LookupError as exc:
        db.rollback()
        raise _err(exc) from exc
    write_audit_log(db, actor_id=user.id, action="template.archive", entity_type="template",
                    entity_id=str(template_id))
    db.commit()
    return ts.get_template(db, template_id)


@router.post("/{template_id}/duplicate", status_code=201)
def duplicate_template(template_id: int, req: DuplicateIn, db: Session = Depends(get_db),
                       user: User = Depends(require_action(Action.CAMPAIGN_CONFIGURE))) -> dict:
    try:
        tid = ts.duplicate_template(db, template_id, req.name, user.id)
    except (ts.TemplateError, LookupError) as exc:
        db.rollback()
        raise _err(exc) from exc
    write_audit_log(db, actor_id=user.id, action="template.duplicate", entity_type="template", entity_id=str(tid),
                    new_value={"from": template_id})
    db.commit()
    return ts.get_template(db, tid)


@router.post("/{template_id}/preview", dependencies=VIEW)
def preview_template(template_id: int, req: PreviewIn, db: Session = Depends(get_db)) -> dict:
    try:
        return ts.preview(db, template_id, req.variables)
    except LookupError as exc:
        raise _err(exc) from exc


@router.get("/{template_id}/usage", dependencies=VIEW)
def template_usage(template_id: int, db: Session = Depends(get_db)) -> dict:
    return ts.usage(db, template_id)
