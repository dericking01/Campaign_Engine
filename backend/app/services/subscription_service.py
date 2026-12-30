"""Batch sync of campaign.customer_subscription_state from the existing
subscription.subscribers table (same database, read-only schema), entirely
set-based inside Postgres.

Phase 2 (E-3/E-5):

* Atomic refresh: the whole sync for a product (new subscribers upserted,
  departed ones flipped to is_subscribed=false) is ONE transaction. If any
  step fails it rolls back and the previous projection stays intact and in
  use; the failure is recorded in subscription_sync_status (separate
  transaction) without touching last_success_at.
* Freshness: subscription_sync_status.last_success_at is what
  app.services.eligibility_service uses to fail closed on a stale
  projection.
* Per-product projection: customer_products.plan_code_pattern selects
  which subscriber plan codes count for a product (AFYACALL_SUBSCRIBER =
  every plan - the default exclusion, unchanged; AFYACALL_IVR = *_P01,
  AFYACALL_SMS_TIPS = *_P02, AFYACALL_DOCTOR = *_P03). Campaigns only use
  per-product exclusion if an operator selects those codes explicitly.

Visibility delay = time until the next successful sync (no recurring
scheduler until Phase 3) + the sync's own duration (measured, recorded in
last_duration_ms).
"""

import time

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.observability import metrics

logger = get_logger(component="subscription_service")


class UnknownProduct(ValueError):
    pass


def sync_subscriptions(db: Session, product_code: str) -> dict:
    pattern = db.execute(
        text("SELECT plan_code_pattern FROM campaign.customer_products WHERE code = :c AND is_active"),
        {"c": product_code},
    ).scalar()
    if pattern is None:
        db.rollback()
        raise UnknownProduct(f"unknown/inactive product or no plan_code_pattern: {product_code}")

    db.rollback()  # end the lookup transaction: the sync below is one fresh transaction
    started = time.monotonic()
    try:
        # Read a consistent snapshot of the source for both steps.
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        upserted = db.execute(
            text("""
                INSERT INTO campaign.customer_subscription_state
                    (customer_msisdn, product_code, is_subscribed, source, synced_at)
                SELECT DISTINCT customer_msisdn, :product_code, true, 'BATCH_SYNC', now()
                FROM subscription.subscribers
                WHERE customer_msisdn ~ '^255[0-9]{9}$' AND plan_code LIKE :pattern
                ON CONFLICT (customer_msisdn, product_code)
                DO UPDATE SET is_subscribed = true, source = 'BATCH_SYNC', synced_at = now()
                WHERE campaign.customer_subscription_state.is_subscribed IS DISTINCT FROM true
                   OR campaign.customer_subscription_state.source <> 'BATCH_SYNC'
            """),
            {"product_code": product_code, "pattern": pattern},
        ).rowcount
        unsubscribed = db.execute(
            text("""
                UPDATE campaign.customer_subscription_state s
                SET is_subscribed = false, source = 'BATCH_SYNC', synced_at = now()
                WHERE s.product_code = :product_code AND s.is_subscribed = true
                  AND NOT EXISTS (
                      SELECT 1 FROM subscription.subscribers b
                      WHERE b.customer_msisdn = s.customer_msisdn AND b.plan_code LIKE :pattern
                  )
            """),
            {"product_code": product_code, "pattern": pattern},
        ).rowcount
        subscribed = db.execute(
            text("""SELECT count(*) FROM campaign.customer_subscription_state
                    WHERE product_code = :c AND is_subscribed"""),
            {"c": product_code},
        ).scalar()
        duration_ms = int((time.monotonic() - started) * 1000)
        db.execute(
            text("""
                INSERT INTO campaign.subscription_sync_status
                    (product_code, last_success_at, last_attempt_at, last_error, last_duration_ms, subscribed_count,
                     last_upserted, last_unsubscribed)
                VALUES (:c, now(), now(), NULL, :d, :n, :u, :x)
                ON CONFLICT (product_code) DO UPDATE SET
                    last_success_at = now(), last_attempt_at = now(), last_error = NULL, last_duration_ms = :d,
                    subscribed_count = :n, last_upserted = :u, last_unsubscribed = :x
            """),
            {"c": product_code, "d": duration_ms, "n": subscribed, "u": upserted, "x": unsubscribed},
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        _record_failure(db, product_code, exc)
        raise

    metrics.observe(f"subscription_sync:{product_code}", duration_ms / 1000)
    logger.info("subscription.synced", product_code=product_code, upserted=upserted, unsubscribed=unsubscribed,
                subscribed=subscribed, duration_ms=duration_ms)
    return {"product_code": product_code, "upserted": upserted, "unsubscribed": unsubscribed,
            "subscribed": subscribed, "duration_ms": duration_ms}


def _record_failure(db: Session, product_code: str, exc: Exception) -> None:
    try:
        db.execute(
            text("""
                INSERT INTO campaign.subscription_sync_status (product_code, last_attempt_at, last_error)
                VALUES (:c, now(), :e)
                ON CONFLICT (product_code) DO UPDATE SET last_attempt_at = now(), last_error = :e
            """),
            {"c": product_code, "e": f"{type(exc).__name__}: {exc}"[:500]},
        )
        db.commit()
    except Exception:  # noqa: BLE001 - best effort; the original error is re-raised
        db.rollback()
        logger.exception("subscription.sync_failure_not_recorded", product_code=product_code)
    metrics.incr("subscription_sync:failures")
    logger.error("subscription.sync_failed", product_code=product_code, error_type=type(exc).__name__)


def sync_status(db: Session) -> list[dict]:
    rows = db.execute(
        text("""
            SELECT p.code AS product_code, p.label, p.plan_code_pattern, s.last_success_at, s.last_attempt_at, s.last_error,
                   s.last_duration_ms, s.subscribed_count,
                   EXTRACT(EPOCH FROM now() - s.last_success_at) AS age_seconds
            FROM campaign.customer_products p
            LEFT JOIN campaign.subscription_sync_status s ON s.product_code = p.code
            WHERE p.is_active ORDER BY p.code
        """)
    ).mappings().all()
    return [dict(r) for r in rows]


SYNC_LOCK_KEY = 0x0CA3_5C01


def products_in_use(db: Session) -> list[str]:
    """Exclusion products of every non-archived campaign (the generic
    AFYACALL_SUBSCRIBER default included)."""
    rows = db.execute(text("""
        SELECT DISTINCT unnest(product_exclusion_codes) FROM campaign.campaigns WHERE archived_at IS NULL
    """)).scalars().all()
    return sorted(set(rows) | {"AFYACALL_SUBSCRIBER"})


def sync_all(engine) -> list[dict]:
    """Periodic refresh (hourly by default, worker-rotation) of every
    product in use, one at a time, under a cluster-wide advisory lock."""
    from sqlalchemy.orm import Session as _S

    out: list[dict] = []
    with engine.connect() as conn:
        if not conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": SYNC_LOCK_KEY}).scalar():
            conn.rollback()
            return out
        conn.commit()
        try:
            with _S(bind=engine) as db:
                for code in products_in_use(db):
                    db.rollback()
                    try:
                        out.append(sync_subscriptions(db, code))
                    except Exception:  # noqa: BLE001 - recorded in subscription_sync_status; others still run
                        logger.warning("subscription.periodic_sync_product_failed", product_code=code)
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": SYNC_LOCK_KEY})
            conn.commit()
    return out
