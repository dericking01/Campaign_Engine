"""Mandatory global frequency protection: at most FREQUENCY_CAP campaign
contacts per MSISDN in any rolling FREQUENCY_WINDOW_HOURS, across every
campaign, product, channel, category, run type, retry, resend and recovery.

Not configurable. Campaign cooldowns may be stricter; nothing may be looser.

The ledger is campaign.contact_frequency (migration 0016). The authoritative
check is ``reserve``: it runs inside the dispatcher's claim transaction under
a per-MSISDN advisory lock, so concurrent workers and campaigns serialise
per customer, and the reservation is committed together with the claim,
before any gateway request. Audience preview, generation, run start and the
dispatch prefilter use the same predicate to avoid wasting audience slots and
rate-limit capacity, but only ``reserve`` grants a contact.

Counting: every non-RELEASED row inside the window counts ``weight``
contacts. AMBIGUOUS (gateway outcome unknown) counts until reconciled.
Rows are RELEASED only when non-submission is reliably established (claim
released before the request, gateway rejection, transient refusal before
acceptance, or reconciliation evidence). Staff compliance copies are not
customer contacts and never enter the ledger. Authentication OTPs and
transactional notifications are sent outside the campaign dispatcher.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.observability import metrics

FREQUENCY_CAP = 2
FREQUENCY_WINDOW_HOURS = 168
REASON_FREQUENCY = "FREQUENCY_CAP"

_LOCK_NS = 0x46524551  # advisory-lock key space for per-MSISDN serialisation

# Active contacts of the customer joined as ``alias``.customer_msisdn.
WINDOW = f"interval '{FREQUENCY_WINDOW_HOURS} hours'"


def active(alias: str = "") -> str:
    """Predicate for ledger rows that count (optionally alias-qualified)."""
    a = f"{alias}." if alias else ""
    return f"{a}state <> 'RELEASED' AND {a}contacted_at > now() - {WINDOW}"


ACTIVE = active()


def at_cap_exists(msisdn_expr: str, *, exclude_message: str | None = None) -> str:
    """Correlated predicate: the customer already has FREQUENCY_CAP active
    contacts. ``exclude_message`` = SQL "(run_expr, message_expr)" whose
    own ledger rows are ignored (none count while a message is QUEUED)."""
    excl = ""
    if exclude_message:
        excl = f" AND (cf.campaign_run_id, cf.message_id) IS DISTINCT FROM {exclude_message}"
    return (f"(SELECT COALESCE(sum(cf.weight), 0) FROM campaign.contact_frequency cf "
            f"WHERE cf.customer_msisdn = {msisdn_expr} AND {active('cf')}"
            f"{excl}) >= {FREQUENCY_CAP}")


# Set of customers at the cap, for hash anti-joins over whole bases/zones.
AT_CAP_SET = (f"SELECT customer_msisdn AS m FROM campaign.contact_frequency WHERE {ACTIVE} "
              f"GROUP BY customer_msisdn HAVING sum(weight) >= {FREQUENCY_CAP}")


def _lock(db: Session, msisdn: str) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(:ns, hashtext(:m))"), {"ns": _LOCK_NS, "m": msisdn})


def active_contacts(db: Session, msisdn: str, *, exclude_token: str | None = None) -> int:
    return int(db.execute(
        text(f"""SELECT COALESCE(sum(weight), 0) FROM campaign.contact_frequency
                 WHERE customer_msisdn = :m AND {ACTIVE}
                   AND (CAST(:tok AS uuid) IS NULL OR claim_token IS DISTINCT FROM CAST(:tok AS uuid))"""),
        {"m": msisdn, "tok": exclude_token},
    ).scalar())


def reserve(db: Session, *, msisdn: str, campaign_run_id: int, message_id: int, channel: str,
            claim_token: str) -> bool:
    """In the caller's (claim) transaction: serialise on the customer, then
    either record a RESERVED contact and return True, or return False when
    the customer is at the cap. The caller commits."""
    _lock(db, msisdn)
    if active_contacts(db, msisdn) >= FREQUENCY_CAP:
        metrics.incr("frequency:denied")
        return False
    db.execute(
        text("""INSERT INTO campaign.contact_frequency
                    (customer_msisdn, contacted_at, state, weight, campaign_run_id, message_id, channel, claim_token)
                VALUES (:m, now(), 'RESERVED', 1, :rid, :mid, :ch, CAST(:tok AS uuid))"""),
        {"m": msisdn, "rid": campaign_run_id, "mid": message_id, "ch": channel, "tok": claim_token},
    )
    return True


def verify_reservation(db: Session, *, msisdn: str, claim_token: str) -> bool:
    """Final pre-submission re-check (after any rate-limiter wait): our
    reservation is still open and the customer's active total including it
    is within the cap. Read-only."""
    row = db.execute(
        text(f"""SELECT (SELECT state FROM campaign.contact_frequency WHERE claim_token = CAST(:tok AS uuid)) AS st,
                        (SELECT COALESCE(sum(weight), 0) FROM campaign.contact_frequency
                         WHERE customer_msisdn = :m AND {ACTIVE}) AS total"""),
        {"m": msisdn, "tok": claim_token},
    ).one()
    return row.st == "RESERVED" and int(row.total) <= FREQUENCY_CAP


def set_state(db: Session, claim_token: str, state: str, *, only_from: tuple[str, ...] = ("RESERVED",)) -> int:
    """Transition the ledger row of a claim. Caller commits. CONTACTED also
    moves the contact time to the acceptance time."""
    return db.execute(
        text("""UPDATE campaign.contact_frequency
                SET state = :s, updated_at = now(),
                    contacted_at = CASE WHEN :s = 'CONTACTED' THEN now() ELSE contacted_at END
                WHERE claim_token = CAST(:tok AS uuid) AND state = ANY(CAST(:from AS text[]))"""),
        {"s": state, "tok": claim_token, "from": list(only_from)},
    ).rowcount


def set_state_for_tokens(db: Session, tokens: list[str], state: str, *,
                         only_from: tuple[str, ...] = ("RESERVED",)) -> int:
    if not tokens:
        return 0
    return db.execute(
        text("""UPDATE campaign.contact_frequency SET state = :s, updated_at = now()
                WHERE claim_token = ANY(CAST(:toks AS uuid[])) AND state = ANY(CAST(:from AS text[]))"""),
        {"s": state, "toks": tokens, "from": list(only_from)},
    ).rowcount


def set_state_for_message(db: Session, campaign_run_id: int, message_id: int, state: str, *,
                          only_from: tuple[str, ...]) -> int:
    """Reconciliation: the decision applies to the message's latest
    ambiguous contact. Caller commits."""
    return db.execute(
        text("""UPDATE campaign.contact_frequency SET state = :s, updated_at = now()
                WHERE id = (SELECT id FROM campaign.contact_frequency
                            WHERE campaign_run_id = :rid AND message_id = :mid
                              AND state = ANY(CAST(:from AS text[]))
                            ORDER BY contacted_at DESC LIMIT 1)"""),
        {"s": state, "rid": campaign_run_id, "mid": message_id, "from": list(only_from)},
    ).rowcount


# --- operational views ------------------------------------------------------


def summary(db: Session) -> dict:
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    per = db.execute(text(f"""
        SELECT count(*) AS customers,
               count(*) FILTER (WHERE total >= {FREQUENCY_CAP}) AS at_cap,
               count(*) FILTER (WHERE total = 1) AS one_contact,
               count(*) FILTER (WHERE legacy) AS legacy
        FROM (SELECT customer_msisdn, sum(weight) AS total, bool_or(state = 'LEGACY') AS legacy
              FROM campaign.contact_frequency WHERE {ACTIVE} GROUP BY 1) x
    """)).one()
    states = dict(db.execute(text(f"""SELECT state, count(*) FROM campaign.contact_frequency
                                      WHERE {ACTIVE} AND state IN ('AMBIGUOUS','RESERVED') GROUP BY 1""")).all())
    by_day = db.execute(text(f"""
        WITH d AS (SELECT generate_series((now() AT TIME ZONE 'Africa/Dar_es_Salaam')::date - 6,
                                          (now() AT TIME ZONE 'Africa/Dar_es_Salaam')::date, '1 day')::date AS day)
        SELECT d.day,
               (SELECT count(*) FROM campaign.contact_frequency cf
                WHERE cf.source <> 'LEGACY_IMPORT' AND cf.state IN ('CONTACTED','AMBIGUOUS')
                  AND (cf.contacted_at AT TIME ZONE 'Africa/Dar_es_Salaam')::date = d.day) AS contacts,
               (SELECT count(*) FROM campaign.messages m
                WHERE m.suppression_reason = '{REASON_FREQUENCY}'
                  AND (m.updated_at AT TIME ZONE 'Africa/Dar_es_Salaam')::date = d.day) AS exclusions
        FROM d ORDER BY d.day
    """)).all()
    days = [{"date": r.day.isoformat(), "contacts": r.contacts, "exclusions": r.exclusions} for r in by_day]
    return {
        "cap": FREQUENCY_CAP,
        "window_hours": FREQUENCY_WINDOW_HOURS,
        "customers_contacted_window": per.customers,
        "customers_at_cap": per.at_cap,
        "customers_one_contact": per.one_contact,
        "ambiguous_held": states.get("AMBIGUOUS", 0),
        "reservations_open": states.get("RESERVED", 0),
        "exclusions": {"today": days[-1]["exclusions"] if days else 0,
                       "window": sum(d["exclusions"] for d in days)},
        "by_day": days,
        "legacy_entries": per.legacy,
        "updated_at": datetime.utcnow().isoformat() + "Z",
    }


def customer(db: Session, msisdn: str) -> dict:
    rows = db.execute(text(f"""
        SELECT cf.contacted_at, cf.state, cf.weight, cf.channel, cf.source, cf.campaign_run_id,
               r.campaign_id, c.name AS campaign_name,
               cf.contacted_at + {WINDOW} AS expires_at
        FROM campaign.contact_frequency cf
        LEFT JOIN campaign.campaign_runs r ON r.id = cf.campaign_run_id
        LEFT JOIN campaign.campaigns c ON c.id = r.campaign_id
        WHERE cf.customer_msisdn = :m AND {active('cf')}
        ORDER BY cf.contacted_at DESC
    """), {"m": msisdn}).all()
    total = sum(r.weight for r in rows)
    # Expand weights so each unit of capacity has its own expiry; the
    # customer is eligible again once fewer than CAP units remain active.
    expiries = sorted(r.expires_at for r in rows for _ in range(r.weight))
    next_eligible = expiries[total - FREQUENCY_CAP] if total >= FREQUENCY_CAP else None
    return {
        "msisdn": msisdn,
        "cap": FREQUENCY_CAP,
        "window_hours": FREQUENCY_WINDOW_HOURS,
        "active_contacts": total,
        "remaining": max(0, FREQUENCY_CAP - total),
        "next_eligible_at": next_eligible.isoformat() if next_eligible else None,
        "contacts": [{"at": r.contacted_at.isoformat(), "campaign_id": r.campaign_id,
                      "campaign_name": r.campaign_name, "run_id": r.campaign_run_id, "channel": r.channel,
                      "state": r.state, "weight": r.weight, "source": r.source,
                      "expires_at": r.expires_at.isoformat()} for r in rows],
    }


def prune(db: Session, *, keep_days: int = 31, batch: int = 50_000) -> int:
    """Deletes ledger rows long past the window (bounded batches). Kept 31
    days: confirmed contacts also serve last-touch attribution (window up to
    30 days). Message and attempt history (the audit evidence) is untouched."""
    n = db.execute(text("""
        DELETE FROM campaign.contact_frequency WHERE id IN (
            SELECT id FROM campaign.contact_frequency
            WHERE contacted_at < now() - make_interval(days => :d) LIMIT :b)
    """), {"d": max(keep_days, 8), "b": batch}).rowcount
    db.commit()
    return n
