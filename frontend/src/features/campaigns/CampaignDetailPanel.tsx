"use client";

import { useCallback, useEffect, useState } from "react";
import { Archive, CalendarClock, CheckCircle2, Copy, Pencil, Rocket, ShieldCheck, Users, XCircle } from "lucide-react";
import { api, ApiError } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { AudienceMembersPage, CampaignDetail, CampaignRun, ScheduleConfig } from "@/types";
import { Alert, Badge, Button, Card, CardHeader, Checkbox, EmptyState, Input, Select, Table, TBody, TD, TH, THead, TR } from "@/components/ui";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const ACTIVE_RUN = ["PENDING", "AUDIENCE_GENERATING", "READY", "SCHEDULED", "RUNNING", "PAUSED"];
const todayEAT = () => new Date(Date.now() + 3 * 3600_000).toISOString().slice(0, 10);

type Msg = { text: string; tone: "success" | "error" | "warning" } | null;

function approvalTone(c: CampaignDetail): "success" | "warning" | "danger" {
  if (c.approval.approved) return "success";
  return c.approval_status === "REJECTED" ? "danger" : "warning";
}

export function CampaignDetailPanel({
  campaignId,
  onEdit,
  onChanged,
}: {
  campaignId: number;
  onEdit: (c: CampaignDetail) => void;
  onChanged: (selectId?: number) => void;
}) {
  const { can } = useAuth();
  const [c, setC] = useState<CampaignDetail | null>(null);
  const [runs, setRuns] = useState<CampaignRun[] | null>(null);
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [authoriseAutomation, setAuthoriseAutomation] = useState(false);
  const [runDate, setRunDate] = useState(todayEAT());
  const [membersRunId, setMembersRunId] = useState<number | null>(null);
  const [members, setMembers] = useState<AudienceMembersPage | null>(null);
  const [sched, setSched] = useState<ScheduleConfig>({
    schedule_type: "RECURRING", weekdays: [1, 2, 3, 4, 5], window_start: "08:00", window_end: "18:30",
    prepare_minutes_before: 30, continue_next_window: false, catch_up_missed: false, start_date: todayEAT(),
  });

  const refresh = useCallback(() => {
    api.campaignDetail(campaignId).then((d) => {
      setC(d);
      if (d.schedule) {
        setSched({ ...d.schedule, window_start: d.schedule.window_start.slice(0, 5),
          window_end: d.schedule.window_end.slice(0, 5) });
      }
    }).catch(() => setC(null));
    api.campaignRuns()
      .then((all) => setRuns(all.filter((r) => r.campaign_id === campaignId).sort((a, b) => b.id - a.id)))
      .catch(() => setRuns([]));
  }, [campaignId]);

  useEffect(() => { refresh(); }, [refresh]);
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
    setMsg(null);
    try {
      const r = await fn();
      setMsg({ text: ok, tone: "success" });
      after?.(r);
      refresh();
      onChanged();
    } catch (err) {
      setMsg({ text: err instanceof ApiError ? err.message : `Could not ${name}`, tone: "error" });
    } finally {
      setBusy(null);
    }
  }

  if (!c) return <Card className="mt-5"><p className="text-[13.5px] text-ink-muted">Loading campaign…</p></Card>;
  const archived = !!c.archived_at;
  const hasActiveRun = c.active_run_id != null;

  return (
    <Card className="mt-5 animate-slide-up">
      <CardHeader
        title={c.name}
        description={c.description ?? "Configure, approve and schedule this campaign."}
        action={
          <div className="flex gap-2">
            {archived && <Badge tone="neutral">Archived</Badge>}
            <span data-testid="approval-badge">
              <Badge tone={approvalTone(c)}>
                {c.approval.changed_since_approval ? "CHANGED SINCE APPROVAL" : c.approval_status}
              </Badge>
            </span>
            {c.automation_enabled && c.approval.approved && <Badge tone="brand">Automation authorised</Badge>}
          </div>
        }
      />

      {msg && <Alert tone={msg.tone === "success" ? "success" : msg.tone === "warning" ? "warning" : "error"} className="mb-4">{msg.text}</Alert>}

      <div className="mb-5 flex flex-wrap gap-2">
        {can("campaign:configure") && !archived && (
          <Button size="sm" variant="outline" icon={<Pencil />} disabled={hasActiveRun}
            title={hasActiveRun ? "A run is active - stop or finish it before editing" : undefined}
            onClick={() => onEdit(c)}>Edit</Button>
        )}
        {can("campaign:create") && (
          <Button size="sm" variant="outline" icon={<Copy />} loading={busy === "duplicate"}
            onClick={() => act("duplicate", () => api.duplicateCampaign(c.id), "Duplicated - the copy needs its own approval.",
              (r) => onChanged((r as { id: number }).id))}>Duplicate</Button>
        )}
        {can("campaign:configure") && (
          <Button size="sm" variant="ghost" icon={<Archive />} loading={busy === "archive"} disabled={hasActiveRun && !archived}
            onClick={() => act("archive", () => api.archiveCampaign(c.id, !archived), archived ? "Unarchived." : "Archived; schedule cancelled.")}>
            {archived ? "Unarchive" : "Archive"}
          </Button>
        )}
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <section className="rounded-lg border border-line p-4">
          <h3 className="mb-2 text-[13px] font-semibold text-ink">Configuration</h3>
          <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-[12.5px]">
            <dt className="text-ink-faint">Channels</dt><dd>{c.channels.join(", ")}</dd>
            <dt className="text-ink-faint">Base</dt><dd>#{c.base_id}</dd>
            <dt className="text-ink-faint">Exclusions</dt><dd>{c.product_exclusion_codes.join(", ") || "none"}</dd>
            <dt className="text-ink-faint">Cooldown</dt><dd>{c.cooldown_days} days</dd>
            <dt className="text-ink-faint">Allocation</dt>
            <dd>{c.zone_quota_mode === "PERCENT" ? `${c.daily_target?.toLocaleString()} / day, %` : "absolute"} ·{" "}
              {c.zone_allocations.map((a) => `${a.zone_code} ${a.allocation_value}`).join(", ")}</dd>
            <dt className="text-ink-faint">Sender</dt><dd>{c.sender_id || "channel default"}</dd>
          </dl>
          <h3 className="mb-1 mt-4 text-[13px] font-semibold text-ink">Content</h3>
          {c.channels.map((ch) => (
            <div key={ch} className="mb-2 text-[12.5px]">
              <span className="font-medium">{ch}</span>{" "}
              {c.content[ch] && <span className="text-ink-faint">({c.content[ch].encoding}, {c.content[ch].segments} seg)</span>}
              <p className="whitespace-pre-wrap rounded bg-surface-subtle px-2 py-1 text-ink-muted">
                {c.channel_messages[ch] || c.message_template || "—"}
              </p>
            </div>
          ))}
          {c.content_errors.length > 0 && <Alert tone="error">{c.content_errors.join("; ")}</Alert>}
        </section>

        <section className="rounded-lg border border-line p-4">
          <h3 className="mb-2 flex items-center gap-2 text-[13px] font-semibold text-ink"><ShieldCheck className="h-4 w-4" /> Approval</h3>
          <p className="mb-3 text-[12.5px] text-ink-muted">
            Approval covers the exact configuration, content and schedule shown. Any change returns the campaign to
            pending approval and removes automation authorisation. No run can start without approval.
          </p>
          {c.approved_at && (
            <p className="mb-3 text-[12px] text-ink-faint">Approved {new Date(c.approved_at).toLocaleString()} by user #{c.approved_by}
              {c.approval_note ? ` - "${c.approval_note}"` : ""}</p>
          )}
          {can("campaign:approve") && !archived && (
            <div className="space-y-3">
              <Input label="Approval note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Content reviewed with marketing" />
              <Checkbox label="Authorise unattended automatic execution on the schedule" checked={authoriseAutomation}
                onChange={(e) => setAuthoriseAutomation(e.target.checked)} />
              <div className="flex gap-2">
                <Button size="sm" icon={<CheckCircle2 />} loading={busy === "approve"} data-testid="approve-btn"
                  onClick={() => act("approve", () => api.approveCampaign(c.id, note, authoriseAutomation), "Approved.")}>Approve</Button>
                <Button size="sm" variant="danger" icon={<XCircle />} loading={busy === "reject"}
                  onClick={() => act("reject", () => api.rejectCampaign(c.id, note), "Rejected; automation removed.")}>Reject</Button>
              </div>
            </div>
          )}
        </section>
      </div>

      <section className="mt-5 rounded-lg border border-line p-4" data-testid="schedule-editor">
        <h3 className="mb-1 flex items-center gap-2 text-[13px] font-semibold text-ink"><CalendarClock className="h-4 w-4" /> Schedule (Africa/Dar_es_Salaam)</h3>
        <p className="mb-3 text-[12.5px] text-ink-muted">
          Status: <Badge>{c.schedule?.status ?? "NONE"}</Badge>{" "}
          {c.next_planned_dates.length > 0 && <>Next: {c.next_planned_dates.join(", ")}</>}
        </p>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Select label="Type" value={sched.schedule_type}
            onChange={(e) => setSched({ ...sched, schedule_type: e.target.value as ScheduleConfig["schedule_type"] })}>
            <option value="RECURRING">Recurring</option>
            <option value="ONE_TIME">One time</option>
          </Select>
          {sched.schedule_type === "ONE_TIME" ? (
            <Input label="Date" type="date" value={sched.run_date ?? ""} onChange={(e) => setSched({ ...sched, run_date: e.target.value })} />
          ) : (
            <>
              <Input label="From" type="date" value={sched.start_date ?? ""} onChange={(e) => setSched({ ...sched, start_date: e.target.value || null })} />
              <Input label="Until (optional)" type="date" value={sched.end_date ?? ""} onChange={(e) => setSched({ ...sched, end_date: e.target.value || null })} />
            </>
          )}
          <Input label="Prepare (minutes before)" type="number" min={0} max={720} value={sched.prepare_minutes_before}
            onChange={(e) => setSched({ ...sched, prepare_minutes_before: Number(e.target.value) })} />
          <Input label="Window start" type="time" value={sched.window_start} onChange={(e) => setSched({ ...sched, window_start: e.target.value })} />
          <Input label="Window end" type="time" value={sched.window_end} onChange={(e) => setSched({ ...sched, window_end: e.target.value })} />
        </div>
        {sched.schedule_type === "RECURRING" && (
          <div className="mt-3 flex flex-wrap gap-4">
            {WEEKDAYS.map((d, i) => (
              <Checkbox key={d} label={d} checked={(sched.weekdays ?? []).includes(i + 1)}
                onChange={() => {
                  const w = new Set(sched.weekdays ?? []);
                  if (w.has(i + 1)) w.delete(i + 1); else w.add(i + 1);
                  setSched({ ...sched, weekdays: Array.from(w).sort() });
                }} />
            ))}
          </div>
        )}
        <div className="mt-3 flex flex-wrap gap-5">
          <Checkbox label="Continue unfinished run in the next window (otherwise it is stopped)" checked={sched.continue_next_window}
            onChange={(e) => setSched({ ...sched, continue_next_window: e.target.checked })} />
          <Checkbox label="Catch up a missed start later in the window (default: skip)" checked={sched.catch_up_missed}
            onChange={(e) => setSched({ ...sched, catch_up_missed: e.target.checked })} />
        </div>
        {can("campaign:configure") && !archived && (
          <div className="mt-4 flex flex-wrap gap-2">
            <Button size="sm" loading={busy === "schedule"} data-testid="save-schedule"
              onClick={() => act("schedule", () => api.setSchedule(c.id, sched), "Schedule saved.",
                (r) => (r as { approval_reset: boolean }).approval_reset &&
                  setMsg({ text: "Schedule saved - the change voided the approval; re-approve to run.", tone: "warning" }))}>
              Save schedule
            </Button>
            {c.schedule && c.schedule.status === "ACTIVE" && (
              <Button size="sm" variant="outline" onClick={() => act("disable", () => api.scheduleAction(c.id, "disable"), "Schedule disabled.")}>Disable</Button>
            )}
            {c.schedule && c.schedule.status === "DISABLED" && (
              <Button size="sm" variant="outline" onClick={() => act("enable", () => api.scheduleAction(c.id, "enable"), "Schedule enabled.")}>Enable</Button>
            )}
            {c.schedule && (
              <Button size="sm" variant="danger" onClick={() => act("cancel", () => api.scheduleAction(c.id, "cancel"), "Schedule cancelled.")}>Cancel schedule</Button>
            )}
          </div>
        )}
        {c.schedule_executions.length > 0 && (
          <div className="mt-4">
            <p className="mb-1 text-[12px] font-semibold uppercase tracking-wide text-ink-faint">Automation decisions</p>
            <Table>
              <THead><TR><TH>Date</TH><TH>Decision</TH><TH>Run</TH><TH>Detail</TH></TR></THead>
              <TBody>
                {c.schedule_executions.map((e) => (
                  <TR key={`${e.planned_date}-${e.action}`}>
                    <TD>{e.planned_date}</TD><TD><Badge>{e.action}</Badge></TD>
                    <TD>{e.campaign_run_id ?? "—"}</TD><TD className="text-[12px] text-ink-muted">{e.detail ?? ""}</TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </div>
        )}
      </section>

      <section className="mt-5">
        <div className="flex flex-col gap-3 border-b border-line pb-4 sm:flex-row sm:items-end">
          <div className="w-full sm:w-56">
            <Input label="Manual run date" type="date" value={runDate} onChange={(e) => setRunDate(e.target.value)} />
          </div>
          <Button icon={<Rocket />} disabled={!can("campaign:configure") || archived || hasActiveRun} loading={busy === "generate"}
            onClick={() => act("generate", () => api.createCampaignRun(c.id, runDate), `Audience generation requested for ${runDate}.`)}>
            Generate audience (preview)
          </Button>
        </div>
        {!runs ? null : runs.length === 0 ? (
          <EmptyState icon={<Rocket />} title="No runs yet" />
        ) : (
          <Table>
            <THead><TR><TH>Run</TH><TH>Date</TH><TH>Status</TH><TH /></TR></THead>
            <TBody>
              {runs.slice(0, 20).map((r) => (
                <TR key={r.id}>
                  <TD>#{r.id}</TD><TD>{r.run_date}</TD>
                  <TD><Badge>{r.status}</Badge>{r.status_reason ? <span className="ml-2 text-[12px] text-ink-faint">{r.status_reason}</span> : null}</TD>
                  <TD>
                    <div className="flex justify-end gap-2">
                      {["READY", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED"].includes(r.status) && (
                        <Button size="sm" variant="outline" icon={<Users />}
                          onClick={() => setMembersRunId(membersRunId === r.id ? null : r.id)}>
                          {membersRunId === r.id ? "Hide audience" : "Preview audience"}
                        </Button>
                      )}
                      {r.status === "FAILED" && can("campaign:configure") && (
                        <Button size="sm" variant="outline" onClick={() => act("regenerate", () => api.regenerateAudience(r.id), "Regeneration requested.")}>Regenerate</Button>
                      )}
                      {ACTIVE_RUN.includes(r.status) && <a className="text-[12.5px] text-brand-700 underline" href={`/runs?run=${r.id}`}>Monitor</a>}
                    </div>
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
        {members && (
          <div className="mt-4 rounded-lg border border-line p-3">
            <p className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-ink-faint">
              Audience preview — {members.total.toLocaleString()} members (first 50; MSISDNs masked without PII permission)
            </p>
            <div className="grid grid-cols-2 gap-1 font-mono text-[12px] sm:grid-cols-4">
              {members.items.map((m, i) => <span key={i}>{m.customer_msisdn} <span className="text-ink-faint">{m.zone}</span></span>)}
            </div>
          </div>
        )}
      </section>
    </Card>
  );
}
