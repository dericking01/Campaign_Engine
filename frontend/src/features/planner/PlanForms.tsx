"use client";

import { useEffect, useState } from "react";
import { Clock } from "lucide-react";
import { api } from "@/services/api";
import type { CampaignPlan, CampaignSummary, PlanEntry, PlanEntryPayload, PlanPayload, PlanRecurrence } from "@/types";
import { errorMessage } from "@/lib/hooks";
import { todayEAT } from "@/lib/format";
import { Alert, Button, Dialog, Input, Select, Segmented, Textarea, useToast } from "@/components/ui";
import { HOURS_CLOSE, HOURS_OPEN, RECURRENCE_LABEL, WEEKDAYS_LONG, windowError } from "./utils";

/** Toast for a failed mutation; 409 conflicts get their own heading. */
export function useMutationError() {
  const toast = useToast();
  return (err: unknown, fallback: string) => {
    const status = (err as { status?: number })?.status;
    toast.error(status === 409 ? "Conflict" : fallback, errorMessage(err, fallback));
  };
}

/** Warns when a mutation on an approved plan invalidated its approval. */
export function useApprovalNotice() {
  const toast = useToast();
  return (before: CampaignPlan | null | undefined, after: CampaignPlan | null | undefined) => {
    if (before?.approval.status === "APPROVED" && after?.approval.status === "INVALIDATED")
      toast.warning(
        "Plan approval invalidated",
        after.approval.invalidated_reason ?? "The change altered what was approved. Re-approve the plan before it can execute."
      );
  };
}

export function PlanFormDialog({
  open,
  plan,
  onClose,
  onSaved,
}: {
  open: boolean;
  /** Present when editing. */
  plan?: CampaignPlan | null;
  onClose: () => void;
  onSaved: (p: CampaignPlan) => void;
}) {
  const toast = useToast();
  const fail = useMutationError();
  const notice = useApprovalNotice();
  const [form, setForm] = useState<PlanPayload>({ name: "", description: "", start_date: todayEAT(), end_date: null, recurrence: "WEEKLY" });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setForm(
      plan
        ? {
            name: plan.name,
            description: plan.description ?? "",
            start_date: plan.start_date,
            end_date: plan.end_date,
            recurrence: plan.recurrence,
          }
        : { name: "", description: "", start_date: todayEAT(), end_date: null, recurrence: "WEEKLY" }
    );
  }, [open, plan]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.name.trim()) return setError("Give the plan a name.");
    if (!form.start_date) return setError("Choose a start date.");
    if (form.end_date && form.end_date < form.start_date) return setError("The end date must be on or after the start date.");
    setSaving(true);
    setError(null);
    const body: PlanPayload = {
      ...form,
      name: form.name.trim(),
      description: form.description?.trim() || null,
      end_date: form.end_date || null,
    };
    try {
      const saved = plan ? await api.updatePlan(plan.id, body) : await api.createPlan(body);
      toast.success(plan ? "Plan updated" : "Plan created", plan ? undefined : "Add entries, then submit it for approval.");
      notice(plan, saved);
      onSaved(saved);
    } catch (err) {
      fail(err, plan ? "Could not update plan" : "Could not create plan");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="md"
      title={plan ? "Edit plan" : "New campaign plan"}
      description={
        plan?.approval.status === "APPROVED"
          ? "This plan is approved. Saving a change invalidates the approval until it is approved again."
          : "A plan groups recurring campaign executions. Entries define which campaign runs on which day and window."
      }
      footer={<>
      <Button variant="outline" onClick={onClose}>
        Close
      </Button>
      <Button type="submit" form="plan-form" loading={saving}>
        {plan ? "Save plan" : "Create plan"}
      </Button>
      </>}
    >
      <form id="plan-form" onSubmit={submit} className="space-y-4 pb-2">
        {error && <Alert tone="error">{error}</Alert>}
        <Input label="Name" required data-autofocus value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. Q1 weekday engagement" />
        <Textarea label="Description" rows={2} value={form.description ?? ""} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <div>
          <p className="mb-1.5 text-[13px] font-medium text-ink-muted">Recurrence</p>
          <Segmented<PlanRecurrence>
            aria-label="Recurrence"
            value={form.recurrence}
            onChange={(r) => setForm({ ...form, recurrence: r })}
            options={(["NONE", "WEEKLY", "MONTHLY"] as PlanRecurrence[]).map((r) => ({ value: r, label: RECURRENCE_LABEL[r] }))}
          />
          {plan && plan.recurrence !== form.recurrence && plan.entry_count > 0 && (
            <p className="mt-1.5 text-[12.5px] text-warning-ink">Existing entries were written for {RECURRENCE_LABEL[plan.recurrence].toLowerCase()} recurrence; review them after saving.</p>
          )}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <Input label="Start date" type="date" required value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} />
          <Input
            label="End date"
            type="date"
            hint="Optional; open-ended when blank."
            min={form.start_date}
            value={form.end_date ?? ""}
            onChange={(e) => setForm({ ...form, end_date: e.target.value || null })}
          />
        </div>
      </form>
    </Dialog>
  );
}

