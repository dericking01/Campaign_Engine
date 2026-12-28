"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, CalendarClock, CheckCircle2, Gauge, Megaphone, Power, Server, XCircle } from "lucide-react";
import { api } from "@/services/api";
import type { DashboardSummary } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Card, CardHeader, EmptyState, Skeleton, Table, TBody, TD, TH, THead, TR } from "@/components/ui";
import { cn } from "@/lib/cn";

function Kpi({ label, value, tone }: { label: string; value: string; tone?: "warn" | "bad" }) {
  return (
    <div className={cn("rounded-lg border px-4 py-3", tone === "bad" ? "border-red-200 bg-red-50" : tone === "warn" ? "border-amber-200 bg-amber-50" : "border-line bg-surface-subtle")}>
      <p className="text-[11.5px] uppercase tracking-wide text-ink-faint">{label}</p>
      <p className="mt-1 text-[20px] font-semibold leading-none text-ink">{value}</p>
    </div>
  );
}

export default function DashboardPage() {
  const [d, setD] = useState<DashboardSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const poll = () => api.dashboard().then((x) => { setD(x); setError(null); }).catch(() => setError("Could not reach the control-plane API"));
    poll();
    const t = setInterval(poll, 5000);
    return () => clearInterval(t);
  }, []);

  const g = d?.throughput?.GLOBAL;
  const m = d?.messages_today ?? {};
  const running = d?.runs_today.filter((r) => r.status === "RUNNING").length ?? 0;
  const completed = d?.runs_today.filter((r) => r.status === "COMPLETED").length ?? 0;
  const unhealthy = d?.workers.filter((w) => !w.healthy) ?? [];
  const stale = d?.projection_freshness.filter((p) => !p.fresh) ?? [];

  return (
    <>
      <PageHeader title="Dashboard" description="Today's campaigns, scheduled executions, throughput, health and open exceptions." />
      {error && <div className="mb-4 flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-[13.5px] text-red-700"><XCircle className="h-4 w-4" /> {error}</div>}
      {!d ? (
        <div className="space-y-3"><Skeleton className="h-20 w-full" /><Skeleton className="h-40 w-full" /></div>
      ) : (
        <>
          <div className="mb-5 flex flex-wrap gap-2" data-testid="switches">
            <Badge tone={d.switches.dispatch_enabled ? "success" : "danger"}><Power className="mr-1 inline h-3 w-3" />Dispatch {d.switches.dispatch_enabled ? "ENABLED" : "DISABLED"}</Badge>
            <Badge tone={d.switches.automation_enabled ? "success" : "neutral"}>Automation {d.switches.automation_enabled ? "ENABLED" : "DISABLED"}</Badge>
            {d.campaign_hours && (
              <span data-testid="campaign-hours">
                <Badge tone={d.campaign_hours.dispatch_available ? "success" : "neutral"}>
                  Campaign hours {d.campaign_hours.opens}–{d.campaign_hours.closes} EAT · {d.campaign_hours.open_now ? "OPEN" : "CLOSED"}
                  {d.campaign_hours.dispatch_available ? " · dispatching allowed" : " · no dispatch now"}
                </Badge>
              </span>
            )}
            <span className="text-[12px] text-ink-faint">Scheduler clock {new Date(d.automation_clock).toLocaleString("en-GB", { timeZone: "Africa/Dar_es_Salaam" })} EAT</span>
          </div>

          <div className="grid grid-cols-2 gap-3 lg:grid-cols-6" data-testid="kpis">
            <Kpi label="Runs today" value={String(d.runs_today.length)} />
            <Kpi label="Running" value={String(running)} />
            <Kpi label="Completed today" value={String(completed)} />
            <Kpi label="Audience today" value={d.audience_today.toLocaleString()} />
            <Kpi label="Accepted today" value={(m.accepted ?? 0).toLocaleString()} />
            <Kpi label="Pending today" value={(m.pending ?? 0).toLocaleString()} />
            <Kpi label="Suppressed today" value={(m.suppressed ?? 0).toLocaleString()} />
            <Kpi label="Failed today" value={(m.failed ?? 0).toLocaleString()} tone={(m.failed ?? 0) > 0 ? "warn" : undefined} />
            <Kpi label="Ambiguous to reconcile (30d)" value={d.unreconciled_ambiguous_30d.toLocaleString()} tone={d.unreconciled_ambiguous_30d > 0 ? "warn" : undefined} />
            <Kpi label="Throughput (10s avg TPS / limit)" value={g?.gateway_requests ? `${g.gateway_requests.avg_10s} / ${g.effective_limit_tps}` : "—"} />
            <Kpi label="Outbox backlog" value={`${d.outbox.unpublished}`} tone={d.outbox.oldest_unpublished_age_s > 300 ? "warn" : undefined} />
            <Kpi label="Open alerts" value={String(d.open_alerts.length)} tone={d.open_alerts.some((a) => a.severity === "CRITICAL") ? "bad" : d.open_alerts.length ? "warn" : undefined} />
          </div>

          <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader title="Today's and active runs" />
              {d.runs_today.length === 0 ? <EmptyState icon={<Megaphone />} title="No runs today" /> : (
                <Table>
                  <THead><TR><TH>Run</TH><TH>Campaign</TH><TH>Trigger</TH><TH>Status</TH></TR></THead>
                  <TBody>{d.runs_today.map((r) => (
                    <TR key={r.id}><TD><a className="text-brand-700 underline" href={`/runs?run=${r.id}`}>#{r.id}</a></TD><TD>{r.campaign_name}</TD><TD>{r.trigger}</TD><TD><Badge>{r.status}</Badge></TD></TR>
                  ))}</TBody>
                </Table>
              )}
            </Card>
            <Card>
              <CardHeader title="Scheduled" description={d.next_execution ? `Next: ${d.next_execution.campaign_name} on ${d.next_execution.next_date} (${d.next_execution.window})` : "No active schedules"} />
              {d.scheduled.length === 0 ? <EmptyState icon={<CalendarClock />} title="Nothing scheduled" /> : (
                <ul className="space-y-1.5 text-[12.5px]">{d.scheduled.map((s) => (
                  <li key={s.schedule_id} className="flex justify-between gap-2"><span className="truncate">{s.campaign_name}</span>
                    <span className="shrink-0 text-ink-faint">{s.next_date} {s.window} {s.authorised ? "" : "· not authorised"}</span></li>
                ))}</ul>
              )}
            </Card>
          </div>

          <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-3">
            <Card>
              <CardHeader title="Open alerts" />
              {d.open_alerts.length === 0 ? <p className="flex items-center gap-2 text-[13px] text-ink-muted"><CheckCircle2 className="h-4 w-4 text-lime-600" /> No open alerts</p> : (
                <ul className="space-y-2" data-testid="open-alerts">{d.open_alerts.map((a) => (
                  <li key={a.id} className="flex gap-2 text-[12.5px]"><AlertTriangle className={cn("mt-0.5 h-4 w-4 shrink-0", a.severity === "CRITICAL" ? "text-red-500" : "text-amber-500")} />
                    <span>{a.summary}<br /><span className="text-ink-faint">since {new Date(a.first_seen_at).toLocaleString()}</span></span></li>
                ))}</ul>
              )}
            </Card>
            <Card>
              <CardHeader title="Workers" description={unhealthy.length ? `${unhealthy.length} unhealthy` : "All heartbeating"} />
              <div className="grid grid-cols-2 gap-1.5 text-[12px]">{d.workers.map((w) => (
                <span key={`${w.worker_type}-${w.host}`} className="flex items-center gap-1.5">
                  {w.healthy ? <CheckCircle2 className="h-3.5 w-3.5 text-lime-600" /> : <XCircle className="h-3.5 w-3.5 text-red-500" />}{w.worker_type}
                </span>
              ))}</div>
            </Card>
            <Card>
              <CardHeader title="Subscriber projection" description={stale.length ? "STALE - generation and dispatch blocked" : "Fresh"} />
              <ul className="space-y-1 text-[12.5px]">{d.projection_freshness.map((p) => (
                <li key={p.product_code} className="flex justify-between"><span>{p.product_code}</span>
                  <Badge tone={p.fresh ? "success" : "danger"}>{p.age_hours != null ? `${p.age_hours} h` : "never"}</Badge></li>
              ))}</ul>
              <div className="mt-4 flex items-center gap-2 border-t border-line pt-3 text-[12px] text-ink-faint">
                <Gauge className="h-4 w-4" /><Server className="h-4 w-4" /> Limits: {Object.entries(d.throughput).filter(([, v]) => v?.limit_tps).map(([k, v]) => `${k} ${v.effective_limit_tps}/${v.limit_tps}`).join(" · ")}
              </div>
            </Card>
          </div>
        </>
      )}
    </>
  );
}
