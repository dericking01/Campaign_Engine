"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Activity, PauseCircle, PlayCircle, Radar, Rocket, StopCircle, X } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { CampaignRun, CampaignSummary } from "@/types";
import { RunMonitorPanel } from "@/features/runs/RunMonitorPanel";
import { PREPARING_STATUSES, RUN_STATUS_LABEL, RUN_STATUS_TONE, RunStageCell, UpcomingRunsCard } from "@/features/runs/RunStage";
import { PageHeader } from "@/components/PageHeader";
import { useBreadcrumbs } from "@/components/shell/Breadcrumbs";
import { Badge, Button, Card, CardHeader, DataTable, EmptyState, ErrorState, useConfirm, useToast } from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDate, fmtDateTime } from "@/lib/format";

const STARTABLE_STATUSES = ["READY", "SCHEDULED"];
const IN_PROGRESS_STATUSES = [...PREPARING_STATUSES, "RUNNING", "PAUSED"];
const ACTIVE_STATUSES = ["RUNNING", "PAUSED"];

type RunAction = "start" | "pause" | "resume" | "stop";

export default function ExecutionMonitorPage() {
  const { can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const router = useRouter();
  const campaigns = useResource<CampaignSummary[]>(() => api.campaigns(), []);
  // This page's whole purpose is a live view - always poll while it's
  // open rather than guessing from the last snapshot whether anything is
  // active: right after Start the endpoint only writes an outbox event, so
  // the next refresh can still show READY before the scheduler catches up.
  const runs = useResource<CampaignRun[]>(() => api.campaignRuns(), [], { intervalMs: 3000 });
  const [selectedRunId, setSelectedRunId] = useState<number | null>(null);
  const [actingOn, setActingOn] = useState<number | null>(null);

  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("run");
    if (q && Number(q)) setSelectedRunId(Number(q));
  }, []);

  // Open the monitor on a run that starts preparing, once per run, so the
  // audience build is visible without hunting for it. Closing it sticks.
  const autoOpened = useRef<Set<number>>(new Set());
  useEffect(() => {
    if (selectedRunId != null || !runs.data) return;
    const preparing = runs.data.find((r) => PREPARING_STATUSES.includes(r.status) && !autoOpened.current.has(r.id));
    if (preparing) {
      autoOpened.current.add(preparing.id);
      setSelectedRunId(preparing.id);
    }
  }, [runs.data, selectedRunId]);

  useBreadcrumbs(selectedRunId ?[{ label: `Run #${selectedRunId}` }] : []);

  const campaignName = useCallback(
    (campaignId: number) => campaigns.data?.find((c) => c.id === campaignId)?.name ?? `Campaign #${campaignId}`,
    [campaigns.data]
  );

  function select(id: number | null) {
    setSelectedRunId(id);
    router.replace(id ? `/runs?run=${id}` : "/runs", { scroll: false });
    if (id) window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function act(r: CampaignRun, action: RunAction) {
    const name = campaignName(r.campaign_id);
    const copy: Record<RunAction, { title: string; description: string; label: string; danger?: boolean }> = {
      start: {
        title: `Start run #${r.id}?`,
        description: `Dispatch for "${name}" (${r.run_date}) begins now, within campaign hours and subject to DND, consent and the frequency cap. Messages accepted by the gateway cannot be recalled.`,
        label: "Start dispatch",
      },
      pause: {
        title: `Pause run #${r.id}?`,
        description: "No new messages are submitted until you resume. In-flight submissions still complete.",
        label: "Pause run",
      },
      resume: {
        title: `Resume run #${r.id}?`,
        description: `Dispatch for "${name}" continues from where it stopped.`,
        label: "Resume dispatch",
      },
      stop: {
        title: `Stop run #${r.id}?`,
        description: "Stopping is final: remaining messages are cancelled and this run cannot be resumed.",
        label: "Stop run",
        danger: true,
      },
    };
    const c = copy[action];
    const ok = await confirm({ title: c.title, description: c.description, confirmLabel: c.label, tone: c.danger ? "danger" : "default" });
    if (ok === null) return;
    setActingOn(r.id);
    try {
      const fn = { start: api.startRun, pause: api.pauseRun, resume: api.resumeRun, stop: api.stopRun }[action];
      const result = await fn(r.id);
      toast.success(`Run #${r.id}: ${action} requested`, result.detail);
      runs.reload();
    } catch (err) {
      toast.error(`Could not ${action} run #${r.id}`, errorMessage(err));
    } finally {
      setActingOn(null);
    }
  }

  const sortedRuns = useMemo(
    () =>
      [...(runs.data ?? [])].sort((a, b) => {
        const rank = (s: string) => (IN_PROGRESS_STATUSES.includes(s) ? 0 : STARTABLE_STATUSES.includes(s) ? 1 : 2);
        const byRank = rank(a.status) - rank(b.status);
        return byRank !== 0 ? byRank : b.run_date.localeCompare(a.run_date) || b.id - a.id;
      }),
    [runs.data]
  );

  const statuses = useMemo(() => Array.from(new Set((runs.data ?? []).map((r) => r.status))).sort(), [runs.data]);
  const activeCount = (runs.data ?? []).filter((r) => ACTIVE_STATUSES.includes(r.status)).length;
  const preparingCount = (runs.data ?? []).filter((r) => PREPARING_STATUSES.includes(r.status)).length;
  const selected = runs.data?.find((r) => r.id === selectedRunId);

  return (
    <>
      <PageHeader
        eyebrow="Campaigns"
        title="Execution Monitor"
        description="Scheduled campaigns waiting to be prepared, each run's live stage from audience preparation to sending, actual throughput and ETA, failure and suppression breakdowns, failed-message review and ambiguous-outcome reconciliation."
        meta={
          runs.data ? (
            <>
              <Badge tone={activeCount ? "info" : "neutral"} dot>
                {activeCount} active
              </Badge>
              {preparingCount > 0 && (
                <Badge tone="info" dot>
                  {preparingCount} preparing
                </Badge>
              )}
              <span>Live · refreshes every 3 s</span>
            </>
          ) : undefined
        }
      />

      {selectedRunId != null && (
        <Card className="mb-6 animate-slide-up">
          <CardHeader
            icon={<Radar />}
            eyebrow="Run monitor"
            title={selected ? `${campaignName(selected.campaign_id)} · Run #${selectedRunId}` : `Run #${selectedRunId}`}
            action={
              <Button size="icon-sm" variant="ghost" aria-label="Close run monitor" onClick={() => select(null)}>
                <X className="h-4 w-4" />
              </Button>
            }
          />
          <RunMonitorPanel key={selectedRunId} runId={selectedRunId} />
        </Card>
      )}

      <UpcomingRunsCard />

      <Card padded={false}>
        {runs.error && !runs.data ? (
          <ErrorState error={runs.error} onRetry={runs.reload} />
        ) : (
          <DataTable<CampaignRun>
            id="runs"
            data={runs.data ? sortedRuns : null}
            loading={runs.loading}
            rowKey={(r) => r.id}
            searchPlaceholder="Search runs…"
            filters={[{ id: "status", label: "Status", options: statuses.map((s) => ({ value: s, label: s.replace(/_/g, " ") })) }]}
            rowClassName={(r) => (r.id === selectedRunId ? "bg-accent-soft/50" : undefined)}
            empty={
              <EmptyState
                icon={<Activity />}
                title="No campaign runs yet"
                description="Generate an audience from a campaign to create its first run."
              />
            }
            columns={[
              { id: "id", header: "Run", accessor: (r) => r.id, cell: (r) => <span className="font-mono text-[12.5px] text-ink-muted">#{r.id}</span> },
              {
                id: "campaign",
                header: "Campaign",
                accessor: (r) => campaignName(r.campaign_id),
                cell: (r) => <span className="font-medium">{campaignName(r.campaign_id)}</span>,
              },
              { id: "run_date", header: "Run date", accessor: (r) => r.run_date, cell: (r) => <span className="text-ink-muted">{fmtDate(r.run_date)}</span> },
              {
                id: "status",
                header: "Status",
                accessor: (r) => r.status,
                cell: (r) => (
                  <span className="flex flex-wrap items-center gap-2">
                    <Badge dot tone={RUN_STATUS_TONE[r.status] ?? "neutral"} title={r.status}>
                      {RUN_STATUS_LABEL[r.status] ?? r.status.replace(/_/g, " ")}
                    </Badge>
                    {r.status_reason && <span className="text-[12px] text-ink-faint">{r.status_reason}</span>}
                  </span>
                ),
              },
              {
                id: "stage",
                header: "Stage",
                cell: (r) => <RunStageCell runId={r.id} status={r.status} />,
              },
              { id: "started", header: "Started", accessor: (r) => r.started_at, defaultHidden: true, cell: (r) => fmtDateTime(r.started_at) },
              { id: "completed", header: "Completed", accessor: (r) => r.completed_at, defaultHidden: true, cell: (r) => fmtDateTime(r.completed_at) },
              {
                id: "actions",
                header: <span className="sr-only">Actions</span>,
                menuLabel: "Actions",
                hideable: false,
                align: "right",
                cell: (r) => (
                  <div className="flex justify-end gap-1.5">
                    {can("campaign:start_stop") && STARTABLE_STATUSES.includes(r.status) && (
                      <Button size="xs" icon={<Rocket />} loading={actingOn === r.id} onClick={() => act(r, "start")}>
                        Start
                      </Button>
                    )}
                    {can("campaign:start_stop") && r.status === "RUNNING" && (
                      <Button size="xs" variant="outline" icon={<PauseCircle />} loading={actingOn === r.id} onClick={() => act(r, "pause")}>
                        Pause
                      </Button>
                    )}
                    {can("campaign:start_stop") && r.status === "PAUSED" && (
                      <Button size="xs" icon={<PlayCircle />} loading={actingOn === r.id} onClick={() => act(r, "resume")}>
                        Resume
                      </Button>
                    )}
                    {can("campaign:start_stop") && ACTIVE_STATUSES.includes(r.status) && (
                      <Button size="xs" variant="danger" icon={<StopCircle />} loading={actingOn === r.id} onClick={() => act(r, "stop")}>
                        Stop
                      </Button>
                    )}
                    <Button
                      size="xs"
                      variant={selectedRunId === r.id ? "subtle" : "ghost"}
                      aria-pressed={selectedRunId === r.id}
                      onClick={() => select(selectedRunId === r.id ? null : r.id)}
                    >
                      {selectedRunId === r.id ? "Close" : "Monitor"}
                    </Button>
                  </div>
                ),
              },
            ]}
          />
        )}
      </Card>
    </>
  );
}