export function DuplicatePlanDialog({
  plan,
  onClose,
  onDone,
}: {
  plan: CampaignPlan | null;
  onClose: () => void;
  onDone: (p: CampaignPlan) => void;
}) {
  const toast = useToast();
  const fail = useMutationError();
  const [name, setName] = useState("");
  const [start, setStart] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (plan) {
      setName(`${plan.name} (copy)`);
      setStart("");
    }
  }, [plan]);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!plan || !name.trim()) return;
    setBusy(true);
    try {
      const p = await api.duplicatePlan(plan.id, { name: name.trim(), start_date: start || undefined });
      toast.success("Plan duplicated", "The copy is a draft with all entries; it needs its own approval.");
      onDone(p);
    } catch (err) {
      fail(err, "Could not duplicate plan");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={!!plan} onClose={onClose} size="sm" title="Duplicate plan" description="Entries are copied into a new draft plan." footer={<>
      <Button variant="outline" onClick={onClose}>
        Close
      </Button>
      <Button type="submit" form="dup-plan-form" loading={busy} disabled={!name.trim()}>
        Duplicate
      </Button>
      </>}>
      <form id="dup-plan-form" onSubmit={submit} className="space-y-4 pb-2">
        <Input label="New plan name" required data-autofocus value={name} onChange={(e) => setName(e.target.value)} />
        <Input label="Start date" type="date" hint="Optional; keeps the original start date when blank." value={start} onChange={(e) => setStart(e.target.value)} />
      </form>
    </Dialog>
  );
}

const blankEntry = (plan: CampaignPlan): PlanEntryPayload => ({
  campaign_id: 0,
  day_of_week: plan.recurrence === "WEEKLY" ? 0 : null,
  day_of_month: plan.recurrence === "MONTHLY" ? 1 : null,
  date: plan.recurrence === "NONE" ? plan.start_date : null,
  window_start: HOURS_OPEN,
  window_end: HOURS_CLOSE,
  priority: 100,
  daily_target: null,
  carry_over: "NONE",
});

