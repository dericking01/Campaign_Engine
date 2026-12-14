"""Zone configuration (Phase 2 §13): zones are the territory values of a
base, configured in campaign.zone_configs and referenced by
campaign_zone_allocations.zone_code. Codes are immutable once created
(allocations reference them); labels, parents and active flags can change,
except that a zone used by a campaign with an unfinished run cannot be
deactivated - that would silently change what an in-flight run selects.
"""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.orm import Session

ZONE_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_]{1,31}$")
ACTIVE_RUN_STATUSES = ("PENDING", "AUDIENCE_GENERATING", "READY", "SCHEDULED", "RUNNING", "PAUSED")


class ZoneError(ValueError):
    def __init__(self, message: str, *, conflict: bool = False):
        self.conflict = conflict
        super().__init__(message)


def normalise_code(raw: str) -> str:
    code = (raw or "").strip().upper().replace(" ", "_").replace("-", "_")
    if not ZONE_CODE_RE.match(code):
        raise ZoneError(
            "zone code must be 2-32 characters: A-Z, 0-9 and _ (starting with a letter or digit)"
        )
    return code


def validate_label(raw: str) -> str:
    label = (raw or "").strip()
    if not 1 <= len(label) <= 80:
        raise ZoneError("zone label must be 1-80 characters")
    return label


def validate_parent(db: Session, zone_id: int | None, parent_zone_id: int | None) -> None:
    if parent_zone_id is None:
        return
    if zone_id is not None and parent_zone_id == zone_id:
        raise ZoneError("a zone cannot be its own parent")
    # walk up the parent chain: no cycles, parent must exist
    seen, cur = set(), parent_zone_id
    while cur is not None:
        if cur in seen or (zone_id is not None and cur == zone_id):
            raise ZoneError("parent assignment would create a cycle")
        seen.add(cur)
        row = db.execute(
            text("SELECT parent_zone_id FROM campaign.zone_configs WHERE id = :id"), {"id": cur}
        ).first()
        if row is None:
            raise ZoneError("parent zone not found")
        cur = row.parent_zone_id


def runs_using_zone(db: Session, code: str) -> list[int]:
    return [
        r.id
        for r in db.execute(
            text("""
                SELECT DISTINCT r.id FROM campaign.campaign_runs r
                JOIN campaign.campaign_zone_allocations a ON a.campaign_id = r.campaign_id
                WHERE a.zone_code = :code AND r.status = ANY(:statuses)
                ORDER BY r.id LIMIT 20
            """),
            {"code": code, "statuses": list(ACTIVE_RUN_STATUSES)},
        )
    ]


def base_zone_candidates(db: Session, base_id: int) -> dict:
    """Territories of a base's current version and whether each is
    configured. Uses the committing import's zone distribution (no scan of
    a multi-million-row base); falls back to a DISTINCT over the members
    only for versions created without one."""
    bv = db.execute(
        text("""
            SELECT v.id, i.zone_distribution
            FROM campaign.base_versions v LEFT JOIN campaign.imports i ON i.id = v.source_import_id
            WHERE v.base_id = :b AND v.is_current
        """),
        {"b": base_id},
    ).first()
    if bv is None:
        raise ZoneError("base has no current version")
    if bv.zone_distribution:
        dist = {str(k): int(v) for k, v in bv.zone_distribution.items()}
    else:
        dist = {
            r.territory: r.n
            for r in db.execute(
                text("""SELECT territory, count(*) AS n FROM campaign.base_members
                        WHERE base_version_id = :v AND territory IS NOT NULL GROUP BY territory"""),
                {"v": bv.id},
            )
        }
    rows = db.execute(text("SELECT code, is_active FROM campaign.zone_configs"))
    configured = {r.code: r.is_active for r in rows}
    out = []
    for territory, n in sorted(dist.items()):
        try:
            code = normalise_code(territory)
        except ZoneError:
            code = None
        out.append({
            "territory": territory, "members": n, "code": code, "valid": code is not None,
            "configured": code in configured, "active": configured.get(code),
            # rotation matches base_members.territory to the zone code verbatim
            "matches_verbatim": code == territory,
        })
    return {"base_id": base_id, "base_version_id": bv.id, "zones": out}


def seed_from_base(db: Session, base_id: int) -> dict:
    """Creates an active zone for every territory of the base that is not
    configured yet. Only territories usable verbatim as a zone code are
    seeded (rotation matches base_members.territory to the code exactly);
    the rest are reported, never silently renamed. Existing zones are left
    untouched (inactive ones stay inactive). Caller commits."""
    cand = base_zone_candidates(db, base_id)
    created, skipped = [], []
    for z in cand["zones"]:
        if z["configured"]:
            continue
        if not z["matches_verbatim"]:
            skipped.append({"territory": z["territory"], "reason": "not usable verbatim as a code"})
            continue
        db.execute(
            text("""INSERT INTO campaign.zone_configs (code, label, is_active)
                    VALUES (:c, :l, true) ON CONFLICT (code) DO NOTHING"""),
            {"c": z["code"], "l": z["territory"].replace("_", " ").title()},
        )
        created.append(z["code"])
    return {"base_id": base_id, "created": created, "skipped": skipped}
