"""Message template library: immutable versions, approval, usage.

A template's content lives in message_template_versions (immutable, DB
trigger). Editing body/variables creates a new version and returns the
template to DRAFT; approval approves the current version. Campaign
variants bind a specific version id plus a body snapshot, so later edits
never change what a historical campaign sent."""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.campaigns.encoding import VARIABLE_RE, analyze, render

CHANNELS = ("SMS", "IVR", "DOCTOR")
LANGUAGES = ("sw", "en")
CAMPAIGN_TYPES = ("GENERAL", "SMART", "AB", "LIFECYCLE", "SERIES")
# Per-customer variables resolved at materialisation; everything else is a
# template variable whose value is its (operator-approved) fallback.
SYSTEM_VARIABLES = {
    "zone": {"description": "Customer's zone from the customer base (fallback if unknown)", "example": "LAKE"},
}
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
MAX_BODY = 1000


class TemplateError(ValueError):
    pass


def _validate(body: str | None, variables: dict | None) -> tuple[str, dict]:
    body = (body or "").strip()
    if not body:
        raise TemplateError("message body is required")
    if len(body) > MAX_BODY:
        raise TemplateError(f"message body exceeds {MAX_BODY} characters")
    variables = {k: str(v) for k, v in (variables or {}).items()}
    for k, v in variables.items():
        if not _NAME_RE.match(k):
            raise TemplateError(f"invalid variable name {k!r}")
        if not v.strip():
            raise TemplateError(f"variable {k!r} needs a fallback value")
    used = set(VARIABLE_RE.findall(body))
    missing = sorted(used - set(variables) - set(SYSTEM_VARIABLES))
    if missing:
        raise TemplateError(f"variables without a fallback value: {', '.join(missing)}")
    for k in used & set(SYSTEM_VARIABLES):
        if k not in variables:
            raise TemplateError(f"system variable {k!r} needs a fallback value")
    return body, variables


def _version_row(r) -> dict:
    a = analyze(r.body)
    return {"id": r.vid, "version": r.version, "body": r.body, "variables": r.variables or {}, "analysis": a,
            "created_at": r.v_created_at.isoformat() if r.v_created_at else None,
            "created_by_name": r.v_created_by_name, "approved_at": r.v_approved_at.isoformat() if r.v_approved_at
            else None}


_SELECT = """
    SELECT t.id, t.name, t.channel, t.category, t.product_code, t.campaign_type, t.language, t.status,
           t.created_at, t.updated_at, t.approved_at, ua.full_name AS approved_by_name,
           v.id AS vid, v.version, v.body, v.variables, v.created_at AS v_created_at, v.approved_at AS v_approved_at,
           uc.full_name AS v_created_by_name,
           (SELECT count(DISTINCT cv.campaign_id) FROM campaign.campaign_variants cv
            JOIN campaign.message_template_versions tv ON tv.id = cv.template_version_id
            WHERE tv.template_id = t.id) AS usage_count
    FROM campaign.message_templates t
    JOIN campaign.message_template_versions v ON v.id = t.current_version_id
    LEFT JOIN campaign.users ua ON ua.id = t.approved_by
    LEFT JOIN campaign.users uc ON uc.id = v.created_by
"""


def _row(r) -> dict:
    return {"id": r.id, "name": r.name, "channel": r.channel, "category": r.category, "product_code": r.product_code,
            "campaign_type": r.campaign_type, "language": r.language, "status": r.status,
            "current_version": _version_row(r), "usage_count": r.usage_count,
            "created_at": r.created_at.isoformat(), "updated_at": r.updated_at.isoformat(),
            "approved_at": r.approved_at.isoformat() if r.approved_at else None,
            "approved_by_name": r.approved_by_name}


def list_templates(db: Session, *, status: str | None = None, channel: str | None = None,
                   language: str | None = None, q: str | None = None) -> list[dict]:
    rows = db.execute(text(_SELECT + """
        WHERE (CAST(:st AS text) IS NULL OR t.status = :st) AND (CAST(:ch AS text) IS NULL OR t.channel = :ch)
          AND (CAST(:lang AS text) IS NULL OR t.language = :lang)
          AND (CAST(:q AS text) IS NULL OR t.name ILIKE '%' || :q || '%' OR v.body ILIKE '%' || :q || '%')
        ORDER BY t.updated_at DESC LIMIT 1000
    """), {"st": status, "ch": channel, "lang": language, "q": q}).all()
    return [_row(r) for r in rows]