export function EntryFormDialog({
  open,
  plan,
  entry,
  onClose,
  onSaved,
}: {
  open: boolean;
  plan: CampaignPlan;
  entry: PlanEntry | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const toast = useToast();
  const fail = useMutationError();
  const [campaigns, setCampaigns] = useState<CampaignSummary[] | null>(null);
  const [form, setForm] = useState<PlanEntryPayload>(blankEntry(plan));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setForm(
      entry
        ? {
            campaign_id: entry.campaign_id,
            day_of_week: entry.day_of_week,
            day_of_month: entry.day_of_month,
            date: entry.date,
            window_start: entry.window_start.slice(0, 5),
            window_end: entry.window_end.slice(0, 5),
            priority: entry.priority,
            daily_target: entry.daily_target,
            carry_over: entry.carry_over,
          }
        : blankEntry(plan)
    );
    if (!campaigns) api.campaigns().then(setCampaigns).catch(() => setCampaigns([]));
  }, [open, entry, plan, campaigns]);

  const winErr = windowError(form.window_start, form.window_end);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.campaign_id) return setError("Choose a campaign.");
    if (winErr) return setError(winErr);
    if (plan.recurrence === "WEEKLY" && form.day_of_week == null) return setError("Choose a day of the week.");
    if (plan.recurrence === "MONTHLY" && (!form.day_of_month || form.day_of_month < 1 || form.day_of_month > 31))
      return setError("Day of month must be between 1 and 31.");
    if (plan.recurrence === "NONE" && !form.date) return setError("Choose a date.");
    if (form.daily_target != null && form.daily_target < 1) return setError("Daily target must be a positive number, or blank.");
    const body: PlanEntryPayload = {
      ...form,
      day_of_week: plan.recurrence === "WEEKLY" ? form.day_of_week : null,
      day_of_month: plan.recurrence === "MONTHLY" ? form.day_of_month : null,
      date: plan.recurrence === "NONE" ? form.date : null,
    };
    setSaving(true);
    setError(null);
    try {
      if (entry) await api.updatePlanEntry(plan.id, entry.id, body);
      else await api.addPlanEntry(plan.id, body);
      toast.success(entry ? "Entry updated" : "Entry added");
      onSaved();
    } catch (err) {
      fail(err, entry ? "Could not update entry" : "Could not add entry");
    } finally {
      setSaving(false);
    }
  }

  const active = (campaigns ?? []).filter((c) => !c.archived_at || c.id === form.campaign_id);

  return (
    <Dialog open={open} onClose={onClose} size="lg" title={entry ? "Edit entry" : "Add entry"} description={`${plan.name} · ${RECURRENCE_LABEL[plan.recurrence]}`} footer={<>
      <Button variant="outline" onClick={onClose}>
        Close
      </Button>
      <Button type="submit" form="entry-form" loading={saving} disabled={!!winErr}>
        {entry ? "Save entry" : "Add entry"}
      </Button>
      </>}>
      <form id="entry-form" onSubmit={submit} className="space-y-4 pb-2">
        {error && <Alert tone="error">{error}</Alert>}
        <Select
          label="Campaign"
          required
          data-autofocus
          value={form.campaign_id || ""}
          onChange={(e) => setForm({ ...form, campaign_id: Number(e.target.value) })}
          hint={campaigns == null ? "Loading campaigns…" : active.length === 0 ? "No campaigns available." : undefined}
        >
          <option value="">Select a campaign…</option>
          {active.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name} · {c.channels.join("/")}
              {c.approval_status && c.approval_status !== "APPROVED" ? ` (${c.approval_status.replace(/_/g, " ").toLowerCase()})` : ""}
            </option>
          ))}
        </Select>
        <div className="grid gap-4 sm:grid-cols-3">
          {plan.recurrence === "WEEKLY" && (
            <Select label="Day of week" value={form.day_of_week ?? 0} onChange={(e) => setForm({ ...form, day_of_week: Number(e.target.value) })}>
              {WEEKDAYS_LONG.map((d, i) => (
                <option key={d} value={i}>
                  {d}
                </option>
              ))}
            </Select>
          )}
          {plan.recurrence === "MONTHLY" && (
            <Input
              label="Day of month"
              type="number"
              min={1}
              max={31}
              hint="Months without this day skip it."
              value={form.day_of_month ?? ""}
              onChange={(e) => setForm({ ...form, day_of_month: e.target.value ? Number(e.target.value) : null })}
            />
          )}
          {plan.recurrence === "NONE" && (
            <Input
              label="Date"
              type="date"
              min={plan.start_date}
              max={plan.end_date ?? undefined}
              value={form.date ?? ""}
              onChange={(e) => setForm({ ...form, date: e.target.value || null })}
            />
          )}
          <Input
            label="Window start"
            type="time"
            min={HOURS_OPEN}
            max={HOURS_CLOSE}
            value={form.window_start}
            onChange={(e) => setForm({ ...form, window_start: e.target.value })}
          />
          <Input
            label="Window end"
            type="time"
            min={HOURS_OPEN}
            max={HOURS_CLOSE}
            value={form.window_end}
            onChange={(e) => setForm({ ...form, window_end: e.target.value })}
          />
        </div>
        <div className={`flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-[12.5px] ${winErr ? "border-danger/30 bg-danger-soft text-danger-ink" : "border-line bg-surface-subtle text-ink-muted"}`} role={winErr ? "alert" : undefined}>
          <Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>
            {winErr ?? `Windows are restricted to the mandatory campaign hours, ${HOURS_OPEN}–${HOURS_CLOSE} EAT (Africa/Dar_es_Salaam). Nothing is dispatched outside them.`}
          </span>
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          <Input
            label="Priority"
            type="number"
            hint="Lower runs first when windows overlap."
            value={form.priority}
            onChange={(e) => setForm({ ...form, priority: Number(e.target.value) })}
          />
          <Input
            label="Daily target"
            type="number"
            min={1}
            hint="Optional; blank uses the campaign's own target."
            value={form.daily_target ?? ""}
            onChange={(e) => setForm({ ...form, daily_target: e.target.value ? Number(e.target.value) : null })}
          />
          <Select
            label="Unfinished work"
            value={form.carry_over}
            onChange={(e) => setForm({ ...form, carry_over: e.target.value as PlanEntryPayload["carry_over"] })}
            hint="What happens if the window closes before the run finishes."
          >
            <option value="NONE">Stop at window end</option>
            <option value="NEXT_WINDOW">Carry over to the next window</option>
          </Select>
        </div>
        {plan.approval.status === "APPROVED" && (
          <Alert tone="warning">This plan is approved. Saving this entry invalidates the approval until it is approved again.</Alert>
        )}
      </form>
    </Dialog>
  );
}
