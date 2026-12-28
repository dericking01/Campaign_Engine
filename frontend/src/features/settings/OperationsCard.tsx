"use client";

import { useCallback, useEffect, useState } from "react";
import { Clock, Power } from "lucide-react";
import { api, ApiError } from "@/services/api";
import type { AlertItem, ScheduleExecution, SystemSettings } from "@/types";
import { Alert, Badge, Button, Card, CardHeader, Input, Table, TBody, TD, TH, THead, TR } from "@/components/ui";

/** Master kill switches (dispatch, automation), the staging-only
 * scheduler clock, open/resolved alerts and the automation decision log. */
export function OperationsCard({ canConfigure }: { canConfigure: boolean }) {
  const [s, setS] = useState<SystemSettings | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [execs, setExecs] = useState<ScheduleExecution[]>([]);
  const [reason, setReason] = useState("");
  const [offsetH, setOffsetH] = useState("0");
  const [msg, setMsg] = useState<{ text: string; tone: "success" | "error" } | null>(null);

  const refresh = useCallback(() => {
    api.systemSettings().then((x) => { setS(x); setOffsetH(String((x.clock_offset_seconds || 0) / 3600)); }).catch(() => setS(null));
    api.alerts(true).then(setAlerts).catch(() => setAlerts([]));
    api.automationExecutions(30).then(setExecs).catch(() => setExecs([]));
  }, []);
  useEffect(() => { refresh(); }, [refresh]);

  async function run(fn: () => Promise<unknown>, ok: string) {
    setMsg(null);
    try {
      await fn();
      setMsg({ text: ok, tone: "success" });
      refresh();
    } catch (err) {
      setMsg({ text: err instanceof ApiError ? err.message : "Request failed", tone: "error" });
    }
  }

  if (!s) return null;
  const sw = (key: "dispatch_enabled" | "automation_enabled", label: string) => (
    <div className="flex items-center justify-between rounded-lg border border-line px-4 py-3" data-testid={`switch-${key}`}>
      <div>
        <p className="text-[13px] font-medium text-ink"><Power className="mr-1 inline h-4 w-4" />{label}</p>
        <Badge tone={s.switches[key] ? "success" : "danger"}>{s.switches[key] ? "ENABLED" : "DISABLED"}</Badge>
      </div>
      {canConfigure && (
        <Button size="sm" variant={s.switches[key] ? "danger" : "primary"}
          onClick={() => run(() => api.setSwitch(key, !s.switches[key], reason), `${label} ${s.switches[key] ? "disabled" : "enabled"}.`)}>
          {s.switches[key] ? "Disable" : "Enable"}
        </Button>
      )}
    </div>
  );

  return (
    <Card className="mt-5">
      <CardHeader title="Operations" description={`Environment: ${s.environment} · TPS safety margin ${s.tps_safety_margin_pct}% · projection max age ${s.projection_max_age_hours} h`} />
      {msg && <Alert tone={msg.tone} className="mb-3">{msg.text}</Alert>}
      {s.campaign_hours && (
        <Alert tone={s.campaign_hours.open_now ? "info" : "warning"} className="mb-3">
          <span data-testid="campaign-hours">
            Mandatory campaign hours: {s.campaign_hours.opens}–{s.campaign_hours.closes} EAT, every day (fixed; campaigns may only use narrower windows).
            Now {s.campaign_hours.open_now ? "OPEN" : "CLOSED"}
            {s.campaign_hours.next_change ? ` until ${new Date(s.campaign_hours.next_change).toLocaleString("en-GB", { timeZone: "Africa/Dar_es_Salaam" })} EAT` : ""}.
            {" "}Customer dispatch is {s.campaign_hours.dispatch_available ? "available now" : "not available now"}.
          </span>
        </Alert>
      )}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {sw("dispatch_enabled", "Customer dispatch (all gateway submissions)")}
        {sw("automation_enabled", "Automatic scheduling")}
      </div>
      {canConfigure && <div className="mt-3"><Input label="Reason for switch change (required, audited)" value={reason} onChange={(e) => setReason(e.target.value)} /></div>}

      {s.environment !== "production" && canConfigure && (
        <div className="mt-4 rounded-lg border border-dashed border-amber-300 bg-amber-50/40 p-3">
          <p className="mb-2 text-[12.5px] text-ink"><Clock className="mr-1 inline h-4 w-4" />Staging test clock - scheduler time {new Date(s.automation_clock).toLocaleString("en-GB", { timeZone: "Africa/Dar_es_Salaam" })} EAT</p>
          <div className="flex flex-wrap items-end gap-2">
            <div className="w-40"><Input label="Offset (hours)" type="number" value={offsetH} onChange={(e) => setOffsetH(e.target.value)} /></div>
            <Button size="sm" variant="outline" onClick={() => run(() => api.setClockOffset(Number(offsetH) * 3600), "Clock offset set.")}>Set offset</Button>
            <Button size="sm" variant="outline" onClick={() => run(() => api.automationTick(), "Scheduler tick executed.")}>Run scheduler tick now</Button>
          </div>
        </div>
      )}

      <p className="mb-1 mt-5 text-[12px] font-semibold uppercase tracking-wide text-ink-faint">Alerts</p>
      {alerts.length === 0 ? <p className="text-[12.5px] text-ink-faint">No alerts recorded.</p> : (
        <Table>
          <THead><TR><TH>Severity</TH><TH>Alert</TH><TH>First seen</TH><TH>State</TH></TR></THead>
          <TBody>{alerts.slice(0, 30).map((a) => (
            <TR key={a.id}><TD><Badge tone={a.severity === "CRITICAL" ? "danger" : "warning"}>{a.severity}</Badge></TD><TD className="text-[12.5px]">{a.summary}</TD>
              <TD className="text-[12px]">{new Date(a.first_seen_at).toLocaleString()}</TD><TD>{a.resolved_at ? <Badge tone="success">RESOLVED</Badge> : <Badge tone="danger">OPEN</Badge>}</TD></TR>
          ))}</TBody>
        </Table>
      )}

      <p className="mb-1 mt-5 text-[12px] font-semibold uppercase tracking-wide text-ink-faint">Automation decisions</p>
      {execs.length === 0 ? <p className="text-[12.5px] text-ink-faint">No scheduler decisions yet.</p> : (
        <Table>
          <THead><TR><TH>When</TH><TH>Campaign</TH><TH>Date</TH><TH>Decision</TH><TH>Detail</TH></TR></THead>
          <TBody>{execs.map((e, i) => (
            <TR key={i}><TD className="text-[12px]">{new Date(e.created_at).toLocaleString()}</TD><TD>{e.campaign_name}</TD><TD>{e.planned_date}</TD>
              <TD><Badge>{e.action}</Badge></TD><TD className="text-[12px] text-ink-muted">{e.detail ?? ""}</TD></TR>
          ))}</TBody>
        </Table>
      )}
    </Card>
  );
}
