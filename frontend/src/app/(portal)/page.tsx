"use client";

import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  BellRing,
  CalendarClock,
  CheckCircle2,
  Clock,
  Gauge,
  Megaphone,
  Power,
  Server,
  XCircle,
} from "lucide-react";
import { api } from "@/services/api";
import type { DashboardSummary } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Card, CardHeader, EmptyState, ErrorState, SkeletonTiles, StatTile } from "@/components/ui";
import { fmtDate, fmtDateTime, fmtNumber, relativeTime } from "@/lib/format";
import { useResource } from "@/lib/hooks";
import { cn } from "@/lib/cn";

function SwitchPill({ on, label, offTone = "danger" }: { on: boolean; label: string; offTone?: "danger" | "neutral" }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-[12.5px] font-medium",
        on
          ? "border-success/30 bg-success-soft text-success-ink"
          : offTone === "danger"
            ? "border-danger/30 bg-danger-soft text-danger-ink"
            : "border-line-strong bg-surface-sunken text-ink-muted"
      )}
    >
      <Power className="h-3.5 w-3.5" aria-hidden="true" />
      {label} {on ? "ENABLED" : "DISABLED"}
    </span>
  );
}

export default function DashboardPage() {
  const r = useResource<DashboardSummary>(() => api.dashboard(), [], { intervalMs: 5000 });
  const d = r.data;

  const g = d?.throughput?.GLOBAL;
  const m = d?.messages_today ?? {};
  const running = d?.runs_today.filter((x) => x.status === "RUNNING").length ?? 0;
  const completed = d?.runs_today.filter((x) => x.status === "COMPLETED").length ?? 0;
  const unhealthy = d?.workers.filter((w) => !w.healthy) ?? [];
  const stale = d?.projection_freshness.filter((p) => !p.fresh) ?? [];
  const critical = d?.open_alerts.some((a) => a.severity === "CRITICAL") ?? false;

  return (
    <>
      <PageHeader
        eyebrow="Overview"
        title="Dashboard"
        description="Today's campaigns, scheduled executions, throughput, health and open exceptions."
        meta={d ? <span>Live · refreshes every 5 s</span> : undefined}
      />

      {r.error && d && (
        <div className="mb-4 flex items-center gap-2 rounded-xl border border-danger/25 bg-danger-soft px-4 py-2.5 text-[13px] text-danger-ink" role="alert">
          <XCircle className="h-4 w-4" aria-hidden="true" /> Could not refresh — showing the last data received.
        </div>
      )}

      {!d ? (
        r.error ? (
          <Card>
            <ErrorState error={r.error} onRetry={r.reload} />
          </Card>
        ) : (
          <div className="space-y-5">
            <SkeletonTiles count={4} />
            <SkeletonTiles count={8} />
          </div>
        )
      ) : (
        <>
          {/* Hero: control state */}
          <Card className="relative mb-6 overflow-hidden">
            <div
              className="pointer-events-none absolute -right-24 -top-24 h-64 w-64 rounded-full bg-highlight/15 blur-3xl"
              aria-hidden="true"
            />
            <div className="relative flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
              <div className="min-w-0">
                <p className="eyebrow mb-2">Control state</p>
                <div className="flex flex-wrap items-center gap-2" data-testid="switches">
                  <SwitchPill on={d.switches.dispatch_enabled} label="Dispatch" />
                  <SwitchPill on={d.switches.automation_enabled} label="Automation" offTone="neutral" />
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
                {d.campaign_hours && (
                  <div data-testid="campaign-hours" className="min-w-0">
                    <p className="text-[12px] text-ink-faint">Campaign hours (EAT)</p>
                    <p className="mt-0.5 flex flex-wrap items-center gap-2 text-[14px] font-semibold text-ink">
                      {d.campaign_hours.opens}–{d.campaign_hours.closes}
                      <Badge tone={d.campaign_hours.open_now ? "success" : "neutral"} dot>
                        {d.campaign_hours.open_now ? "OPEN" : "CLOSED"}
                      </Badge>
                      <span className="text-[12px] font-normal text-ink-muted">
                        {d.campaign_hours.dispatch_available ? "dispatching allowed" : "no dispatch now"}
                      </span>
                    </p>
                  </div>
                )}
                <div>
                  <p className="text-[12px] text-ink-faint">Scheduler clock</p>
                  <p className="mt-0.5 flex items-center gap-1.5 text-[14px] font-semibold text-ink" data-tabular>
                    <Clock className="h-3.5 w-3.5 text-ink-faint" aria-hidden="true" />
                    {fmtDateTime(d.automation_clock)} EAT
                  </p>
                </div>
              </div>
            </div>
          </Card>

          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6" data-testid="kpis">
            <StatTile label="Runs today" value={fmtNumber(d.runs_today.length)} icon={<Megaphone />} />
            <StatTile label="Running" value={fmtNumber(running)} tone={running ? "accent" : "default"} />
            <StatTile label="Completed today" value={fmtNumber(completed)} />
            <StatTile label="Audience today" value={fmtNumber(d.audience_today)} />
            <StatTile label="Accepted today" value={fmtNumber(m.accepted ?? 0)} hint="Accepted by the gateway" tone="success" />
            <StatTile label="Pending today" value={fmtNumber(m.pending ?? 0)} />
            <StatTile label="Suppressed today" value={fmtNumber(m.suppressed ?? 0)} />
            <StatTile label="Failed today" value={fmtNumber(m.failed ?? 0)} tone={(m.failed ?? 0) > 0 ? "warning" : "default"} />
            <StatTile
              label="Ambiguous to reconcile (30d)"
              value={fmtNumber(d.unreconciled_ambiguous_30d)}
              tone={d.unreconciled_ambiguous_30d > 0 ? "warning" : "default"}
            />
            <StatTile
              label="Throughput (10 s avg / limit)"
              value={g?.gateway_requests ? `${fmtNumber(g.gateway_requests.avg_10s, 1)} / ${fmtNumber(g.effective_limit_tps)}` : "—"}
              hint="Gateway requests per second"
              icon={<Gauge />}
            />
            <StatTile
              label="Outbox backlog"
              value={fmtNumber(d.outbox.unpublished)}
              hint={d.outbox.unpublished ? `oldest ${fmtNumber(d.outbox.oldest_unpublished_age_s)} s` : undefined}
              tone={d.outbox.oldest_unpublished_age_s > 300 ? "warning" : "default"}
            />
            <StatTile
              label="Open alerts"
              value={fmtNumber(d.open_alerts.length)}
              tone={critical ? "danger" : d.open_alerts.length ? "warning" : "default"}
              icon={<BellRing />}
            />
          </div>

          <div className="mt-6 grid grid-cols-1 gap-5 lg:grid-cols-3">
            <Card className="lg:col-span-2" padded={false}>
              <div className="p-5 pb-0 sm:p-6 sm:pb-0">
                <CardHeader
                  title="Today's and active runs"
                  action={
                    <Link href="/runs" className="focus-ring inline-flex items-center gap-1 rounded text-[13px] font-medium text-accent-ink hover:underline">
                      Execution monitor <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </Link>
                  }
                />
              </div>
              {d.runs_today.length === 0 ? (
                <EmptyState icon={<Megaphone />} title="No runs today" compact />
              ) : (
                <ul className="divide-y divide-line border-t border-line">
                  {d.runs_today.map((x) => (
                    <li key={x.id}>
                      <Link
                        href={`/runs?run=${x.id}`}
                        className="focus-ring flex items-center gap-3 px-5 py-3 transition-colors hover:bg-surface-subtle sm:px-6"
                      >
                        <span className="w-14 shrink-0 font-mono text-[12.5px] text-ink-faint">#{x.id}</span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[13.5px] font-medium text-ink">{x.campaign_name}</span>
                          <span className="block text-[12px] text-ink-faint">
                            {x.trigger === "SCHEDULE" ? "Scheduler" : x.trigger}
                            {x.started_at ? ` · started ${fmtDateTime(x.started_at)}` : ""}
                          </span>
                        </span>
                        <Badge dot>{x.status}</Badge>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <Card>
              <CardHeader
                title="Scheduled"
                icon={<CalendarClock />}
                description={
                  d.next_execution
                    ? `Next: ${d.next_execution.campaign_name} on ${fmtDate(d.next_execution.next_date)} (${d.next_execution.window})`
                    : "No active schedules"
                }
                action={
                  <Link href="/planner" className="focus-ring rounded text-[13px] font-medium text-accent-ink hover:underline">
                    Planner
                  </Link>
                }
              />
              {d.scheduled.length === 0 ? (
                <EmptyState icon={<CalendarClock />} title="Nothing scheduled" compact />
              ) : (
                <ul className="space-y-2.5">
                  {d.scheduled.map((s) => (
                    <li key={s.schedule_id} className="flex items-start justify-between gap-3 text-[13px]">
                      <span className="min-w-0 truncate text-ink">{s.campaign_name}</span>
                      <span className="shrink-0 text-right text-[12px] text-ink-faint" data-tabular>
                        {fmtDate(s.next_date)} · {s.window}
                        {!s.authorised && (
                          <span className="ml-1.5">
                            <Badge tone="warning">not authorised</Badge>
                          </span>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-3">
            <Card>
              <CardHeader
                title="Open alerts"
                icon={<BellRing />}
                action={
                  <Link href="/alerts" className="focus-ring rounded text-[13px] font-medium text-accent-ink hover:underline">
                    All alerts
                  </Link>
                }
              />
              {d.open_alerts.length === 0 ? (
                <p className="flex items-center gap-2 text-[13px] text-ink-muted">
                  <CheckCircle2 className="h-4 w-4 text-success" aria-hidden="true" /> No open alerts
                </p>
              ) : (
                <ul className="space-y-3" data-testid="open-alerts">
                  {d.open_alerts.map((a) => (
                    <li key={a.id} className="flex gap-2.5 text-[13px]">
                      <AlertTriangle
                        className={cn("mt-0.5 h-4 w-4 shrink-0", a.severity === "CRITICAL" ? "text-danger" : "text-warning")}
                        aria-hidden="true"
                      />
                      <span className="min-w-0">
                        <span className="sr-only">{a.severity}: </span>
                        <span className="text-ink">{a.summary}</span>
                        <span className="block text-[12px] text-ink-faint">since {fmtDateTime(a.first_seen_at)} · {relativeTime(a.first_seen_at)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <Card>
              <CardHeader
                title="Workers"
                icon={<Server />}
                description={unhealthy.length ? `${unhealthy.length} unhealthy` : "All heartbeating"}
              />
              {d.workers.length === 0 ? (
                <p className="text-[13px] text-ink-muted">No worker heartbeats recorded.</p>
              ) : (
                <ul className="grid grid-cols-1 gap-2 text-[12.5px] sm:grid-cols-2">
                  {d.workers.map((w) => (
                    <li key={`${w.worker_type}-${w.host}`} className="flex items-center gap-2" title={`${w.host ?? "unknown host"} · ${w.age_s}s ago`}>
                      {w.healthy ? (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-success" aria-label="healthy" />
                      ) : (
                        <XCircle className="h-3.5 w-3.5 shrink-0 text-danger" aria-label="unhealthy" />
                      )}
                      <span className="truncate text-ink">{w.worker_type}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <Card>
              <CardHeader
                title="Subscriber projection"
                description={stale.length ? "STALE — generation and dispatch blocked" : "Fresh"}
              />
              <ul className="space-y-2 text-[13px]">
                {d.projection_freshness.map((p) => (
                  <li key={p.product_code} className="flex items-center justify-between gap-2">
                    <span className="truncate text-ink">{p.product_code}</span>
                    <Badge tone={p.fresh ? "success" : "danger"}>{p.age_hours != null ? `${p.age_hours} h` : "never"}</Badge>
                  </li>
                ))}
              </ul>
              <div className="mt-4 border-t border-line pt-3">
                <p className="mb-1.5 flex items-center gap-1.5 text-[12px] font-medium text-ink-muted">
                  <Gauge className="h-3.5 w-3.5" aria-hidden="true" /> Throughput limits (effective / configured TPS)
                </p>
                <ul className="flex flex-wrap gap-1.5">
                  {Object.entries(d.throughput)
                    .filter(([, v]) => v?.limit_tps)
                    .map(([k, v]) => (
                      <li key={k}>
                        <Badge tone="neutral">
                          {k} {fmtNumber(v.effective_limit_tps)}/{fmtNumber(v.limit_tps)}
                        </Badge>
                      </li>
                    ))}
                </ul>
              </div>
            </Card>
          </div>
        </>
      )}
    </>
  );
}
