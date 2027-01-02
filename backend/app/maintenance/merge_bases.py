"""Merges bases into one surviving base (owner request, 2027-01-02).

    python -m app.maintenance.merge_bases --keep 11 --merge 10 12 --name "11-Base UNZONED"          # dry run
    python -m app.maintenance.merge_bases --keep 11 --merge 10 12 --name "11-Base UNZONED" --apply

The surviving base keeps its id, campaigns, runs, rotation state and
history, so nothing that refers to it changes. It gets a new current
version holding every distinct MSISDN of the current versions of all the
bases; a member found in several keeps the surviving base's row first,
then the merged bases' rows in the order given. Its previous version stays
(audience snapshots of earlier runs point at it).

Merged bases are then deleted: their members, versions and bases rows,
and the link from their imports. Refused if any campaign, zone quota,
rotation row or audience member refers to a merged base (their history
would lose its base), so only unused bases can be merged away.

Cooldowns and the frequency ledger are per MSISDN, never per base: they
carry over unchanged. Rotation is per (base, MSISDN): the surviving base's
memberships stay; MSISDNs new to it are available in its current cycle.
The /bases rotation, cooldown and zone caches are cleared so they are
computed again for the new version.
"""
from __future__ import annotations

import argparse
import time

from sqlalchemy import text

from app.core.db import SessionLocal
from app.core.logging import get_logger
from app.services.audit import write_audit_log

logger = get_logger(component="merge_bases")

CACHE_KEYS = ("campaign:base_rotation", "campaign:base_cooldown")


def _current_version(db, base_id: int) -> tuple[int, int]:
    row = db.execute(text("SELECT id, member_count FROM campaign.base_versions WHERE base_id = :b AND is_current"),
                     {"b": base_id}).one()
    return int(row.id), int(row.member_count or 0)


def check(db, keep: int, merge: list[int]) -> dict:
    """Read-only: what the merge would do, or why it is refused."""
    names = dict(db.execute(text("SELECT id, name FROM campaign.bases WHERE id = ANY(:ids)"),
                            {"ids": [keep, *merge]}).all())
    missing = [b for b in [keep, *merge] if b not in names]
    if missing:
        raise SystemExit(f"unknown base(s): {missing}")
    if keep in merge:
        raise SystemExit("--keep must not be in --merge")
    refs = {
        "campaigns": "SELECT count(*) FROM campaign.campaigns WHERE base_id = ANY(:m)",
        "zone_quotas": "SELECT count(*) FROM campaign.campaign_zone_allocations WHERE base_id = ANY(:m)",
        "rotation_state": "SELECT count(*) FROM campaign.rotation_state WHERE base_id = ANY(:m)",
        "rotation_members": "SELECT count(*) FROM campaign.rotation_members WHERE base_id = ANY(:m)",
        "audience_members": "SELECT count(*) FROM campaign.audience_members WHERE base_id = ANY(:m)",
        "audience_snapshots": ("SELECT count(*) FROM campaign.audience_snapshots s JOIN campaign.base_versions v "
                               "ON v.id = s.base_version_id WHERE v.base_id = ANY(:m)"),
    }
    used = {k: int(db.execute(text(q), {"m": merge}).scalar_one()) for k, q in refs.items()}
    blocking = {k: n for k, n in used.items() if n}
    versions = {b: _current_version(db, b) for b in [keep, *merge]}
    union = int(db.execute(text("""
        SELECT count(DISTINCT customer_msisdn) FROM campaign.base_members WHERE base_version_id = ANY(:v)
    """), {"v": [v for v, _ in versions.values()]}).scalar_one())
    return {"names": names, "versions": versions, "union_members": union,
            "new_to_kept_base": union - versions[keep][1], "blocking_references": blocking}


