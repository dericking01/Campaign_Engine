"""Carries the legacy PHP runner's recent contact history into cooldown_state
(Phase 5 cutover), so customers the legacy runner messaged are not targeted
again by the Campaign Engine before their cooldown expires.

The legacy runner kept no per-message records: its evidence is the CSV it
sent to on a given day. Each file is passed with that send date:

    python -m app.maintenance.import_legacy_contacts \\
        --file /legacy/28_DEC_SOUTH_NSP_SMS.csv=2026-12-28:SMS ... [--apply]

cooldown_until = send date 23:59 Africa/Dar_es_Salaam + cooldown days, only
when that is still in the future. Existing rows are never shortened
(GREATEST). Dry-run by default: prints per-file counts only, never numbers.
"""

from __future__ import annotations

import argparse
import io
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.db import engine
from app.services.eligibility_service import DEFAULT_COOLDOWN_CATEGORY

TZ = ZoneInfo("Africa/Dar_es_Salaam")
_EXACT = re.compile(r"^255\d{9}$")
_EMBEDDED = re.compile(r"\b(255\d{9})\b")


def msisdns(path: str) -> set[str]:
    """Same acceptance rule as the legacy runner's extractMsisdn(), restricted
    to valid Tanzanian numbers (the cooldown_state CHECK)."""
    out: set[str] = set()
    with open(path, encoding="utf-8", errors="replace") as fh:
        first = fh.readline()
        hdr = [h.strip().strip('"').strip().lower() for h in first.rstrip("\r\n").split(",")]
        col = hdr.index("msisdn") if "msisdn" in hdr else 0
        lines = fh if "msisdn" in hdr else [first, *fh]  # no header: keep the first row too
        for line in lines:
            parts = line.rstrip("\r\n").split(",")
            raw = (parts[col] if col < len(parts) else parts[0]).strip().strip('"').strip()
            if _EXACT.match(raw):
                out.add(raw)
            else:
                m = _EMBEDDED.search(raw)
                if m:
                    out.add(m.group(1))
    return out


def parse_spec(spec: str) -> tuple[str, date, str]:
    path, rest = spec.rsplit("=", 1)
    day, channel = rest.split(":")
    return path, date.fromisoformat(day), channel.upper()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", action="append", required=True, help="PATH=YYYY-MM-DD:CHANNEL")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--category", default=DEFAULT_COOLDOWN_CATEGORY)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    now = datetime.now(TZ)
    total_written = 0
    for spec in a.file:
        path, sent, channel = parse_spec(spec)
        until = datetime.combine(sent, time(23, 59), TZ) + timedelta(days=a.days)
        nums = msisdns(path)
        if until <= now:
            print(f"{path}: {len(nums)} numbers, sent {sent}, cooldown already expired - skipped")
            continue
        if not a.apply:
            print(f"{path}: {len(nums)} numbers, sent {sent} {channel}, cooldown until {until:%Y-%m-%d %H:%M} (dry-run)")
            continue
        buf = io.StringIO("".join(f"{m}\n" for m in sorted(nums)))
        raw = engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute("SET statement_timeout = '15min'")
            cur.execute("CREATE TEMP TABLE legacy_contacts (msisdn varchar(12)) ON COMMIT DROP")
            cur.copy_expert("COPY legacy_contacts (msisdn) FROM STDIN", buf)
            cur.execute(
                """INSERT INTO campaign.cooldown_state
                       (customer_msisdn, campaign_category, cooldown_until, last_campaign_run_id,
                        last_channel, last_outcome, updated_at)
                   SELECT DISTINCT msisdn, %s, %s, NULL::bigint, %s, 'LEGACY_SENT', now() FROM legacy_contacts
                   ON CONFLICT (customer_msisdn, campaign_category) DO UPDATE
                   SET cooldown_until = GREATEST(campaign.cooldown_state.cooldown_until, EXCLUDED.cooldown_until),
                       last_channel = CASE WHEN EXCLUDED.cooldown_until >= campaign.cooldown_state.cooldown_until
                                           THEN EXCLUDED.last_channel ELSE campaign.cooldown_state.last_channel END,
                       last_outcome = CASE WHEN EXCLUDED.cooldown_until >= campaign.cooldown_state.cooldown_until
                                           THEN EXCLUDED.last_outcome ELSE campaign.cooldown_state.last_outcome END,
                       updated_at = now()""",
                (a.category, until, channel),
            )
            written = cur.rowcount
            raw.commit()
        finally:
            raw.close()
        total_written += written
        print(f"{path}: {len(nums)} numbers, sent {sent} {channel}, cooldown until {until:%Y-%m-%d %H:%M}, upserted {written}")
    if a.apply:
        with engine.connect() as c:
            n = c.execute(text("SELECT count(*) FROM campaign.cooldown_state WHERE cooldown_until > now()")).scalar()
        print(f"done: {total_written} upserts; customers now in cooldown: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
