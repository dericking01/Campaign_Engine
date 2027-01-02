"use client";

import { useEffect, useState } from "react";
import { CheckCircle2, Circle, Loader2 } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtDuration, fmtNumber } from "@/lib/format";
import { cn } from "@/lib/cn";
import type { RunDispatchView, RunProgress, RunProgressStep } from "@/types";
import { Badge, Progress, Section } from "@/components/ui";

const LIVE_STATUSES = ["PENDING", "AUDIENCE_GENERATING", "READY", "SCHEDULED", "RUNNING", "PAUSED"];

function clock(secs: number): string {
  const s = Math.max(0, Math.round(secs));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

/** Ticks once a second so the active step's timer moves between polls. */
function useTick(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

function stepDetail(s: RunProgressStep, p: RunProgress): string | null {
  const d = s.detail as Record<string, number | string | undefined>;
  if (s.key === "breakdown" && p.base_members) return `${fmtNumber(p.base_members)} base members${d.zone ? ` · zone ${d.zone}` : ""}`;
  if (s.key === "select" && d.available != null) return `${fmtNumber(Number(d.available))} available${d.zone ? ` · zone ${d.zone}` : ""}`;
  if (s.key === "snapshot" && p.audience != null) return `${fmtNumber(p.audience)} selected`;
  if (s.key === "publish" && d.total != null) return `${fmtNumber(Number(d.published ?? 0))} of ${fmtNumber(Number(d.total))}`;
  if (s.key === "sending" && d.total != null) return `${fmtNumber(Number(d.done ?? 0))} of ${fmtNumber(Number(d.total))} processed`;
  if (s.key === "sending" && d.queued != null) return `${fmtNumber(Number(d.queued))} queued${d.init_seconds != null ? ` · initialised in ${fmtDuration(Number(d.init_seconds))}` : ""}`;
  return null;
}

const DISPATCH_STATE: Record<string, { label: string; tone: "info" | "success" | "warning" | "neutral" | "danger" }> = {
  preparing: { label: "Preparing audience", tone: "info" },
  waiting_schedule: { label: "Waiting for its start", tone: "neutral" },
  waiting_worker: { label: "Waiting for a worker", tone: "warning" },
  initialising: { label: "Initialising", tone: "info" },
  dispatching: { label: "Dispatching", tone: "success" },
  blocked: { label: "Blocked", tone: "danger" },
  paused: { label: "Paused", tone: "warning" },
  completed: { label: "Completed", tone: "neutral" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

const COUNT_LABELS: [string, string][] = [
  ["QUEUED", "Queued"], ["SUBMITTING", "Submitting"], ["RETRYING", "Retrying"], ["SENT", "Sent"],
  ["SUPPRESSED", "Suppressed"], ["FAILED_UNCONFIRMED", "Unconfirmed"], ["DEAD", "Failed"], ["CANCELLED", "Cancelled"],
];

function tps(v: number | null | undefined): string {
  return v == null ? "-" : `${fmtNumber(v, v < 10 ? 1 : 0)} TPS`;
}

/** Dispatch state, share of the channel, actual rate and finish estimate. */
function DispatchSummary({ d, counts }: { d: RunDispatchView; counts?: Record<string, number> }) {
  const st = DISPATCH_STATE[d.state] ?? { label: d.state, tone: "neutral" as const };
  const dispatching = d.state === "dispatching" || d.state === "blocked";
  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface-sunken/40 p-3" data-testid="dispatch-summary">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <Badge dot tone={st.tone}>{st.label}</Badge>
        {d.waiting_seconds != null && (
          <span className="text-ink-muted" data-tabular>for {clock(d.waiting_seconds)}</span>
        )}
        {d.reason && <span className="text-ink-muted">{d.reason}</span>}
      </div>
      {dispatching && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12px] sm:grid-cols-4" data-tabular>
          <div><dt className="text-ink-faint">Sending now</dt><dd className="text-ink">{tps(d.tps)}</dd></div>
          <div>
            <dt className="text-ink-faint">Fair share</dt>
            <dd className="text-ink">
              {tps(d.share_tps)}
              {d.capacity_tps != null && d.runs_sharing != null && (
                <span className="text-ink-muted"> of {tps(d.capacity_tps)} · {d.runs_sharing} run{d.runs_sharing === 1 ? "" : "s"}</span>
              )}
            </dd>
          </div>
          <div><dt className="text-ink-faint">Remaining</dt><dd className="text-ink">{fmtNumber(d.remaining)}</dd></div>
          <div><dt className="text-ink-faint">Finishes in</dt><dd className="text-ink">{d.eta_seconds != null ? `~${fmtDuration(d.eta_seconds)}` : "-"}</dd></div>
        </dl>
      )}
      {counts && Object.keys(counts).length > 0 && (
        <p className="text-[12px] text-ink-muted" data-tabular>
          {COUNT_LABELS.filter(([k]) => counts[k]).map(([k, l]) => `${l} ${fmtNumber(counts[k])}`).join(" · ")}
        </p>
      )}
    </div>
  );
}

/** Live step-by-step view of a run's preparation (audience build, message
 * queueing, hand-off to the dispatchers) and sending. Polls every 3 s while
 * the run is live. The audience steps are single database statements, so
 * they show elapsed time (and an estimate from earlier large runs) rather
 * than a percentage. */
export function RunPreparationProgress({ runId, status }: { runId: number; status: string }) {
  const live = LIVE_STATUSES.includes(status);
  const res = useResource(() => api.runProgress(runId), [runId], { intervalMs: live ? 3000 : undefined });
  const p = res.data;
  const now = useTick(live);
  if (!p) return null;

  // Seconds since the server answered, so timers keep moving between polls.
  const drift = Math.max(0, now / 1000 - p.updated_at);
  const active = p.steps.find((s) => s.state === "active");
  const doneCount = p.steps.filter((s) => s.state === "done").length;
  const building = p.status === "PENDING" || p.status === "AUDIENCE_GENERATING";
  const estimate = p.audience_build_estimate?.seconds;
  const buildElapsed = p.audience_build_seconds != null ? p.audience_build_seconds + drift : null;

  return (
    <Section
      title="Preparation & sending progress"
      description="Live view of what the engine is doing for this run. Updates every few seconds."
    >
      <div className="space-y-4" data-testid="run-progress">
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <Badge dot tone={active ? "info" : "neutral"}>
            {active ? active.label : p.status}
          </Badge>
          <span className="text-ink-muted" data-tabular>
            Step {Math.min(doneCount + (active ? 1 : 0), p.steps.length)} of {p.steps.length}
          </span>
          {building && buildElapsed != null && (
            <span className="text-ink-muted" data-tabular data-testid="build-elapsed">
              · audience build running for {clock(buildElapsed)}
              {estimate ? ` · usually about ${fmtDuration(estimate)} for a base this size` : ""}
            </span>
          )}
        </div>

        {p.dispatch && (
          <DispatchSummary
            d={p.dispatch}
            counts={(p.steps.find((s) => s.key === "sending")?.detail as { by_status?: Record<string, number> } | undefined)?.by_status}
          />
        )}

        {active && (active.pct != null ? (
          <Progress value={active.pct} label={active.label} />
        ) : building && estimate && buildElapsed != null ? (
          <Progress value={Math.min(95, (buildElapsed / estimate) * 100)} label={`${active.label} (estimate)`} />
        ) : (
          <div className="h-2 overflow-hidden rounded-full bg-surface-sunken" role="progressbar" aria-label={`${active.label} (in progress)`} aria-busy="true">
            <div className="h-full w-1/3 animate-indeterminate motion-reduce:animate-none rounded-full bg-accent" />
          </div>
        ))}

        <ol className="space-y-1.5" data-testid="run-progress-steps">
          {p.steps.map((s) => {
            const secs = s.seconds != null ? s.seconds + (s.state === "active" ? drift : 0) : null;
            const detail = stepDetail(s, p);
            return (
              <li key={s.key} className="flex items-center gap-2.5 text-[13px]" data-state={s.state}>
                {s.state === "done" ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-success" aria-hidden="true" />
                ) : s.state === "active" ? (
                  <Loader2 className="h-4 w-4 shrink-0 animate-spin text-accent" aria-hidden="true" />
                ) : (
                  <Circle className="h-4 w-4 shrink-0 text-ink-faint" aria-hidden="true" />
                )}
                <span className={cn("min-w-0 flex-1 truncate", s.state === "pending" ? "text-ink-faint" : "text-ink", s.state === "active" && "font-medium")}>
                  {s.label}
                  {detail && <span className="ml-2 text-ink-muted">{detail}</span>}
                </span>
                <span className="shrink-0 text-[12px] text-ink-faint" data-tabular>
                  {s.state === "active" && s.pct != null ? `${s.pct}% · ` : ""}
                  {secs != null ? clock(secs) : s.state === "done" ? "done" : ""}
                </span>
              </li>
            );
          })}
        </ol>

        {p.live_query && (
          <p className="text-[12px] text-ink-faint" data-testid="live-query">
            The database is working on this step now ({clock(p.live_query.seconds + drift)} so far
            {p.live_query.waiting_on ? `, waiting on ${p.live_query.waiting_on}` : ""}). It is one large database statement, so it
            reports no percentage until it finishes.
          </p>
        )}
        {building && !p.live_query && p.status === "AUDIENCE_GENERATING" && (
          <p className="text-[12px] text-warning-ink">No audience query is running in the database at this moment. If this lasts more than a minute, check the audience worker.</p>
        )}
        {p.status_reason && <p className="text-[12px] text-warning-ink">{p.status_reason}</p>}
      </div>
    </Section>
  );
}
