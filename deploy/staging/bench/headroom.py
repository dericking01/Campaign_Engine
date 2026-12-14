"""Host-headroom guard for Phase 2 benchmarks (staging shares the host with
production). Samples every INTERVAL seconds into a JSONL file:

  host load (1 min), CPU count, MemAvailable, disk free on /,
  CPU% of every non-staging container (production) and of staging,

and ABORTS the benchmark safely when production could be affected:
  - load1 > 0.75 * cores, or
  - MemAvailable < 16 GiB, or
  - root disk free < 40 GiB, or
  - any production container above max(300%, 2 x its pre-benchmark
    baseline) for 3 consecutive samples (baseline = mean of the first 3
    samples, taken before load ramps up).

Abort = pause every RUNNING staging run through the API (resumable, no data
loss) and stop the staging dispatch workers. Production is never touched.

Usage: python3 headroom.py <out.jsonl> [--interval 30]   (runs until killed)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

import stg

STAGING_PREFIX = "campaign-engine-staging-"
PROD_CPU_PCT_LIMIT = 300.0  # a production container using >3 cores for 90 s
LOAD_FRACTION = 0.75
MIN_MEM_GIB = 16
MIN_DISK_GIB = 40


def meminfo_gib() -> float:
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 / 1024
    return 0.0


def container_cpu() -> dict[str, float]:
    out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}"],
                         capture_output=True, text=True, timeout=60).stdout
    cpu = {}
    for ln in out.splitlines():
        name, _, pct = ln.partition("\t")
        try:
            cpu[name] = float(pct.rstrip("%"))
        except ValueError:
            continue
    return cpu


def abort(reason: str, fh) -> None:
    fh.write(json.dumps({"ts": time.time(), "ABORT": reason}) + "\n")
    fh.flush()
    print(f"ABORT: {reason}", flush=True)
    try:
        for (rid,) in stg.psql("select id from campaign.campaign_runs where status = 'RUNNING'"):
            stg.api("POST", f"/api/v1/campaign-runs/{rid}/pause")
    finally:
        subprocess.run(["docker", "compose", "-p", stg.PROJECT, "stop", "worker-dispatch-sms",
                        "worker-dispatch-ivr", "worker-dispatch-doctor"], cwd=stg.ROOT, timeout=300)


def main() -> None:
    out = sys.argv[1]
    interval = int(sys.argv[sys.argv.index("--interval") + 1]) if "--interval" in sys.argv else 30
    cores = os.cpu_count() or 1
    hot: dict[str, int] = {}
    baseline: dict[str, list[float]] = {}
    with open(out, "a", buffering=1) as fh:
        while True:
            load1 = os.getloadavg()[0]
            mem = meminfo_gib()
            disk = shutil.disk_usage("/").free / 1024**3
            cpu = container_cpu()
            prod = {k: v for k, v in cpu.items() if not k.startswith(STAGING_PREFIX)}
            stag = {k: v for k, v in cpu.items() if k.startswith(STAGING_PREFIX)}
            sample = {"ts": time.time(), "load1": round(load1, 2), "cores": cores, "mem_avail_gib": round(mem, 1),
                      "disk_free_gib": round(disk, 1), "staging_cpu_pct": round(sum(stag.values()), 1),
                      "prod_cpu_pct": round(sum(prod.values()), 1),
                      "prod_top": sorted(prod.items(), key=lambda kv: -kv[1])[:3]}
            fh.write(json.dumps(sample) + "\n")
            for k, v in prod.items():
                base = baseline.setdefault(k, [])
                if len(base) < 3:
                    base.append(v)
                limit = max(PROD_CPU_PCT_LIMIT, 2 * sum(base) / len(base))
                hot[k] = hot.get(k, 0) + 1 if v > limit else 0
            reason = None
            if load1 > LOAD_FRACTION * cores:
                reason = f"host load {load1:.1f} > {LOAD_FRACTION} x {cores} cores"
            elif mem < MIN_MEM_GIB:
                reason = f"MemAvailable {mem:.1f} GiB < {MIN_MEM_GIB}"
            elif disk < MIN_DISK_GIB:
                reason = f"disk free {disk:.0f} GiB < {MIN_DISK_GIB}"
            elif any(n >= 3 for n in hot.values()):
                reason = "production container CPU sustained above its limit: " + \
                    ", ".join(k for k, n in hot.items() if n >= 3)
            if reason:
                abort(reason, fh)
                return
            time.sleep(interval)


if __name__ == "__main__":
    main()