def get_template(db: Session, template_id: int) -> dict:
    r = db.execute(text(_SELECT + " WHERE t.id = :id"), {"id": template_id}).first()
    if r is None:
        raise LookupError("template not found")
    return _row(r)


def _check_meta(channel=None, language=None, campaign_type=None):
    if channel is not None and channel not in CHANNELS:
        raise TemplateError(f"channel must be one of {CHANNELS}")
    if language is not None and language not in LANGUAGES:
        raise TemplateError(f"language must be one of {LANGUAGES}")
    if campaign_type is not None and campaign_type not in CAMPAIGN_TYPES:
        raise TemplateError(f"campaign_type must be one of {CAMPAIGN_TYPES}")


def _new_version(db: Session, template_id: int, body: str, variables: dict, actor_id: int | None) -> int:
    import json

    a = analyze(body)
    return db.execute(text("""
        INSERT INTO campaign.message_template_versions
            (template_id, version, body, variables, encoding, characters, segments, created_by)
        VALUES (:t, COALESCE((SELECT max(version) FROM campaign.message_template_versions WHERE template_id = :t), 0) + 1,
                :b, CAST(:v AS jsonb), :enc, :chars, :seg, :u)
        RETURNING id
    """), {"t": template_id, "b": body, "v": json.dumps(variables), "enc": a["encoding"], "chars": a["characters"],
           "seg": a["segments"], "u": actor_id}).scalar()


def create_template(db: Session, data: dict, actor_id: int | None) -> int:
    name = (data.get("name") or "").strip()
    if not name:
        raise TemplateError("name is required")
    _check_meta(data.get("channel"), data.get("language", "sw"), data.get("campaign_type"))
    if data.get("channel") is None:
        raise TemplateError("channel is required")
    body, variables = _validate(data.get("body"), data.get("variables"))
    tid = db.execute(text("""
        INSERT INTO campaign.message_templates (name, channel, category, product_code, campaign_type, language,
                                                created_by)
        VALUES (:n, :ch, :cat, :p, :ct, :lang, :u) RETURNING id
    """), {"n": name, "ch": data["channel"], "cat": data.get("category"), "p": data.get("product_code"),
           "ct": data.get("campaign_type"), "lang": data.get("language") or "sw", "u": actor_id}).scalar()
    vid = _new_version(db, tid, body, variables, actor_id)
    db.execute(text("UPDATE campaign.message_templates SET current_version_id = :v WHERE id = :t"),
               {"v": vid, "t": tid})
    return tid


def update_template(db: Session, template_id: int, data: dict, actor_id: int | None) -> bool:
    """Returns True if a new content version was created."""
    cur = db.execute(text("""SELECT t.status, v.body, v.variables FROM campaign.message_templates t
                             JOIN campaign.message_template_versions v ON v.id = t.current_version_id
                             WHERE t.id = :id FOR UPDATE OF t"""), {"id": template_id}).first()
    if cur is None:
        raise LookupError("template not found")
    if cur.status == "ARCHIVED":
        raise TemplateError("archived templates cannot be edited - duplicate it instead")
    _check_meta(data.get("channel"), data.get("language"), data.get("campaign_type"))
    meta = {k: data[k] for k in ("name", "category", "product_code", "campaign_type", "language") if k in data}
    if "name" in meta and not (meta["name"] or "").strip():
        raise TemplateError("name is required")
    if meta:
        sets = ", ".join(f"{k} = :{k}" for k in meta)
        db.execute(text(f"UPDATE campaign.message_templates SET {sets}, updated_at = now() WHERE id = :id"),
                   {**meta, "id": template_id})
    new_body = data.get("body", cur.body)
    new_vars = data.get("variables", cur.variables or {})
    if "body" in data or "variables" in data:
        body, variables = _validate(new_body, new_vars)
        if body != cur.body or variables != (cur.variables or {}):
            vid = _new_version(db, template_id, body, variables, actor_id)
            db.execute(text("""UPDATE campaign.message_templates SET current_version_id = :v, status = 'DRAFT',
                                   approved_at = NULL, approved_by = NULL, updated_at = now() WHERE id = :t"""),
                       {"v": vid, "t": template_id})
            return True
    return False


