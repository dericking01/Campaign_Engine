"use client";

import { CalendarClock } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtDate, fmtDateTime, relativeTime } from "@/lib/format";
import { Badge, Card, CardHeader, Progress, type BadgeTone } from "@/components/ui";
import type { UpcomingRun, UpcomingRunState } from "@/types";

/** Run statuses whose stage is worth showing live in the runs table. */
export const LIVE_RUN_STATUSES = ["PENDING", "AUDIENCE_GENERATING", "READY", "SCHEDULED", "RUNNING", "PAUSED"];
export const PREPARING_STATUSES = ["PENDING", "AUDIENCE_GENERATING"];

export const RUN_STATUS_LABEL: Record<string, string> = {
  PENDING: "Preparing",
  AUDIENCE_GENERATING: "Preparing audience",
  READY: "Ready to start",
  SCHEDULED: "Scheduled",
  RUNNING: "Running",
  PAUSED: "Paused",
  COMPLETED: "Completed",
  STOPPED: "Stopped",
  FAILED: "Failed",
  CANCELLED: "Cancelled",
};

export const RUN_STATUS_TONE: Record<string, BadgeTone> = {
  PENDING: "info",
  AUDIENCE_GENERATING: "info",
  READY: "accent",
  SCHEDULED: "accent",
  RUNNING: "brand",
  PAUSED: "warning",
  COMPLETED: "success",
  STOPPED: "neutral",
  FAILED: "danger",
  CANCELLED: "neutral",
};

/** Runs table cell: the step the engine is on now, with progress. Polls
 * every 3 s while the run is live. */
export function RunStageCell({ runId, status }: { runId: number; status: string }) {
  const live = LIVE_RUN_STATUSES.includes(status);
  const res = useResource(live ? () => api.runProgress(runId) : null, [runId, live], { intervalMs: live ? 3000 : undefined });
  if (!live) return <span className="text-ink-faint">—</span>;
  const p = res.data;
  if (!p) return <span className="text-[12px] text-ink-faint">…</span>;
  const idx = p.steps.findIndex((s) => s.state === "active");
  const active = idx >= 0 ? p.steps[idx] : null;
  const done = p.steps.filter((s) => s.state === "done").length;
  const stepNo = Math.min(idx >= 0 ? idx + 1 : done, p.steps.length);
  return (
    <div className="min-w-[220px] max-w-[320px]" data-testid={`run-stage-${runId}`}>
      <p className="truncate text-[12.5px] font-medium text-ink" title={active?.label}>
        {active ? active.label : RUN_STATUS_LABEL[p.status] ?? p.status}
      </p>
      <div className="mt-1 flex items-center gap-2">
        <Progress
          className="flex-1"
          value={active?.pct != null ? active.pct : (stepNo / p.steps.length) * 100}
          label={active ? `${active.label}${active.pct != null ? ` ${active.pct}%` : ""}` : p.status}
        />
        <span className="shrink-0 text-[11.5px] text-ink-faint" data-tabular>
          {active?.pct != null ? `${active.pct}%` : `step ${stepNo}/${p.steps.length}`}
        </span>
      </div>
    </div>
  );
}

const UPCOMING: Record<UpcomingRunState, { label: string; tone: BadgeTone }> = {
  WAITING: { label: "Waiting", tone: "neutral" },
  PREPARING: { label: "Preparing now", tone: "info" },
  NEEDS_APPROVAL: { label: "Needs approval", tone: "warning" },
  WILL_BE_MISSED: { label: "Start missed", tone: "warning" },
  SKIPPED: { label: "Skipped today", tone: "danger" },
  DEFERRED: { label: "Deferred", tone: "warning" },
};

const time = (iso: string) => new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Africa/Dar_es_Salaam" });

function whatNext(u: UpcomingRun): string {
  switch (u.state) {
    case "WAITING":
      return `Audience preparation starts ${fmtDateTime(u.prepare_at)} (${relativeTime(u.prepare_at)}); sending ${time(u.window_start)}–${time(u.window_end)}.`;
    case "PREPARING":
      return "Preparation time has passed; the run appears in the table below within a minute.";
    case "NEEDS_APPROVAL":
      return `Will not be prepared until approved with automation (${u.detail}).`;
    case "WILL_BE_MISSED":
      return `Today's start was missed: ${u.detail}. Turn on "Catch up a missed start" in its schedule and re-approve to run it today.`;
    default:
      return `${u.detail ?? ""}${u.following_date ? ` · next date ${fmtDate(u.following_date)}` : u.schedule_type === "ONE_TIME" ? " · one-time schedule, no further date" : ""}`;
  }
}

/** Scheduled campaigns that have no run yet, and why. */
export function UpcomingRunsCard() {
  const res = useResource(() => api.upcomingRuns(), [], { intervalMs: 15_000 });
  const rows = res.data?.upcoming ?? [];
  if (!res.data || rows.length === 0) return null;
  return (
    <Card className="mb-6">
      <CardHeader
        icon={<CalendarClock />}
        eyebrow="Before a run exists"
        title="Scheduled, not prepared yet"
        description="A scheduled campaign gets its run when the scheduler prepares it, a few minutes before its window opens. Until then it is listed here."
      />
      <ul className="divide-y divide-line" data-testid="upcoming-runs">
        {rows.map((u) => (
          <li key={u.schedule_id} className="flex flex-wrap items-start gap-x-4 gap-y-1 py-3 text-[13px]" data-testid={`upcoming-${u.campaign_id}`}>
            <div className="min-w-[220px] flex-1">
              <p className="font-medium text-ink">{u.campaign_name}</p>
              <p className="text-[12px] text-ink-muted">
                {u.channels.join(", ")} · {u.schedule_type.replace(/_/g, " ").toLowerCase()} · {fmtDate(u.date)}
              </p>
            </div>
            <Badge tone={UPCOMING[u.state].tone} dot>
              {UPCOMING[u.state].label}
            </Badge>
            <p className="basis-full text-[12.5px] text-ink-muted sm:basis-auto sm:flex-[2]">{whatNext(u)}</p>
          </li>
        ))}
      </ul>
    </Card>
  );
}
