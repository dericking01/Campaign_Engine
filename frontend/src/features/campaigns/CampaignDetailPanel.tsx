"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  Archive,
  ArchiveRestore,
  BrainCircuit,
  CheckCircle2,
  Copy,
  GitBranch,
  LayoutList,
  Pencil,
  Rocket,
  ShieldCheck,
  Users,
  X,
  XCircle,
} from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDate, fmtDateTime, fmtNumber, humanize, todayEAT } from "@/lib/format";
import type { AudienceMembersPage, CampaignDetail, CampaignRun } from "@/types";
import {
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  DataTable,
  DescriptionList,
  EmptyState,
  ErrorState,
  Input,
  Section,
  Skeleton,
  SkeletonRows,
  TabPanel,
  Tabs,
  useConfirm,
  useToast,
} from "@/components/ui";
import { ScheduleEditor } from "./ScheduleEditor";
import { VariantsEditor } from "./VariantsEditor";

const ACTIVE_RUN = ["PENDING", "AUDIENCE_GENERATING", "READY", "SCHEDULED", "RUNNING", "PAUSED"];
const PREVIEWABLE = ["READY", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED"];
type TabKey = "overview" | "strategy" | "runs";

function approvalTone(c: CampaignDetail): "success" | "warning" | "danger" {
  if (c.approval.approved) return "success";
  return c.approval_status === "REJECTED" ? "danger" : "warning";
}

export function CampaignDetailPanel({
  campaignId,
  onEdit,
  onChanged,
  onClose,
}: {
  campaignId: number;
  onEdit: (c: CampaignDetail) => void;
  onChanged: (selectId?: number) => void;
  onClose: () => void;
}) {
  const { can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const [tab, setTab] = useState<TabKey>("overview");
  const detail = useResource(() => api.campaignDetail(campaignId), [campaignId]);
  const [runs, setRuns] = useState<CampaignRun[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [authoriseAutomation, setAuthoriseAutomation] = useState(false);
  const [runDate, setRunDate] = useState(todayEAT());
  const [membersRunId, setMembersRunId] = useState<number | null>(null);
  const [members, setMembers] = useState<AudienceMembersPage | null>(null);
  const reloadDetail = detail.reload;

  const loadRuns = useCallback(() => {
    api
      .campaignRuns()
      .then((all) => setRuns(all.filter((r) => r.campaign_id === campaignId).sort((a, b) => b.id - a.id)))
      .catch(() => setRuns((r) => r ?? []));
  }, [campaignId]);

  const refresh = useCallback(() => {
    reloadDetail();
    loadRuns();
  }, [reloadDetail, loadRuns]);

  useEffect(() => loadRuns(), [loadRuns]);
  useEffect(() => {
    if (!runs?.some((r) => ["PENDING", "AUDIENCE_GENERATING"].includes(r.status))) return;
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, [runs, refresh]);
  useEffect(() => {
    if (membersRunId == null) return setMembers(null);
    api.audienceMembers(membersRunId, 50, 0).then(setMembers).catch(() => setMembers(null));
  }, [membersRunId]);

  async function act(name: string, fn: () => Promise<unknown>, ok: string, after?: (r: unknown) => void) {
    setBusy(name);
    try {
      const r = await fn();
      toast.success(ok);
      after?.(r);
      refresh();
      onChanged();
    } catch (err) {
      toast.error(`Could not ${name}`, errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (detail.error && !detail.data) {
    return (
      <Card className="mt-6">
        <ErrorState error={detail.error} title="Could not load this campaign" onRetry={detail.reload} />
      </Card>
    );
  }
  const c = detail.data;
  if (!c) {
    return (
      <Card className="mt-6" aria-busy="true">
        <Skeleton className="h-6 w-64" />
        <Skeleton className="mt-3 h-4 w-96 max-w-full" />
        <SkeletonRows rows={4} className="px-0" />
      </Card>
    );
  }

  const archived = !!c.archived_at;
  const hasActiveRun = c.active_run_id != null;
  const canConfigure = can("campaign:configure");

  async function approve(campaign: CampaignDetail) {
    const note = await confirm({
      title: `Approve “${campaign.name}”?`,
      description: "Approval binds the exact configuration, content, audience rules and schedule shown. Any later change returns the campaign to pending approval.",
      body: authoriseAutomation ? (
        <p>
          <b className="text-ink">Automation is authorised:</b> runs will start unattended on the schedule.
        </p>
      ) : (
        <p>Runs will still need a manual start (automation not authorised).</p>
      ),
      reason: { label: "Approval note", placeholder: "e.g. Content reviewed with marketing" },
      confirmLabel: "Approve campaign",
    });
    if (note === null) return;
    act("approve", () => api.approveCampaign(campaign.id, note, authoriseAutomation), "Campaign approved.");
  }

  async function reject(campaign: CampaignDetail) {
    const note = await confirm({
      title: `Reject “${campaign.name}”?`,
      description: "The campaign cannot run and any automation authorisation is removed.",
      reason: { label: "Reason", required: true, placeholder: "What must change before approval?" },
      confirmLabel: "Reject",
      tone: "danger",
    });
    if (note === null) return;
    act("reject", () => api.rejectCampaign(campaign.id, note), "Campaign rejected; automation removed.");
  }

  async function toggleArchive(campaign: CampaignDetail) {
    if (!archived) {
      const ok = await confirm({
        title: `Archive “${campaign.name}”?`,
        description: "Its schedule is cancelled and it disappears from the default list. You can unarchive it later.",
        confirmLabel: "Archive",
        tone: "danger",
      });
      if (ok === null) return;
    }
    act(archived ? "unarchive" : "archive", () => api.archiveCampaign(campaign.id, !archived), archived ? "Campaign unarchived." : "Archived; schedule cancelled.");
  }

  async function generate(campaign: CampaignDetail) {
    const ok = await confirm({
      title: `Generate the audience for ${fmtDate(runDate)}?`,
      description:
        "Creates a run and builds its audience from the current base version with DND, subscriber, cooldown and frequency-cap exclusions. Nothing is sent until the run is started.",
      confirmLabel: "Generate audience",
    });
    if (ok === null) return;
    act("generate audience", () => api.createCampaignRun(campaign.id, runDate), `Audience generation requested for ${fmtDate(runDate)}.`);
  }

  return (
    <Card className="mt-6 animate-slide-up" padded={false} aria-label={`Campaign ${c.name}`}>
      <div className="border-b border-line p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <p className="eyebrow mb-1.5">Campaign #{c.id}</p>
            <h2 className="text-[19px] font-semibold tracking-tight text-ink">{c.name}</h2>
            <p className="mt-1 max-w-2xl text-[13px] text-ink-muted">{c.description ?? "Configure, approve and schedule this campaign."}</p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {archived && <Badge tone="neutral">Archived</Badge>}
              <span data-testid="approval-badge">
                <Badge tone={approvalTone(c)} dot>
                  {c.approval.changed_since_approval ? "CHANGED SINCE APPROVAL" : c.approval_status ?? "PENDING_APPROVAL"}
                </Badge>
              </span>
              {c.automation_enabled && c.approval.approved && <Badge tone="brand">Automation authorised</Badge>}
              <Badge tone="info">{c.campaign_type === "AB" ? "A/B test" : humanize(c.campaign_type ?? "GENERAL")}</Badge>
              {c.intent && <Badge tone="neutral">{humanize(c.intent)}</Badge>}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {canConfigure && !archived && (
              <Button
                size="sm"
                variant="outline"
                icon={<Pencil />}
                disabled={hasActiveRun}
                title={hasActiveRun ? "A run is active - stop or finish it before editing" : undefined}
                onClick={() => onEdit(c)}
              >
                Edit
              </Button>
            )}
            {can("campaign:create") && (
              <Button
                size="sm"
                variant="outline"
                icon={<Copy />}
                loading={busy === "duplicate"}
                onClick={() => act("duplicate", () => api.duplicateCampaign(c.id), "Duplicated - the copy needs its own approval.", (r) => onChanged((r as { id: number }).id))}
              >
                Duplicate
              </Button>
            )}
            {canConfigure && (
              <Button
                size="sm"
                variant="ghost"
                icon={archived ? <ArchiveRestore /> : <Archive />}
                loading={busy === "archive" || busy === "unarchive"}
                disabled={hasActiveRun && !archived}
                onClick={() => toggleArchive(c)}
              >
                {archived ? "Unarchive" : "Archive"}
              </Button>
            )}
            <Link
              href={`/intelligence?campaign=${c.id}`}
              className="focus-ring inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[13px] font-medium text-accent-ink hover:bg-accent-soft"
            >
              <BrainCircuit className="h-4 w-4" aria-hidden="true" /> Open in Intelligence
            </Link>
            <Button size="icon-sm" variant="ghost" aria-label="Close campaign detail" onClick={onClose}>
              <X className="h-4 w-4" />
            </Button>
          </div>
        </div>
        {detail.error && (
          <Alert tone="warning" className="mt-4">
            Showing the last loaded state: {errorMessage(detail.error)}
          </Alert>
        )}
      </div>

      <div className="px-5 sm:px-6">
        <Tabs
          idBase={`campaign-${c.id}`}
          aria-label="Campaign sections"
          value={tab}
          onChange={setTab}
          items={[
            { key: "overview", label: "Overview", icon: <LayoutList /> },
            { key: "strategy", label: "Strategy & variants", icon: <GitBranch /> },
            { key: "runs", label: "Runs & audience", icon: <Rocket />, count: runs?.length ?? null },
          ]}
        />
      </div>

      <div className="p-5 sm:p-6">
        {tab === "overview" && (
          <TabPanel idBase={`campaign-${c.id}`} tabKey="overview" className="space-y-5">
            <div className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
              <Section title="Configuration">
                <DescriptionList
                  items={[
                    ["Channels", c.channels.join(", ")],
                    [(c.bases?.length ?? 1) > 1 ? "Bases" : "Base", c.bases?.map((b) => b.name).join(", ") || `#${c.base_id}`],
                    ["Subscriber policy", humanize(c.subscriber_policy ?? "EXCLUDE_SUBSCRIBED")],
                    ["Lifecycle segment", c.lifecycle_segment ? humanize(c.lifecycle_segment) : "Any"],
                    ["Exclusions", c.product_exclusion_codes.join(", ") || "none"],
                    ["DND list", c.dnd_list_id ? `#${c.dnd_list_id}` : "none"],
                    ["Cooldown", `${c.cooldown_days} days${c.cooldown_category ? ` (${c.cooldown_category})` : ""}`],
                    [
                      "Allocation",
                      `${c.zone_quota_mode === "PERCENT" ? `${fmtNumber(c.daily_target)} / day, by %` : "absolute per zone"} · ${c.zone_allocations
                        .map((a) => {
                          const base = (c.bases?.length ?? 1) > 1 ? c.bases?.find((b) => b.id === a.base_id)?.name : undefined;
                          return `${a.zone_code}${base ? ` (${base})` : ""} ${a.allocation_value}`;
                        })
                        .join(", ")}`,
                    ],
                    ["Sender", c.sender_id || "channel default"],
                    ["Staff copies", c.include_staff_notifications ? "yes" : "no"],
                  ]}
                />
                <h4 className="mb-2 mt-5 text-[13px] font-semibold text-ink">
                  Content{c.content_source === "TEMPLATE" && <span className="ml-2 font-normal text-ink-faint">from approved template</span>}
                </h4>
                <div className="space-y-2.5">
                  {c.channels.map((ch) => (
                    <div key={ch}>
                      <p className="mb-1 flex items-center gap-2 text-[12.5px] font-medium text-ink">
                        {ch}
                        {c.content[ch] && (
                          <span className="font-normal text-ink-faint">
                            {c.content[ch].encoding} · {c.content[ch].characters} chars · {c.content[ch].segments} seg
                          </span>
                        )}
                      </p>
                      <p className="whitespace-pre-wrap rounded-lg border border-line bg-surface px-3 py-2 text-[12.5px] text-ink-muted">
                        {c.effective_messages?.[ch] || c.channel_messages[ch] || c.message_template || "—"}
                      </p>
                    </div>
                  ))}
                </div>
                {c.content_errors.length > 0 && (
                  <Alert tone="error" className="mt-3">
                    {c.content_errors.join("; ")}
                  </Alert>
                )}
              </Section>

              <Section
                title={
                  <span className="flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 text-ink-faint" aria-hidden="true" /> Approval
                  </span>
                }
                description="Approval covers the exact configuration, content, variants and schedule shown. Any change returns the campaign to pending approval and removes automation authorisation. No run can start without approval."
              >
                {c.approved_at && (
                  <p className="mb-3 text-[12.5px] text-ink-muted">
                    Approved {fmtDateTime(c.approved_at)} by user #{c.approved_by}
                    {c.approval_note ? ` — “${c.approval_note}”` : ""}
                  </p>
                )}
                {c.approval.changed_since_approval && (
                  <Alert tone="warning" className="mb-3">
                    The configuration changed after approval. Re-approve before the next run.
                  </Alert>
                )}
                {c.approval.approved && !c.approval.changed_since_approval ? (
                  // Approved and unchanged: nothing to decide. The controls come back
                  // as soon as any change returns the campaign to pending approval.
                  <div className="flex flex-wrap items-center gap-2" data-testid="approval-current">
                    <Badge tone="success" dot>
                      Approved, unchanged since approval
                    </Badge>
                    {can("campaign:approve") && !archived && (
                      <Button size="xs" variant="ghost" icon={<XCircle />} loading={busy === "reject"} onClick={() => reject(c)}>
                        Withdraw approval
                      </Button>
                    )}
                  </div>
                ) : can("campaign:approve") && !archived ? (
                  <div className="space-y-4">
                    <Checkbox
                      label="Authorise unattended automatic execution"
                      description="Runs start on the schedule without a manual start."
                      checked={authoriseAutomation}
                      onChange={(e) => setAuthoriseAutomation(e.target.checked)}
                    />
                    <div className="flex flex-wrap gap-2">
                      <Button size="sm" icon={<CheckCircle2 />} loading={busy === "approve"} data-testid="approve-btn" onClick={() => approve(c)}>
                        Approve
                      </Button>
                      <Button size="sm" variant="danger" icon={<XCircle />} loading={busy === "reject"} onClick={() => reject(c)}>
                        Reject
                      </Button>
                    </div>
                  </div>
                ) : (
                  !archived && <p className="text-[12.5px] text-ink-faint">Your role cannot approve campaigns.</p>
                )}
              </Section>
            </div>

            <ScheduleEditor c={c} canConfigure={canConfigure} onChanged={refresh} />
          </TabPanel>
        )}

        {tab === "strategy" && (
          <TabPanel idBase={`campaign-${c.id}`} tabKey="strategy">
            <VariantsEditor campaign={c} canEdit={canConfigure} onSaved={refresh} />
          </TabPanel>
        )}

        {tab === "runs" && (
          <TabPanel idBase={`campaign-${c.id}`} tabKey="runs" className="space-y-5">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <div className="w-full sm:w-56">
                <Input size="sm" label="Manual run date" type="date" value={runDate} onChange={(e) => setRunDate(e.target.value)} />
              </div>
              <Button
                size="sm"
                icon={<Rocket />}
                disabled={!canConfigure || archived || hasActiveRun}
                title={hasActiveRun ? "A run is already active for this campaign" : undefined}
                loading={busy === "generate audience"}
                onClick={() => generate(c)}
              >
                Generate audience
              </Button>
            </div>
            <div className="overflow-hidden rounded-xl border border-line">
              <DataTable
                id="campaign-runs"
                data={runs}
                loading={!runs}
                rowKey={(r) => r.id}
                searchable={false}
                pageSize={10}
                initialSort={{ id: "id", desc: true }}
                empty={<EmptyState compact icon={<Rocket />} title="No runs yet" description="Generate an audience to create the first run." />}
                columns={[
                  { id: "id", header: "Run", accessor: (r) => r.id, cell: (r) => <span className="font-medium">#{r.id}</span> },
                  { id: "date", header: "Date", accessor: (r) => r.run_date, cell: (r) => fmtDate(r.run_date) },
                  {
                    id: "status",
                    header: "Status",
                    accessor: (r) => r.status,
                    cell: (r) => (
                      <span className="flex flex-wrap items-center gap-2">
                        <Badge dot>{r.status}</Badge>
                        {r.status_reason && <span className="text-[12px] text-ink-faint">{r.status_reason}</span>}
                      </span>
                    ),
                  },
                  {
                    id: "actions",
                    header: "",
                    hideable: false,
                    align: "right",
                    cell: (r) => (
                      <div className="flex justify-end gap-2">
                        {PREVIEWABLE.includes(r.status) && (
                          <Button size="xs" variant="outline" icon={<Users />} onClick={() => setMembersRunId(membersRunId === r.id ? null : r.id)}>
                            {membersRunId === r.id ? "Hide audience" : "Audience sample"}
                          </Button>
                        )}
                        {r.status === "FAILED" && canConfigure && (
                          <Button size="xs" variant="outline" onClick={() => act("regenerate", () => api.regenerateAudience(r.id), "Regeneration requested.")}>
                            Regenerate
                          </Button>
                        )}
                        {ACTIVE_RUN.includes(r.status) && (
                          <Link href={`/runs?run=${r.id}`} className="focus-ring inline-flex h-7 items-center rounded-md px-2 text-[12px] font-medium text-accent-ink hover:bg-accent-soft">
                            Monitor
                          </Link>
                        )}
                      </div>
                    ),
                  },
                ]}
              />
            </div>
            {members && (
              <Section
                title={`Audience sample — run #${membersRunId}`}
                description={`${fmtNumber(members.total)} members · first 50 shown · MSISDNs are masked without PII permission.`}
              >
                <div className="grid grid-cols-1 gap-x-4 gap-y-1 font-mono text-[12px] sm:grid-cols-2 lg:grid-cols-4">
                  {members.items.map((m, i) => (
                    <span key={i} className="text-ink">
                      {m.customer_msisdn} <span className="text-ink-faint">{m.zone}</span>
                    </span>
                  ))}
                </div>
              </Section>
            )}
          </TabPanel>
        )}
      </div>
    </Card>
  );
}
