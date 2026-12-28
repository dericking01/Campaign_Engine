"use client";

import { useState } from "react";
import Link from "next/link";
import { Clock, Power, ShieldAlert, Timer } from "lucide-react";
import { api } from "@/services/api";
import type { ScheduleExecution, SystemSettings } from "@/types";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  DataTable,
  ErrorState,
  Input,
  Skeleton,
  SkeletonTiles,
  useConfirm,
  useToast,
} from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { cn } from "@/lib/cn";

type SwitchKey = "dispatch_enabled" | "automation_enabled";

const SWITCH_COPY: Record<SwitchKey, { label: string; on: string; off: string }> = {
  dispatch_enabled: {
    label: "Customer dispatch",
    on: "All gateway submissions to customers are allowed (within campaign hours).",
    off: "No message reaches the gateway. Running campaigns hold until dispatch is enabled again.",
  },
  automation_enabled: {
    label: "Automatic scheduling",
    on: "Approved, authorised schedules prepare and start runs on their own.",
    off: "Schedules do not prepare or start runs; operators start runs manually.",
  },
};

/** Master kill switches, mandatory campaign hours, the staging-only
 * scheduler clock and the automation decision log. */
export function OperationsCard({ canConfigure }: { canConfigure: boolean }) {
  const toast = useToast();
  const confirm = useConfirm();
  const settings = useResource<SystemSettings>(() => api.systemSettings(), []);
  const execs = useResource<ScheduleExecution[]>(() => api.automationExecutions(30), []);
  const [offsetH, setOffsetH] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const s = settings.data;

  async function toggle(key: SwitchKey) {
    if (!s) return;
    const enabling = !s.switches[key];
    const copy = SWITCH_COPY[key];
    const risky = enabling && key === "dispatch_enabled";
    const reason = await confirm({
      title: `${enabling ? "Enable" : "Disable"} ${copy.label.toLowerCase()}?`,
      description: enabling ? copy.on : copy.off,
      body: risky ? (
        <p className="rounded-lg border border-danger/25 bg-danger-soft px-3 py-2 text-[13px] text-danger-ink">
          Enabling dispatch lets approved runs send to real customers immediately. Make sure every running campaign is
          intended to send.
        </p>
      ) : undefined,
      confirmLabel: `${enabling ? "Enable" : "Disable"} ${copy.label.toLowerCase()}`,
      tone: risky ? "danger" : "default",
      reason: { label: "Reason (required, audited)", required: true, placeholder: "e.g. Owner approved the August campaigns" },
    });
    if (reason === null) return;
    setBusy(key);
    try {
      await api.setSwitch(key, enabling, reason.trim());
      toast.success(`${copy.label} ${enabling ? "enabled" : "disabled"}`, `Reason recorded: ${reason.trim()}`);
      settings.reload();
    } catch (err) {
      toast.error(`Could not change ${copy.label.toLowerCase()}`, errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function run(name: string, title: string, description: string, fn: () => Promise<unknown>, ok: string) {
    if ((await confirm({ title, description, confirmLabel: title.replace(/\?$/, "") })) === null) return;
    setBusy(name);
    try {
      await fn();
      toast.success(ok);
      settings.reload();
      execs.reload();
    } catch (err) {
      toast.error("Request failed", errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (!s) {
    return (
      <Card className="lg:col-span-2">
        <CardHeader title="Operations" icon={<ShieldAlert />} />
        {settings.error ? (
          <ErrorState error={settings.error} onRetry={settings.reload} compact />
        ) : (
          <div className="space-y-3">
            <Skeleton className="h-10 w-full" />
            <SkeletonTiles count={2} className="lg:grid-cols-2" />
          </div>
        )}
      </Card>
    );
  }

  const offset = offsetH ?? String((s.clock_offset_seconds || 0) / 3600);
  const hours = s.campaign_hours;

  return (
    <Card className="lg:col-span-2">
      <CardHeader
        icon={<ShieldAlert />}
        title="Operations"
        description={
          <>
            Environment <Badge tone={s.environment === "production" ? "danger" : "info"}>{s.environment}</Badge> · TPS safety
            margin {s.tps_safety_margin_pct}% · projection max age {s.projection_max_age_hours} h
          </>
        }
      />

      {hours && (
        <Alert tone={hours.open_now ? "info" : "warning"} className="mb-4" title="Mandatory campaign hours">
          <span data-testid="campaign-hours">
            {hours.opens}–{hours.closes} EAT, every day (fixed; campaigns may only use narrower windows). Now{" "}
            <b>{hours.open_now ? "OPEN" : "CLOSED"}</b>
            {hours.next_change ? ` until ${fmtDateTime(hours.next_change)} EAT` : ""}. Customer dispatch is{" "}
            {hours.dispatch_available ? "available now" : "not available now"}.
          </span>
        </Alert>
      )}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {(["dispatch_enabled", "automation_enabled"] as const).map((key) => {
          const on = s.switches[key];
          const copy = SWITCH_COPY[key];
          return (
            <div
              key={key}
              data-testid={`switch-${key}`}
              className={cn(
                "flex items-start justify-between gap-4 rounded-2xl border p-4",
                on ? "border-success/25 bg-success-soft/40" : "border-line bg-surface-subtle"
              )}
            >
              <div className="min-w-0">
                <p className="flex items-center gap-2 text-[14px] font-semibold text-ink">
                  <Power className={cn("h-4 w-4", on ? "text-success" : "text-ink-faint")} aria-hidden="true" />
                  {copy.label}
                </p>
                <div className="mt-1.5">
                  <Badge tone={on ? "success" : "danger"} dot>
                    {on ? "ENABLED" : "DISABLED"}
                  </Badge>
                </div>
                <p className="mt-2 text-[12.5px] leading-relaxed text-ink-muted">{on ? copy.on : copy.off}</p>
              </div>
              {canConfigure && (
                <Button
                  size="sm"
                  variant={on ? "danger" : "primary"}
                  loading={busy === key}
                  onClick={() => toggle(key)}
                >
                  {on ? "Disable" : "Enable"}
                </Button>
              )}
            </div>
          );
        })}
      </div>
      {canConfigure && <p className="mt-2 text-[12px] text-ink-faint">Every switch change asks for a reason, which is written to the audit log.</p>}

      {s.environment !== "production" && canConfigure && (
        <div className="mt-5 rounded-2xl border border-dashed border-warning/40 bg-warning-soft/40 p-4">
          <p className="mb-3 flex items-center gap-2 text-[13px] text-ink">
            <Clock className="h-4 w-4 text-warning" aria-hidden="true" />
            Staging test clock — scheduler time <b data-tabular>{fmtDateTime(s.automation_clock)} EAT</b>
          </p>
          <div className="flex flex-wrap items-end gap-2">
            <div className="w-40">
              <Input label="Offset (hours)" type="number" size="sm" value={offset} onChange={(e) => setOffsetH(e.target.value)} />
            </div>
            <Button
              size="sm"
              variant="outline"
              loading={busy === "offset"}
              onClick={() =>
                run(
                  "offset",
                  "Set clock offset?",
                  `The staging scheduler clock moves to real time ${Number(offset) >= 0 ? "+" : ""}${offset} h. Schedules due in between may fire.`,
                  () => api.setClockOffset(Number(offset) * 3600),
                  "Clock offset set"
                )
              }
            >
              Set offset
            </Button>
            <Button
              size="sm"
              variant="outline"
              icon={<Timer />}
              loading={busy === "tick"}
              onClick={() =>
                run(
                  "tick",
                  "Run scheduler tick now?",
                  "The scheduler evaluates every schedule once, immediately, and may prepare or start runs.",
                  () => api.automationTick(),
                  "Scheduler tick executed"
                )
              }
            >
              Run scheduler tick now
            </Button>
          </div>
        </div>
      )}

      <div className="mt-6">
        <p className="eyebrow mb-2">Automation decisions</p>
        <div className="overflow-hidden rounded-xl border border-line">
          {execs.error && !execs.data ? (
            <ErrorState error={execs.error} onRetry={execs.reload} compact />
          ) : (
            <DataTable<ScheduleExecution>
              id="automation-decisions"
              data={execs.data}
              loading={execs.loading}
              rowKey={(e) => `${e.created_at}-${e.campaign_id ?? ""}-${e.action}-${e.planned_date}`}
              dense
              pageSize={10}
              searchPlaceholder="Search decisions…"
              empty={<p className="px-5 py-8 text-center text-[13px] text-ink-muted">No scheduler decisions yet.</p>}
              initialSort={{ id: "when", desc: true }}
              columns={[
                { id: "when", header: "When", accessor: (e) => e.created_at, cell: (e) => <span className="text-[12.5px] text-ink-muted">{fmtDateTime(e.created_at)}</span> },
                { id: "campaign", header: "Campaign", accessor: (e) => e.campaign_name ?? "" },
                { id: "date", header: "Date", accessor: (e) => e.planned_date, cell: (e) => fmtDate(e.planned_date) },
                { id: "action", header: "Decision", accessor: (e) => e.action, cell: (e) => <Badge>{e.action}</Badge> },
                { id: "run", header: "Run", accessor: (e) => e.campaign_run_id, cell: (e) => (e.campaign_run_id ? `#${e.campaign_run_id}` : "—") },
                { id: "detail", header: "Detail", accessor: (e) => e.detail ?? "", cell: (e) => <span className="text-[12px] text-ink-muted">{e.detail ?? ""}</span> },
              ]}
            />
          )}
        </div>
        <p className="mt-2 text-[12px] text-ink-faint">
          Alert history moved to <Link href="/alerts" className="focus-ring rounded font-medium text-accent-ink hover:underline">Alerts</Link>.
        </p>
      </div>
    </Card>
  );
}
