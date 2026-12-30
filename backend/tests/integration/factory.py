"""SQL factories for integration tests (synthetic 255799xxxxxx numbers only)."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import text


def msisdn(i: int) -> str:
    return f"255799{i:06d}"


def make_base(db, members: dict[str, list[str]], name: str = "itest-base") -> tuple[int, int]:
    """members = {zone: [msisdn, ...]} -> (base_id, base_version_id)."""
    base_id = db.execute(text("INSERT INTO campaign.bases (name) VALUES (:n) RETURNING id"), {"n": name}).scalar()
    bv = new_base_version(db, base_id, members)
    return base_id, bv


def new_base_version(db, base_id: int, members: dict[str, list[str]]) -> int:
    db.execute(text("UPDATE campaign.base_versions SET is_current = false WHERE base_id = :b"), {"b": base_id})
    bv = db.execute(
        text("""INSERT INTO campaign.base_versions (base_id, member_count, is_current, committed_at)
                VALUES (:b, :n, true, now()) RETURNING id"""),
        {"b": base_id, "n": sum(len(v) for v in members.values())},
    ).scalar()
    rows = [{"bv": bv, "m": m, "z": z} for z, ms in members.items() for m in ms]
    if rows:
        db.execute(text("INSERT INTO campaign.base_members (base_version_id, customer_msisdn, territory) "
                        "VALUES (:bv, :m, :z)"), rows)
    db.commit()
    return bv


def make_campaign(db, base_id: int, quotas: dict[str, int], *, channels=("SMS",), excluded=("AFYACALL_SUBSCRIBER",),
                  cooldown_days: int = 7, category: str | None = None, staff: bool = False,
                  name: str = "itest-campaign", approved: bool = True) -> int:
    cid = db.execute(
        text("""
            INSERT INTO campaign.campaigns (name, channels, base_id, product_exclusion_codes, cooldown_days,
                cooldown_category, zone_quota_mode, status, message_template, include_staff_notifications)
            VALUES (:n, :ch, :b, :ex, :cd, :cat, 'ABSOLUTE', 'CONFIGURED', 'itest message', :staff)
            RETURNING id
        """),
        {"n": name, "ch": list(channels), "b": base_id, "ex": list(excluded), "cd": cooldown_days, "cat": category,
         "staff": staff},
    ).scalar()
    db.execute(text("INSERT INTO campaign.zone_configs (code, label) VALUES (:z, :z) ON CONFLICT (code) DO NOTHING"),
               [{"z": k[0] if isinstance(k, tuple) else k} for k in quotas])
    # quotas = {zone: n} from base_id, or {(zone, other_base_id): n} for a multi-base campaign.
    rows = [{"c": cid, "z": k[0] if isinstance(k, tuple) else k, "b": k[1] if isinstance(k, tuple) else base_id,
             "v": v} for k, v in quotas.items()]
    db.execute(text("INSERT INTO campaign.campaign_zone_allocations (campaign_id, base_id, zone_code, allocation_value) "
                    "VALUES (:c, :b, :z, :v)"), rows)
    db.commit()
    if approved:
        approve(db, cid)
    return cid


def approve(db, campaign_id: int) -> None:
    """Approves the campaign's current configuration (Phase 3 approval gate)."""
    from app.models.campaigns import Campaign
    from app.services.campaign_service import approval_state

    c = db.get(Campaign, campaign_id)
    c.approval_status = "APPROVED"
    c.approved_config_hash = approval_state(db, c)["config_hash"]
    db.commit()


def make_run(db, campaign_id: int, day: int = 0, status: str = "PENDING") -> int:
    rid = db.execute(
        text("INSERT INTO campaign.campaign_runs (campaign_id, run_date, status) VALUES (:c, :d, :s) RETURNING id"),
        {"c": campaign_id, "d": dt.date(2027, 1, 1) + dt.timedelta(days=day), "s": status},
    ).scalar()
    db.commit()
    return rid


def fresh_projection(db, product: str = "AFYACALL_SUBSCRIBER", hours_ago: float = 0.0) -> None:
    db.execute(
        text("""INSERT INTO campaign.subscription_sync_status (product_code, last_success_at, last_attempt_at)
                VALUES (:p, now() - make_interval(secs => :s), now())
                ON CONFLICT (product_code) DO UPDATE SET last_success_at = EXCLUDED.last_success_at"""),
        {"p": product, "s": hours_ago * 3600},
    )
    db.commit()


def add_dnd(db, numbers: list[str], active: bool = True) -> None:
    lid = db.execute(text("SELECT id FROM campaign.dnd_lists WHERE name = 'itest'")).scalar()
    if lid is None:
        lid = db.execute(text("INSERT INTO campaign.dnd_lists (name, version) VALUES ('itest', 1) RETURNING id")).scalar()
    db.execute(
        text("""INSERT INTO campaign.dnd_records (dnd_list_id, customer_msisdn, is_active) VALUES (:l, :m, :a)
                ON CONFLICT (dnd_list_id, customer_msisdn) DO UPDATE SET is_active = EXCLUDED.is_active"""),
        [{"l": lid, "m": m, "a": active} for m in numbers],
    )
    db.commit()


def add_subscribed(db, numbers: list[str], product: str = "AFYACALL_SUBSCRIBER", subscribed: bool = True) -> None:
    db.execute(
        text("""INSERT INTO campaign.customer_subscription_state (customer_msisdn, product_code, is_subscribed, source)
                VALUES (:m, :p, :s, 'BATCH_SYNC')
                ON CONFLICT (customer_msisdn, product_code) DO UPDATE SET is_subscribed = EXCLUDED.is_subscribed"""),
        [{"m": m, "p": product, "s": subscribed} for m in numbers],
    )
    db.commit()


def add_cooldown(db, numbers: list[str], category: str = "GENERAL", days: int = 7, run_id: int | None = None) -> None:
    db.execute(
        text("""INSERT INTO campaign.cooldown_state (customer_msisdn, campaign_category, cooldown_until,
                                                     last_campaign_run_id)
                VALUES (:m, :c, now() + make_interval(days => :d), :r)
                ON CONFLICT (customer_msisdn, campaign_category) DO UPDATE SET cooldown_until = EXCLUDED.cooldown_until,
                    last_campaign_run_id = EXCLUDED.last_campaign_run_id"""),
        [{"m": m, "c": category, "d": days, "r": run_id} for m in numbers],
    )
    db.commit()


def statuses(db, run_id: int) -> dict[str, str]:
    return {r.customer_msisdn + ":" + r.channel: r.status for r in db.execute(
        text("SELECT customer_msisdn, channel, status FROM campaign.messages WHERE campaign_run_id = :r"),
        {"r": run_id}).all()}


def run_status(db, run_id: int) -> str:
    db.rollback()
    return db.execute(text("SELECT status FROM campaign.campaign_runs WHERE id = :r"), {"r": run_id}).scalar()
