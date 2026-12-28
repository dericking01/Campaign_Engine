"""Prints the engine's open operational alerts as one JSON line, for the
host e-mail monitor (deploy/monitoring/campaign_monitor.py).

Runs the engine's own lock-protected evaluation first (the same logic the
worker-rotation evaluator runs every minute), so the monitor does not depend
on worker-rotation being alive and there is one alert implementation only.
Never prints MSISDNs or credentials (alert summaries carry neither).
"""

import json
import sys

from sqlalchemy import text

from app.core.db import engine
from app.services.alert_service import SAFETY_KEYS, run_evaluation


def main() -> int:
    try:
        run_evaluation(engine)
    except Exception as exc:  # noqa: BLE001 - still report what is open
        print(json.dumps({"evaluation_error": type(exc).__name__}), file=sys.stderr)
    with engine.connect() as c:
        rows = c.execute(text("""SELECT alert_key, severity, summary, first_seen_at FROM campaign.alerts
                                 WHERE resolved_at IS NULL ORDER BY first_seen_at""")).mappings().all()
    print(json.dumps({"ok": True, "alerts": [
        {"key": r["alert_key"], "severity": r["severity"], "summary": r["summary"],
         "since": r["first_seen_at"].isoformat(), "immediate": r["alert_key"].split(":")[0] in SAFETY_KEYS}
        for r in rows]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
