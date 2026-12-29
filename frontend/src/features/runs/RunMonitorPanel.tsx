"use client";

import { useCallback, useState } from "react";
import { Download, RotateCcw, Scale, X } from "lucide-react";
import { api, downloadFile } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { Counts, RunReport, UnconfirmedItem } from "@/types";
import {
  Badge,
  Button,
  Checkbox,
  DataTable,
  ErrorState,
  Input,
  Progress,
  Section,
  Select,
  Skeleton,
  SkeletonTiles,
  useConfirm,
  useToast,
} from "@/components/ui";
import { StackedBarChart, type BarRow } from "@/components/charts/StackedBarChart";
import { statusColor } from "@/components/charts/palette";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDuration, fmtNumber, fmtTime } from "@/lib/format";
import { cn } from "@/lib/cn";
import { RunPreparationProgress } from "./RunPreparationProgress";

type DeadItem = { id: number; customer_msisdn: string; channel: string; attempt_count: number };

function CountList({ title, counts }: { title: string; counts: Counts }) {
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((s, [, v]) => s + v, 0);
  return (
    <Section title={title}>
      {entries.length === 0 ? (
        <p className="text-[12.5px] text-ink-faint">None</p>
      ) : (
        <ul className="space-y-1.5">
          {entries.map(([k, v]) => (
            <li key={k} className="flex items-baseline justify-between gap-2 text-[12.5px]">
              <span className="truncate text-ink-muted">{k.replace(/_/g, " ")}</span>
              <span className="shrink-0 font-semibold text-ink" data-tabular>
                {fmtNumber(v)}
                {total > 0 && <span className="ml-1.5 font-normal text-ink-faint">{((v / total) * 100).toFixed(0)}%</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

function Matrix({ title, data }: { title: string; data: Record<string, Counts> }) {
  const statuses = Array.from(new Set(Object.values(data).flatMap((d) => Object.keys(d)))).sort();
  if (!Object.keys(data).length) return null;
  const rows: BarRow[] = Object.entries(data)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([category, counts]) => ({
      category,
      segments: statuses.map((s) => ({ key: s, label: s, value: counts[s] ?? 0, color: statusColor(s) })),
    }));
  return (
    <Section title={title}>
      <StackedBarChart rows={rows} legend={statuses.map((s) => ({ key: s, label: s, value: 0, color: statusColor(s) }))} />
    </Section>
  );
}

const KPI_LABELS = ["Progress", "Messages", "Remaining", "Actual TPS (60s)", "ETA", "Gateway accepted"] as const;

export function RunMonitorPanel({ runId }: { runId: number }) {
  const { can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const report = useResource<RunReport>(() => api.runReport(runId), [runId], { intervalMs: 3000 });
  const rep = report.data;
  const [dead, setDead] = useState<DeadItem[] | null>(null);
  const [unconf, setUnconf] = useState<UnconfirmedItem[] | null>(null);
  const [recon, setRecon] = useState<{ id: number; decision: string; evidence: string; reason: string; resend: boolean; confirm: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const loadDead = useCallback(
    () =>
      api
        .messages(runId, "DEAD", 100, 0)
        .then((r) => setDead(r.items))
        .catch((e) => toast.error("Could not load failed messages", errorMessage(e))),
    [runId, toast]
  );
  const loadUnconf = useCallback(
    () =>
      api
        .unconfirmed(runId)
        .then((r) => setUnconf(r.items))
        .catch((e) => toast.error("Could not load ambiguous messages", errorMessage(e))),
    [runId, toast]
  );

  async function retry(m: DeadItem) {
    const ok = await confirm({
      title: `Retry message ${m.id}?`,
      description: "The message is re-queued after a fresh eligibility check (DND, consent, frequency cap, campaign hours).",
      confirmLabel: "Retry message",
    });
    if (ok === null) return;
    setBusy(`retry-${m.id}`);
    try {
      const r = await api.retryMessage(m.id);
      toast.success("Retry queued", r.detail);
      loadDead();
    } catch (err) {
      toast.error("Retry refused", errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function submitRecon() {
    if (!recon) return;
    if (!recon.evidence.trim() || !recon.reason.trim()) {
      toast.warning("Evidence and reason are required");
      return;
    }
    if (recon.resend && recon.confirm !== "RESEND") {
      toast.warning('Type RESEND to confirm the resend');
      return;
    }
    setBusy("recon");
    try {
      const r = await api.reconcile(runId, recon.id, {
        decision: recon.decision,
        evidence: recon.evidence,
        reason: recon.reason,
        resend: recon.resend,
        confirm: recon.resend ? recon.confirm : undefined,
      });
      toast.success("Reconciled", `Message ${recon.id} is now ${r.status}.`);
      setRecon(null);
      loadUnconf();
    } catch (err) {
      toast.error("Reconciliation refused", errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function exportCsv(kind: "summary" | "zones" | "messages") {
    try {
      await downloadFile(`/reports/runs/${runId}/export.csv?kind=${kind}`, `run_${runId}_${kind}.csv`);
      toast.success("Export started", `run_${runId}_${kind}.csv`);
    } catch (err) {
      toast.error("Export failed", errorMessage(err));
    }
  }

  if (!rep) {
    if (report.error) return <ErrorState error={report.error} onRetry={report.reload} compact />;
    return (
      <div className="space-y-4" aria-busy="true">
        <SkeletonTiles count={6} className="lg:grid-cols-6" />
        <Skeleton className="h-2 w-full" />
      </div>
    );
  }

  const kpis: Record<(typeof KPI_LABELS)[number], string> = {
    Progress: `${rep.progress_pct}%`,
    Messages: fmtNumber(rep.messages_total),
    Remaining: fmtNumber(rep.messages_remaining),
    "Actual TPS (60s)": String(rep.current_tps_60s),
    ETA: fmtDuration(rep.eta_seconds),
    "Gateway accepted": `${fmtNumber(rep.gateway_accepted)}${
      rep.gateway_acceptance_rate != null ? ` (${(rep.gateway_acceptance_rate * 100).toFixed(1)}%)` : ""
    }`,
  };

  return (
    <div className="space-y-5" data-testid="run-monitor">
      <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink-muted">
        <span className="font-semibold text-ink">{rep.run.campaign_name}</span>
        <span className="text-ink-faint">·</span>
        <span>{rep.run.run_date}</span>
        <Badge dot>{rep.run.status}</Badge>
        <Badge tone="neutral">{rep.run.trigger === "SCHEDULE" ? "Started by the scheduler" : "Manual run"}</Badge>
        {report.error && <Badge tone="warning">refresh failed — showing last data</Badge>}
      </div>

      <RunPreparationProgress runId={runId} status={rep.run.status} />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
        {KPI_LABELS.map((k) => (
          <div key={k} className="rounded-2xl border border-line bg-surface px-4 py-3 shadow-soft">
            <p className="text-[12px] font-medium text-ink-muted">{k}</p>
            <p className="mt-1.5 text-[19px] font-semibold leading-none tracking-tight text-ink" data-testid={`kpi-${k}`} data-tabular>
              {kpis[k]}
            </p>
          </div>
        ))}
      </div>

      <div>
        <Progress value={rep.progress_pct} label="Run progress" tone={rep.run.status === "FAILED" ? "danger" : "accent"} />
        <p className="mt-2 text-[12.5px] leading-relaxed text-ink-faint">
          Audience {fmtNumber(rep.audience.eligible)} eligible, {fmtNumber(rep.audience.excluded)} excluded
          {rep.duration_seconds != null && ` · running for ${fmtDuration(rep.duration_seconds)}`}
          {rep.avg_tps != null && ` · avg ${rep.avg_tps} TPS`} · “accepted” means accepted by the gateway, not handset delivery.
          {rep.run.status_reason ? ` · ${rep.run.status_reason}` : ""}
        </p>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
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
        {can("reports:export") &&
          (["summary", "zones", "messages"] as const).map((k) => (
            <Button key={k} size="sm" variant="outline" icon={<Download />} onClick={() => exportCsv(k)}>
              CSV: {k}
            </Button>
          ))}
        {(rep.by_status.DEAD ?? 0) > 0 && (
          <Button size="sm" variant="outline" icon={<RotateCcw />} onClick={loadDead}>
            Review failed ({fmtNumber(rep.by_status.DEAD)})
          </Button>
        )}
        {rep.ambiguous > 0 && can("message:reconcile") && (
          <Button size="sm" variant="outline" icon={<Scale />} onClick={loadUnconf}>
            Reconcile ambiguous ({fmtNumber(rep.ambiguous)})
          </Button>
        )}
      </div>

      {dead && (
        <Section
          title="Failed (DEAD)"
          description="Every attempt was definitively rejected. Retry re-checks eligibility first."
          action={
            <Button size="icon-sm" variant="ghost" aria-label="Close failed messages" onClick={() => setDead(null)}>
              <X className="h-4 w-4" />
            </Button>
          }
        >
          <div className="overflow-hidden rounded-xl border border-line bg-surface">
            <DataTable<DeadItem>
              id="run-dead"
              data={dead}
              rowKey={(m) => m.id}
              dense
              searchPlaceholder="Search messages…"
              empty={<p className="px-5 py-8 text-center text-[13px] text-ink-muted">No failed messages.</p>}
              columns={[
                { id: "id", header: "Message", accessor: (m) => m.id },
                { id: "msisdn", header: "MSISDN", accessor: (m) => m.customer_msisdn, className: "font-mono text-[12.5px]" },
                { id: "channel", header: "Channel", accessor: (m) => m.channel },
                { id: "attempts", header: "Attempts", accessor: (m) => m.attempt_count, align: "right" },
                {
                  id: "actions",
                  header: "",
                  hideable: false,
                  align: "right",
                  cell: (m) =>
                    can("campaign:start_stop") ? (
                      <Button size="xs" variant="outline" icon={<RotateCcw />} loading={busy === `retry-${m.id}`} onClick={() => retry(m)}>
                        Retry
                      </Button>
                    ) : null,
                },
              ]}
            />
          </div>
        </Section>
      )}

      {unconf && (
        <Section
          className="border-warning/30 bg-warning-soft/40"
          title="Ambiguous outcomes (FAILED_UNCONFIRMED)"
          description="The gateway may have accepted these. Check the gateway records for each attempt, then record a decision with evidence. A resend is only possible when the gateway confirms it was not sent, needs explicit confirmation and passes a fresh eligibility check."
          action={
            <Button size="icon-sm" variant="ghost" aria-label="Close reconciliation" onClick={() => setUnconf(null)}>
              <X className="h-4 w-4" />
            </Button>
          }
        >
          <div data-testid="reconcile-panel" className="overflow-hidden rounded-xl border border-line bg-surface">
            <DataTable<UnconfirmedItem>
              id="run-unconfirmed"
              data={unconf}
              rowKey={(m) => m.id}
              dense
              searchable={false}
              empty={<p className="px-5 py-8 text-center text-[13px] text-ink-muted">Nothing left to reconcile.</p>}
              columns={[
                { id: "id", header: "Message", accessor: (m) => m.id },
                { id: "msisdn", header: "MSISDN", accessor: (m) => m.customer_msisdn, className: "font-mono text-[12.5px]" },
                {
                  id: "attempts",
                  header: "Attempts (time · port · HTTP · outcome)",
                  menuLabel: "Attempts",
                  cell: (m) => (
                    <div className="space-y-0.5 text-[11.5px] text-ink-muted">
                      {m.attempts.map((a) => (
                        <div key={a.attempt_number} className="font-mono">
                          #{a.attempt_number} {fmtTime(a.attempted_at)} · {a.kannel_port ?? "-"} · {a.http_status ?? "-"} ·{" "}
                          {a.outcome ?? "in flight"} {a.gateway_response ?? ""}
                        </div>
                      ))}
                    </div>
                  ),
                },
                { id: "decision", header: "Decision", accessor: (m) => m.decision, cell: (m) => (m.decision ? <Badge>{m.decision}</Badge> : "—") },
                {
                  id: "actions",
                  header: "",
                  hideable: false,
                  align: "right",
                  cell: (m) =>
                    !m.decision ? (
                      <Button
                        size="xs"
                        variant={recon?.id === m.id ? "subtle" : "outline"}
                        onClick={() => setRecon({ id: m.id, decision: "UNRESOLVABLE", evidence: "", reason: "", resend: false, confirm: "" })}
                      >
                        Reconcile
                      </Button>
                    ) : null,
                },
              ]}
            />
          </div>
          {recon && (
            <div className={cn("mt-3 grid grid-cols-1 gap-3 rounded-xl border border-line bg-surface p-4 sm:grid-cols-2")}>
              <Select
                label={`Decision for message ${recon.id}`}
                value={recon.decision}
                onChange={(e) => setRecon({ ...recon, decision: e.target.value, resend: false, confirm: "" })}
              >
                <option value="GATEWAY_CONFIRMED_SENT">Gateway confirms it was accepted (mark SENT)</option>
                <option value="GATEWAY_CONFIRMED_NOT_SENT">Gateway confirms it was NOT accepted</option>
                <option value="UNRESOLVABLE">Cannot be determined (never resend)</option>
              </Select>
              <Input
                label="Evidence (gateway log reference, time, port)"
                required
                value={recon.evidence}
                onChange={(e) => setRecon({ ...recon, evidence: e.target.value })}
              />
              <Input label="Reason" required value={recon.reason} onChange={(e) => setRecon({ ...recon, reason: e.target.value })} />
              {recon.decision === "GATEWAY_CONFIRMED_NOT_SENT" && (
                <div className="space-y-2">
                  <Checkbox
                    label="Resend this message (fresh eligibility check)"
                    checked={recon.resend}
                    onChange={(e) => setRecon({ ...recon, resend: e.target.checked })}
                  />
                  {recon.resend && (
                    <Input label="Type RESEND to confirm" value={recon.confirm} onChange={(e) => setRecon({ ...recon, confirm: e.target.value })} />
                  )}
                </div>
              )}
              <div className="flex gap-2 sm:col-span-2">
                <Button size="sm" loading={busy === "recon"} onClick={submitRecon}>
                  Record decision
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setRecon(null)}>
                  Discard
                </Button>
              </div>
            </div>
          )}
        </Section>
      )}
    </div>
  );
}
