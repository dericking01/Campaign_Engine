"use client";

import { useState } from "react";
import { BadgeCheck, CalendarClock, Copy, Pause, Pencil, Play, Plus, ShieldAlert, Trash2, XCircle } from "lucide-react";
import { api } from "@/services/api";
import type { CampaignPlan, Occurrence, PlanEntry } from "@/types";
import { useResource } from "@/lib/hooks";
import { addDays, fmtDate, fmtDateTime, fmtNumber, humanize, todayEAT } from "@/lib/format";
import {
  Alert,
  Badge,
  Button,
  DataTable,
  DescriptionList,
  Drawer,
  EmptyState,
  ErrorState,
  Section,
  SkeletonRows,
  useConfirm,
  useToast,
  type Column,
} from "@/components/ui";
import { EntryFormDialog, useApprovalNotice, useMutationError } from "./PlanForms";
import { OccurrenceChip } from "./OccurrenceViews";
import { RECURRENCE_LABEL, WEEKDAYS_LONG, hhmm, sortOccurrences } from "./utils";

export interface PlanPermissions {
  edit: boolean;
  approve: boolean;
  operate: boolean;
}

export function approvalBadge(p: CampaignPlan) {
  if (p.approval.status === "APPROVED") return <Badge tone="success" dot>Approved</Badge>;
  if (p.approval.status === "INVALIDATED") return <Badge tone="danger" dot>Approval invalidated</Badge>;
  return <Badge tone="neutral" dot>Not approved</Badge>;
}

function entryWhen(e: PlanEntry): string {
  if (e.day_of_week != null) return `Every ${WEEKDAYS_LONG[e.day_of_week] ?? `day ${e.day_of_week}`}`;
  if (e.day_of_month != null) return `Day ${e.day_of_month} of each month`;
  if (e.date) return fmtDate(e.date, { weekday: true });
  return "—";
}