def apply(db, keep: int, merge: list[int], name: str, plan: dict) -> dict:
    if plan["blocking_references"]:
        raise SystemExit(f"refused: merged bases are still referenced: {plan['blocking_references']}")
    db.execute(text("SET LOCAL statement_timeout = '30min'"))
    t = time.monotonic()
    order = [keep, *merge]
    src_versions = [plan["versions"][b][0] for b in order]
    old_version = plan["versions"][keep][0]

    # 1. The new current version of the surviving base (same pattern as an
    #    import commit: the old version is flipped off first).
    db.execute(text("UPDATE campaign.base_versions SET is_current = false WHERE base_id = :b"), {"b": keep})
    new_version = db.execute(text("""
        INSERT INTO campaign.base_versions (base_id, source_import_id, member_count, is_current, committed_at)
        SELECT :b, source_import_id, 0, true, now() FROM campaign.base_versions WHERE id = :old
        RETURNING id
    """), {"b": keep, "old": old_version}).scalar_one()
    inserted = db.execute(text("""
        INSERT INTO campaign.base_members (base_version_id, customer_msisdn, territory, commercial_region, gender, age,
                                           arpu_segment, source_snapshot)
        SELECT DISTINCT ON (bm.customer_msisdn) :nv, bm.customer_msisdn, bm.territory, bm.commercial_region,
               bm.gender, bm.age, bm.arpu_segment, bm.source_snapshot
        FROM campaign.base_members bm
        JOIN unnest(CAST(:src AS bigint[])) WITH ORDINALITY AS o(v, rank) ON o.v = bm.base_version_id
        ORDER BY bm.customer_msisdn, o.rank
    """), {"nv": new_version, "src": src_versions}).rowcount
    db.execute(text("UPDATE campaign.base_versions SET member_count = :n WHERE id = :v"),
               {"n": inserted, "v": new_version})
    old_name = plan["names"][keep]
    db.execute(text("UPDATE campaign.bases SET name = :n, updated_at = now() WHERE id = :b"), {"n": name, "b": keep})

    # 2. Delete the merged bases.
    merged_versions = [int(r[0]) for r in db.execute(
        text("SELECT id FROM campaign.base_versions WHERE base_id = ANY(:m)"), {"m": merge})]
    deleted_members = db.execute(text("DELETE FROM campaign.base_members WHERE base_version_id = ANY(:v)"),
                                 {"v": merged_versions}).rowcount
    db.execute(text("UPDATE campaign.imports SET committed_base_version_id = NULL, updated_at = now() "
                    "WHERE committed_base_version_id = ANY(:v)"), {"v": merged_versions})
    db.execute(text("DELETE FROM campaign.base_versions WHERE id = ANY(:v)"), {"v": merged_versions})
    db.execute(text("DELETE FROM campaign.bases WHERE id = ANY(:m)"), {"m": merge})

    summary = {"kept_base": keep, "old_name": old_name, "new_name": name, "new_version": new_version,
               "previous_version": old_version, "members": inserted,
               "new_to_kept_base": inserted - plan["versions"][keep][1],
               "merged_bases": {b: plan["names"][b] for b in merge}, "deleted_members": deleted_members,
               "seconds": round(time.monotonic() - t, 1)}
    write_audit_log(db, actor_id=None, action="base.merged", entity_type="base", entity_id=str(keep),
                    old_value={"name": old_name, "version": old_version,
                               "merged": {str(b): plan["names"][b] for b in merge}},
                    new_value={"name": name, "version": new_version, "members": inserted},
                    reason="owner request 2027-01-02: merge the three unzoned bases into '11-Base UNZONED'")
    db.commit()
    return summary


def refresh_after(db) -> None:
    """Fresh planner statistics for the rewritten members table, and the
    /bases caches recomputed for the new version."""
    db.rollback()
    db.execute(text("ANALYZE campaign.base_members"))
    db.commit()
    try:
        from app.redis.client import get_redis

        r = get_redis()
        r.delete(*CACHE_KEYS)
        for key in r.scan_iter("campaign:base_rotation_detail:*"):
            r.delete(key)
    except Exception as exc:  # noqa: BLE001 - caches refill on the next request
        logger.warning("merge_bases.cache_clear_failed", error=type(exc).__name__)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=int, required=True)
    ap.add_argument("--merge", type=int, nargs="+", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    with SessionLocal() as db:
        plan = check(db, a.keep, a.merge)
        print("plan:", plan)
        if not a.apply:
            print("dry run: nothing changed (add --apply)")
            return
        print("applied:", apply(db, a.keep, a.merge, a.name, plan))
        refresh_after(db)
        print("statistics and caches refreshed")


if __name__ == "__main__":
    main()