def approve_template(db: Session, template_id: int, actor_id: int) -> None:
    n = db.execute(text("""UPDATE campaign.message_templates SET status = 'APPROVED', approved_by = :u,
                               approved_at = now(), updated_at = now()
                           WHERE id = :t AND status <> 'ARCHIVED'"""), {"t": template_id, "u": actor_id}).rowcount
    if not n:
        raise TemplateError("template not found or archived")
    db.execute(text("""UPDATE campaign.message_template_versions SET approved_at = COALESCE(approved_at, now()),
                           approved_by = COALESCE(approved_by, :u)
                       WHERE id = (SELECT current_version_id FROM campaign.message_templates WHERE id = :t)"""),
               {"t": template_id, "u": actor_id})


def archive_template(db: Session, template_id: int) -> None:
    n = db.execute(text("""UPDATE campaign.message_templates SET status = 'ARCHIVED', archived_at = now(),
                               updated_at = now() WHERE id = :t"""), {"t": template_id}).rowcount
    if not n:
        raise LookupError("template not found")


def duplicate_template(db: Session, template_id: int, name: str | None, actor_id: int | None) -> int:
    t = get_template(db, template_id)
    return create_template(db, {"name": name or f"{t['name']} (copy)", "channel": t["channel"],
                                "category": t["category"], "product_code": t["product_code"],
                                "campaign_type": t["campaign_type"], "language": t["language"],
                                "body": t["current_version"]["body"],
                                "variables": t["current_version"]["variables"]}, actor_id)


def versions(db: Session, template_id: int) -> list[dict]:
    rows = db.execute(text("""
        SELECT v.id AS vid, v.version, v.body, v.variables, v.created_at AS v_created_at,
               v.approved_at AS v_approved_at, u.full_name AS v_created_by_name
        FROM campaign.message_template_versions v LEFT JOIN campaign.users u ON u.id = v.created_by
        WHERE v.template_id = :t ORDER BY v.version DESC
    """), {"t": template_id}).all()
    return [_version_row(r) for r in rows]


def preview(db: Session, template_id: int, values: dict | None) -> dict:
    t = get_template(db, template_id)
    v = t["current_version"]
    merged = {**v["variables"], **{k: str(x) for k, x in (values or {}).items() if k in v["variables"]}}
    out = render(v["body"], merged)
    return {"text": out, "analysis": analyze(out)}


def resolve_static(body: str, variables: dict) -> str:
    """Resolves every template variable except per-customer system variables
    (left as {{zone}} for materialisation)."""
    out = render(body, {k: v for k, v in (variables or {}).items() if k not in SYSTEM_VARIABLES})
    for name in SYSTEM_VARIABLES:  # canonical placeholder for the materialisation replace()
        out = re.sub(r"\{\{\s*" + name + r"\s*\}\}", "{{" + name + "}}", out)
    return out


def usage(db: Session, template_id: int) -> dict:
    camps = db.execute(text("""
        SELECT cv.campaign_id, c.name AS campaign_name, cv.variant_key, tv.version AS template_version
        FROM campaign.campaign_variants cv
        JOIN campaign.message_template_versions tv ON tv.id = cv.template_version_id
        JOIN campaign.campaigns c ON c.id = cv.campaign_id
        WHERE tv.template_id = :t ORDER BY cv.campaign_id, cv.variant_key
    """), {"t": template_id}).mappings().all()
    stats = db.execute(text("""
        SELECT count(DISTINCT m.campaign_run_id) AS runs, count(*) FILTER (WHERE m.status = 'SENT') AS contacted
        FROM campaign.messages m
        WHERE m.template_version_id IN (SELECT id FROM campaign.message_template_versions WHERE template_id = :t)
    """), {"t": template_id}).one()
    return {"campaigns": [dict(r) for r in camps], "runs": stats.runs, "contacted": stats.contacted}
