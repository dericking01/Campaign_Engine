"use client";

import { useCallback, useEffect, useState } from "react";
import { Download, RotateCcw, Scale } from "lucide-react";
import { api, ApiError, downloadFile } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { Counts, RunReport, UnconfirmedItem } from "@/types";
import { Alert, Badge, Button, Checkbox, Input, Select, Table, TBody, TD, TH, THead, TR } from "@/components/ui";

const fmtEta = (s: number | null) =>
  s == null ? "—" : s < 90 ? `${s}s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;

function CountList({ title, counts }: { title: string; counts: Counts }) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  return (
    <div className="rounded-lg border border-line bg-white p-3">
      <p className="mb-2 text-[11.5px] font-semibold uppercase tracking-wide text-ink-faint">{title}</p>
      {entries.length === 0 ? <p className="text-[12.5px] text-ink-faint">none</p> : entries.map(([k, v]) => (
        <div key={k} className="flex justify-between text-[12.5px]"><span className="truncate pr-2">{k}</span><span className="font-semibold">{v.toLocaleString()}</span></div>
      ))}
    </div>
  );
}

function Matrix({ title, data }: { title: string; data: Record<string, Counts> }) {
  const cols = Array.from(new Set(Object.values(data).flatMap((d) => Object.keys(d)))).sort();
  if (!Object.keys(data).length) return null;
  return (
    <div className="rounded-lg border border-line bg-white p-3">
      <p className="mb-2 text-[11.5px] font-semibold uppercase tracking-wide text-ink-faint">{title}</p>
      <Table>
        <THead><TR><TH />{cols.map((c) => <TH key={c}>{c}</TH>)}</TR></THead>
        <TBody>
          {Object.entries(data).sort().map(([row, d]) => (
            <TR key={row}><TD className="font-medium">{row}</TD>{cols.map((c) => <TD key={c}>{(d[c] ?? 0).toLocaleString()}</TD>)}</TR>
          ))}
        </TBody>
      </Table>
    </div>
  );
}

export function RunMonitorPanel({ runId }: { runId: number }) {
  const { can } = useAuth();
  const [rep, setRep] = useState<RunReport | null>(null);
  const [msg, setMsg] = useState<{ text: string; tone: "success" | "error" } | null>(null);
  const [dead, setDead] = useState<{ id: number; customer_msisdn: string; channel: string; attempt_count: number }[] | null>(null);
  const [unconf, setUnconf] = useState<UnconfirmedItem[] | null>(null);
  const [recon, setRecon] = useState<{ id: number; decision: string; evidence: string; reason: string; resend: boolean; confirm: string } | null>(null);

  const poll = useCallback(() => api.runReport(runId).then(setRep).catch(() => undefined), [runId]);
  useEffect(() => {
    poll();
    const t = setInterval(poll, 3000);
    return () => clearInterval(t);
  }, [poll]);

  const loadDead = () => api.messages(runId, "DEAD", 100, 0).then((r) => setDead(r.items)).catch((e) => setMsg({ text: String(e.message ?? e), tone: "error" }));
  const loadUnconf = () => api.unconfirmed(runId).then((r) => setUnconf(r.items)).catch((e) => setMsg({ text: String(e.message ?? e), tone: "error" }));

  async function retry(id: number) {
    try {
      const r = await api.retryMessage(id);
      setMsg({ text: r.detail, tone: "success" });
      loadDead();
    } catch (err) {
      setMsg({ text: err instanceof ApiError ? err.message : "Retry refused", tone: "error" });
    }
  }

  async function submitRecon() {
    if (!recon) return;
    try {
      const r = await api.reconcile(runId, recon.id, { decision: recon.decision, evidence: recon.evidence, reason: recon.reason,
        resend: recon.resend, confirm: recon.resend ? recon.confirm : undefined });
      setMsg({ text: `Reconciled - message is now ${r.status}.`, tone: "success" });
      setRecon(null);
      loadUnconf();
    } catch (err) {
      setMsg({ text: err instanceof ApiError ? err.message : "Reconciliation refused", tone: "error" });
    }
  }

  async function exportCsv(kind: "summary" | "zones" | "messages") {
    try {
      await downloadFile(`/reports/runs/${runId}/export.csv?kind=${kind}`, `run_${runId}_${kind}.csv`);
    } catch (err) {
      setMsg({ text: err instanceof ApiError ? err.message : "Export failed", tone: "error" });
    }
  }

  if (!rep) return <p className="text-[13px] text-ink-muted">Loading run report…</p>;
  return (
    <div className="space-y-4" data-testid="run-monitor">
      {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-6">
        {[
          ["Progress", `${rep.progress_pct}%`],
          ["Messages", rep.messages_total.toLocaleString()],
          ["Remaining", rep.messages_remaining.toLocaleString()],
          ["Actual TPS (60s)", String(rep.current_tps_60s)],
          ["ETA", fmtEta(rep.eta_seconds)],
          ["Gateway accepted", `${rep.gateway_accepted.toLocaleString()}${rep.gateway_acceptance_rate != null ? ` (${(rep.gateway_acceptance_rate * 100).toFixed(1)}%)` : ""}`],
        ].map(([k, v]) => (
          <div key={k} className="rounded-lg border border-line bg-white px-3 py-2">
            <p className="text-[11px] uppercase tracking-wide text-ink-faint">{k}</p>
            <p className="text-[16px] font-semibold text-ink" data-testid={`kpi-${k}`}>{v}</p>
          </div>
        ))}
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-surface-sunken">
        <div className="h-full bg-brand-600" style={{ width: `${rep.progress_pct}%` }} />
      </div>
      <p className="text-[12px] text-ink-faint">
        {rep.run.trigger === "SCHEDULE" ? "Started by the scheduler" : "Manual run"} · audience {rep.audience.eligible.toLocaleString()} eligible,{" "}
        {rep.audience.excluded.toLocaleString()} excluded · “accepted” means accepted by the gateway, not handset delivery.
        {rep.run.status_reason ? ` · ${rep.run.status_reason}` : ""}
      </p>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-4">
        <CountList title="By status" counts={rep.by_status} />
        <CountList title="Suppressions" counts={rep.suppression_reasons} />
        <CountList title="Failure reasons" counts={rep.failure_reasons} />
        <CountList title="Audience exclusions" counts={rep.audience.exclusions} />
      </div>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <Matrix title="Channel × status" data={rep.by_channel} />
        <Matrix title="Zone × status" data={rep.by_zone} />
      </div>
      <div className="flex flex-wrap gap-2">
        {can("reports:export") && (["summary", "zones", "messages"] as const).map((k) => (
          <Button key={k} size="sm" variant="outline" icon={<Download />} onClick={() => exportCsv(k)}>CSV: {k}</Button>
        ))}
        {(rep.by_status.DEAD ?? 0) > 0 && <Button size="sm" variant="outline" onClick={loadDead}>Review failed ({rep.by_status.DEAD})</Button>}
        {rep.ambiguous > 0 && can("message:reconcile") && (
          <Button size="sm" variant="outline" icon={<Scale />} onClick={loadUnconf}>Reconcile ambiguous ({rep.ambiguous})</Button>
        )}
      </div>

      {dead && (
        <div className="rounded-lg border border-line bg-white p-3">
          <p className="mb-2 text-[12px] font-semibold text-ink">Failed (DEAD) - every attempt definitively rejected. Retry re-checks eligibility.</p>
          <Table>
            <THead><TR><TH>Message</TH><TH>MSISDN</TH><TH>Channel</TH><TH>Attempts</TH><TH /></TR></THead>
            <TBody>{dead.map((m) => (
              <TR key={m.id}><TD>{m.id}</TD><TD className="font-mono">{m.customer_msisdn}</TD><TD>{m.channel}</TD><TD>{m.attempt_count}</TD>
                <TD>{can("campaign:start_stop") && <Button size="sm" variant="outline" icon={<RotateCcw />} onClick={() => retry(m.id)}>Retry</Button>}</TD></TR>
            ))}</TBody>
          </Table>
        </div>
      )}

      {unconf && (
        <div className="rounded-lg border border-amber-200 bg-amber-50/40 p-3" data-testid="reconcile-panel">
          <p className="mb-2 text-[12px] text-ink">
            <b>FAILED_UNCONFIRMED</b> - the gateway may have accepted these. Check the gateway records for each attempt below,
            then record a decision with evidence. A resend is only possible when the gateway confirms it was <i>not</i> sent,
            needs explicit confirmation and passes a fresh eligibility check.
          </p>
          <Table>
            <THead><TR><TH>Message</TH><TH>MSISDN</TH><TH>Attempts (time · port · HTTP · response)</TH><TH>Decision</TH><TH /></TR></THead>
            <TBody>{unconf.map((m) => (
              <TR key={m.id}>
                <TD>{m.id}</TD><TD className="font-mono">{m.customer_msisdn}</TD>
                <TD className="text-[11.5px]">{m.attempts.map((a) => (
                  <div key={a.attempt_number}>#{a.attempt_number} {new Date(a.attempted_at).toLocaleTimeString()} · {a.kannel_port ?? "-"} · {a.http_status ?? "-"} · {a.outcome ?? "in flight"} {a.gateway_response ?? ""}</div>
                ))}</TD>
                <TD>{m.decision ? <Badge>{m.decision}</Badge> : "—"}</TD>
                <TD>{!m.decision && <Button size="sm" variant="outline" onClick={() => setRecon({ id: m.id, decision: "UNRESOLVABLE", evidence: "", reason: "", resend: false, confirm: "" })}>Reconcile</Button>}</TD>
              </TR>
            ))}</TBody>
          </Table>
          {recon && (
            <div className="mt-3 grid grid-cols-1 gap-3 rounded-lg border border-line bg-white p-3 sm:grid-cols-2">
              <Select label={`Decision for message ${recon.id}`} value={recon.decision} onChange={(e) => setRecon({ ...recon, decision: e.target.value, resend: false })}>
                <option value="GATEWAY_CONFIRMED_SENT">Gateway confirms it was accepted (mark SENT)</option>
                <option value="GATEWAY_CONFIRMED_NOT_SENT">Gateway confirms it was NOT accepted</option>
                <option value="UNRESOLVABLE">Cannot be determined (never resend)</option>
              </Select>
              <Input label="Evidence (gateway log reference, time, port)" value={recon.evidence} onChange={(e) => setRecon({ ...recon, evidence: e.target.value })} />
              <Input label="Reason" value={recon.reason} onChange={(e) => setRecon({ ...recon, reason: e.target.value })} />
              {recon.decision === "GATEWAY_CONFIRMED_NOT_SENT" && (
                <div className="space-y-2">
                  <Checkbox label="Resend this message (fresh eligibility check)" checked={recon.resend} onChange={(e) => setRecon({ ...recon, resend: e.target.checked })} />
                  {recon.resend && <Input label='Type RESEND to confirm' value={recon.confirm} onChange={(e) => setRecon({ ...recon, confirm: e.target.value })} />}
                </div>
              )}
              <div className="flex gap-2 sm:col-span-2">
                <Button size="sm" onClick={submitRecon}>Record decision</Button>
                <Button size="sm" variant="ghost" onClick={() => setRecon(null)}>Cancel</Button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
