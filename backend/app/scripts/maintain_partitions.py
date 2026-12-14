"""CLI for campaign-schema RANGE partition maintenance.

    python -m app.scripts.maintain_partitions            # create missing partitions
    python -m app.scripts.maintain_partitions --dry-run  # report only
    python -m app.scripts.maintain_partitions --check    # exit 1 if coverage/default unhealthy

--check is cheap (catalog reads + count on the empty DEFAULT partitions) and is
used as the worker-rotation container healthcheck. The same maintenance runs
automatically inside worker-rotation every PARTITION_MAINTENANCE_INTERVAL_SECONDS.
"""

import argparse
import json
import sys

from app.core.config import get_settings
from app.core.db import engine
from app.core.logging import configure_logging
from app.maintenance.partitions import check_only, maintain, run_and_log


def main() -> int:
    configure_logging(get_settings().environment)
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    if args.check:
        ok, problems = check_only(engine)
        print(json.dumps({"ok": ok, "problems": problems}))
        return 0 if ok else 1
    if args.dry_run:
        reports = maintain(engine, dry_run=True)
        print(json.dumps([r.__dict__ for r in reports], indent=1, default=str))
        return 0  # report only; coverage gaps are expected before the first real run
    return 0 if run_and_log(engine) else 1


if __name__ == "__main__":
    sys.exit(main())
