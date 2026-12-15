"""Host-headroom guard for Phase 2 benchmarks (staging shares the host with
production). Samples every INTERVAL seconds into a JSONL file:

  host load (1 min), CPU count, MemAvailable, disk free on /,
  CPU% of every non-staging container (production) and of staging,

and ABORTS the benchmark safely when production could be affected:
  - load1 > 0.75 * cores, or
  - MemAvailable < 16 GiB, or
  - root disk free < 40 GiB, or
  - host CPU busy (all cores, /proc/stat) > 75 % for 3 consecutive samples, or
  - any production container above max(300%, 1.5 x its IDLE PEAK) for 3
    consecutive samples. The idle peak comes from a calibration window
    (--calibrate seconds, default 300) sampled before the benchmark starts,
    with staging dispatch idle. A plain mean baseline was wrong for bursty
    containers: production RabbitMQ (afyacall-amqp) bursts to 340-1300 %
    roughly every 75 s with staging completely idle (observed 2026-12-15,
    01:54-02:20), which aborted benchmarks without staging being the cause.

Abort = pause every RUNNING staging run through the API (resumable, no data
loss) and stop the staging dispatch workers. Production is never touched.

Usage: python3 headroom.py <out.jsonl> [--interval 30] [--calibrate 300]
       (runs until killed; start it BEFORE the benchmark so calibration is idle)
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
IDLE_PEAK_FACTOR = 1.5
MAX_HOST_BUSY = 0.75


def cpu_times() -> tuple[int, int]:
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + v[4]  # idle + iowait
    return sum(v), idle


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
    calibrate = int(sys.argv[sys.argv.index("--calibrate") + 1]) if "--calibrate" in sys.argv else 300
    cores = os.cpu_count() or 1
    hot: dict[str, int] = {}
    host_hot = 0
    idle_peak: dict[str, float] = {}
    with open(out, "a", buffering=1) as fh:
        end = time.time() + calibrate
        while time.time() < end:
            for k, v in container_cpu().items():
                if not k.startswith(STAGING_PREFIX):
                    idle_peak[k] = max(idle_peak.get(k, 0.0), v)
            time.sleep(10)
        limits = {k: max(PROD_CPU_PCT_LIMIT, IDLE_PEAK_FACTOR * v) for k, v in idle_peak.items()}
        fh.write(json.dumps({"ts": time.time(), "calibration_s": calibrate,
                             "limits_above_default": {k: round(v) for k, v in limits.items()
                                                      if v > PROD_CPU_PCT_LIMIT}}) + "\n")
        print("calibrated; raised limits:", {k: round(v) for k, v in limits.items() if v > PROD_CPU_PCT_LIMIT},
              flush=True)
        prev = cpu_times()
        while True:
            load1 = os.getloadavg()[0]
            mem = meminfo_gib()
            disk = shutil.disk_usage("/").free / 1024**3
            cpu = container_cpu()
            cur = cpu_times()
            busy = 1 - (cur[1] - prev[1]) / max(1, cur[0] - prev[0])
            prev = cur
            host_hot = host_hot + 1 if busy > MAX_HOST_BUSY else 0
            prod = {k: v for k, v in cpu.items() if not k.startswith(STAGING_PREFIX)}
            stag = {k: v for k, v in cpu.items() if k.startswith(STAGING_PREFIX)}
            sample = {"ts": time.time(), "load1": round(load1, 2), "cores": cores, "host_busy": round(busy, 3), "mem_avail_gib": round(mem, 1),
                      "disk_free_gib": round(disk, 1), "staging_cpu_pct": round(sum(stag.values()), 1),
                      "prod_cpu_pct": round(sum(prod.values()), 1),
                      "prod_top": sorted(prod.items(), key=lambda kv: -kv[1])[:3]}
            fh.write(json.dumps(sample) + "\n")
            for k, v in prod.items():
                hot[k] = hot.get(k, 0) + 1 if v > limits.get(k, PROD_CPU_PCT_LIMIT) else 0
            reason = None
            if load1 > LOAD_FRACTION * cores:
                reason = f"host load {load1:.1f} > {LOAD_FRACTION} x {cores} cores"
            elif mem < MIN_MEM_GIB:
                reason = f"MemAvailable {mem:.1f} GiB < {MIN_MEM_GIB}"
            elif host_hot >= 3:
                reason = f"host CPU busy {busy:.0%} > {MAX_HOST_BUSY:.0%} for 3 samples"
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