export function PlanDetailDrawer({
  planId,
  perms,
  onClose,
  onChanged,
  onEdit,
  onDuplicate,
  onOpenOccurrence,
  refreshKey = 0,
}: {
  planId: number | null;
  /** Bump to refetch after an outside edit (plan form). */
  refreshKey?: number;
  perms: PlanPermissions;
  onClose: () => void;
  onChanged: () => void;
  onEdit: (p: CampaignPlan) => void;
  onDuplicate: (p: CampaignPlan) => void;
  onOpenOccurrence: (o: Occurrence) => void;
}) {
  const toast = useToast();
  const confirm = useConfirm();
  const fail = useMutationError();
  const notice = useApprovalNotice();
  const detail = useResource(planId ? () => api.plan(planId) : null, [planId, refreshKey]);
  const today = todayEAT();
  const execs = useResource(planId ? () => api.planExecutions(planId, today, addDays(today, 30)) : null, [planId, today, refreshKey]);
  const [busy, setBusy] = useState<string | null>(null);
  const [entryDialog, setEntryDialog] = useState<{ entry: PlanEntry | null } | null>(null);

  const plan = detail.data?.plan ?? null;
  const entries = detail.data?.entries ?? [];
  const closed = plan ? ["CANCELLED", "COMPLETED"].includes(plan.status) : true;

  function refresh() {
    detail.reload();
    execs.reload();
    onChanged();
  }

  async function run(name: string, fn: () => Promise<CampaignPlan | unknown>, ok: string, description?: string) {
    setBusy(name);
    try {
      await fn();
      toast.success(ok, description);
      refresh();
    } catch (err) {
      fail(err, `Could not ${name} the plan`);
    } finally {
      setBusy(null);
    }
  }

  async function approve() {
    if (!plan) return;
    const ok = await confirm({
      title: `Approve “${plan.name}”?`,
      description: "Approval is a one-time sign-off that lets this plan execute unattended.",
      body: (
        <div className="space-y-2">
          <p>Approving binds exactly what is configured now:</p>
          <ul className="ml-4 list-disc space-y-0.5">
            <li>the content of every planned campaign and variant,</li>
            <li>their audience rules,</li>
            <li>the schedule: {entries.length} entr{entries.length === 1 ? "y" : "ies"}, dates and windows,</li>
            <li>and the campaign configuration (quotas, exclusions, channels).</li>
          </ul>
          <p>Any later edit to the plan, its entries or a planned campaign invalidates this approval until it is approved again.</p>
        </div>
      ),
      confirmLabel: "Approve plan",
    });
    if (ok === null) return;
    await run("approve", () => api.approvePlan(plan.id), "Plan approved", "Occurrences will execute within their windows.");
  }

  async function cancel() {
    if (!plan) return;
    const ok = await confirm({
      title: `Cancel “${plan.name}”?`,
      description: "All future occurrences of this plan are cancelled. Runs already in progress are not stopped by this action.",
      confirmLabel: "Cancel plan",
      cancelLabel: "Keep plan",
      tone: "danger",
    });
    if (ok === null) return;
    await run("cancel", () => api.planAction(plan.id, "cancel"), "Plan cancelled");
  }

  async function removeEntry(e: PlanEntry) {
    if (!plan) return;
    const ok = await confirm({
      title: "Remove this entry?",
      description: `${e.campaign_name} · ${entryWhen(e)} ${hhmm(e.window_start)}–${hhmm(e.window_end)}.${plan.approval.status === "APPROVED" ? " This invalidates the plan's approval." : ""}`,
      confirmLabel: "Remove entry",
      tone: "danger",
    });
    if (ok === null) return;
    setBusy(`del-${e.id}`);
    try {
      await api.deletePlanEntry(plan.id, e.id);
      toast.success("Entry removed");
      const before = plan;
      const after = await api.plan(plan.id).catch(() => null);
      notice(before, after?.plan);
      refresh();
    } catch (err) {
      fail(err, "Could not remove entry");
    } finally {
      setBusy(null);
    }
  }

  const columns: Column<PlanEntry>[] = [
    {
      id: "campaign",
      header: "Campaign",
      accessor: (e) => e.campaign_name,
      cell: (e) => (
        <div className="min-w-0">
          <p className="truncate font-medium">{e.campaign_name}</p>
          <p className="text-[12px] text-ink-faint">
            {e.channels.join(", ")} · {humanize(e.campaign_type)} · {humanize(e.intent)}
          </p>
        </div>
      ),
    },
    { id: "when", header: "When", accessor: (e) => e.day_of_week ?? e.day_of_month ?? e.date ?? "", cell: entryWhen },
    { id: "window", header: "Window", accessor: (e) => e.window_start, cell: (e) => <span data-tabular>{hhmm(e.window_start)}–{hhmm(e.window_end)}</span> },
    { id: "priority", header: "Priority", accessor: (e) => e.priority, align: "right" },
    { id: "target", header: "Daily target", accessor: (e) => e.daily_target, align: "right", cell: (e) => (e.daily_target == null ? "Campaign default" : fmtNumber(e.daily_target)) },
    { id: "carry", header: "Unfinished", accessor: (e) => e.carry_over, cell: (e) => (e.carry_over === "NEXT_WINDOW" ? "Carry over" : "Stop"), defaultHidden: true },
    ...(perms.edit && !closed
      ? [
          {
            id: "actions",
            header: <span className="sr-only">Actions</span>,
            menuLabel: "Actions",
            hideable: false,
            align: "right" as const,
            cell: (e: PlanEntry) => (
              <div className="flex justify-end gap-1">
                <Button size="icon-sm" variant="ghost" aria-label={`Edit entry for ${e.campaign_name}`} onClick={() => setEntryDialog({ entry: e })}>
                  <Pencil className="h-4 w-4" />
                </Button>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label={`Remove entry for ${e.campaign_name}`}
                  loading={busy === `del-${e.id}`}
                  onClick={() => removeEntry(e)}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </div>
            ),
          },
        ]
      : []),
  ];

  const upcoming = sortOccurrences(execs.data ?? []).slice(0, 12);

  return (
    <Drawer
      open={planId != null}
      onClose={onClose}
      width="xl"
      title={plan?.name ?? "Plan"}
      description={plan ? `${RECURRENCE_LABEL[plan.recurrence]} · from ${fmtDate(plan.start_date)}${plan.end_date ? ` to ${fmtDate(plan.end_date)}` : ", open-ended"}` : undefined}
    >
      {detail.error && !detail.data ? (
        <ErrorState error={detail.error} moduleName="Planner" onRetry={detail.reload} />
      ) : !plan ? (
        <SkeletonRows rows={6} />
      ) : (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge dot>{plan.status}</Badge>
            {approvalBadge(plan)}
            <span className="text-[12.5px] text-ink-faint">Updated {fmtDateTime(plan.updated_at)}</span>
          </div>
          {plan.description && <p className="text-[13.5px] leading-relaxed text-ink-muted">{plan.description}</p>}

          <div className="flex flex-wrap gap-2">
            {perms.edit && !closed && (
              <Button size="sm" variant="outline" icon={<Pencil />} onClick={() => onEdit(plan)}>
                Edit plan
              </Button>
            )}
            {perms.approve && !closed && plan.approval.status !== "APPROVED" && (
              <Button size="sm" icon={<BadgeCheck />} loading={busy === "approve"} disabled={entries.length === 0} onClick={approve}
                title={entries.length === 0 ? "Add at least one entry first" : undefined}>
                Approve plan
              </Button>
            )}
            {perms.operate && ["ACTIVE", "APPROVED"].includes(plan.status) && (
              <Button size="sm" variant="outline" icon={<Pause />} loading={busy === "pause"}
                onClick={() => run("pause", () => api.planAction(plan.id, "pause"), "Plan paused", "No new occurrences start until it is resumed.")}>
                Pause
              </Button>
            )}
            {perms.operate && plan.status === "PAUSED" && (
              <Button size="sm" variant="outline" icon={<Play />} loading={busy === "resume"}
                onClick={() => run("resume", () => api.planAction(plan.id, "resume"), "Plan resumed")}>
                Resume
              </Button>
            )}
            {perms.edit && (
              <Button size="sm" variant="ghost" icon={<Copy />} onClick={() => onDuplicate(plan)}>
                Duplicate
              </Button>
            )}
            {perms.operate && !closed && (
              <Button size="sm" variant="danger" icon={<XCircle />} loading={busy === "cancel"} onClick={cancel}>
                Cancel plan
              </Button>
            )}
          </div>

          {plan.approval.status === "INVALIDATED" && (
            <Alert tone="error" title="Approval invalidated">
              {plan.approval.invalidated_reason ?? "The plan changed after it was approved."} Occurrences will not execute until the plan is approved again.
            </Alert>
          )}

          <Section title="Approval" description="One-time approval binding content, audience rules, schedule and configuration.">
            <DescriptionList
              items={[
                ["Status", humanize(plan.approval.status)],
                ["Approved by", plan.approval.approved_by_name ?? "—"],
                ["Approved at", fmtDateTime(plan.approval.approved_at)],
              ]}
            />
          </Section>

          <div className="overflow-hidden rounded-xl border border-line bg-surface">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
              <div>
                <h3 className="text-[13.5px] font-semibold text-ink">Entries</h3>
                <p className="text-[12.5px] text-ink-faint">Windows stay within the mandatory 08:00–18:30 EAT campaign hours.</p>
              </div>
              {perms.edit && !closed && (
                <Button size="sm" icon={<Plus />} onClick={() => setEntryDialog({ entry: null })}>
                  Add entry
                </Button>
              )}
            </div>
            <DataTable
              id="planner-entries"
              data={entries}
              columns={columns}
              rowKey={(e) => e.id}
              searchable={false}
              pageSize={25}
              dense
              empty={<EmptyState compact icon={<CalendarClock />} title="No entries yet" description="Add a campaign, a day and a window to start planning." />}
            />
          </div>

          <Section title="Next 30 days" description="Executions this plan will produce.">
            {execs.error && !execs.data ? (
              <ErrorState compact error={execs.error} moduleName="Plan executions" onRetry={execs.reload} />
            ) : !execs.data ? (
              <SkeletonRows rows={3} className="p-0" />
            ) : upcoming.length === 0 ? (
              <p className="text-[13px] text-ink-muted">No executions in the next 30 days.</p>
            ) : (
              <ul className="grid gap-2 sm:grid-cols-2">
                {upcoming.map((o, i) => (
                  <li key={i}>
                    <p className="mb-1 text-[11.5px] font-medium text-ink-faint">{fmtDate(o.date, { weekday: true })}</p>
                    <OccurrenceChip o={o} onOpen={onOpenOccurrence} />
                  </li>
                ))}
              </ul>
            )}
            {execs.data?.some((o) => o.warnings.length || o.status === "BLOCKED") && (
              <p className="mt-3 flex items-center gap-1.5 text-[12.5px] text-warning-ink">
                <ShieldAlert className="h-4 w-4" aria-hidden="true" /> Some executions have conflicts or capacity warnings. Open them for details.
              </p>
            )}
          </Section>

          {entryDialog && (
            <EntryFormDialog
              open
              plan={plan}
              entry={entryDialog.entry}
              onClose={() => setEntryDialog(null)}
              onSaved={async () => {
                setEntryDialog(null);
                const after = await api.plan(plan.id).catch(() => null);
                notice(plan, after?.plan);
                refresh();
              }}
            />
          )}
        </div>
      )}
    </Drawer>
  );
}
