"use client";

import { useEffect, useState } from "react";
import { CalendarClock, Clock } from "lucide-react";
import { api } from "@/services/api";
import { errorMessage } from "@/lib/hooks";
import { fmtDate, fmtDateTime, todayEAT } from "@/lib/format";
import type { CampaignDetail, ScheduleConfig } from "@/types";
import { Alert, Badge, Button, Checkbox, DataTable, Input, Section, Segmented, useConfirm, useToast } from "@/components/ui";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export const HOURS_OPEN = "08:00";
export const HOURS_CLOSE = "18:30";
export const PREPARE_MIN = 0;
export const PREPARE_MAX = 720;

/** Why a "Prepare (min before)" entry cannot be saved, or null. */
export function prepareError(raw: string): string | null {
  if (raw.trim() === "") return "Enter the minutes before the window to prepare (0 to 720).";
  const n = Number(raw);
  if (!Number.isInteger(n)) return "Use whole minutes.";
  if (n < PREPARE_MIN || n > PREPARE_MAX) return `Must be between ${PREPARE_MIN} and ${PREPARE_MAX} minutes (12 hours).`;
  return null;
}

function fromDetail(c: CampaignDetail): ScheduleConfig {
  if (c.schedule) {
    return { ...c.schedule, window_start: c.schedule.window_start.slice(0, 5), window_end: c.schedule.window_end.slice(0, 5) };
  }
  return {
    schedule_type: "RECURRING",
    weekdays: [1, 2, 3, 4, 5],
    window_start: HOURS_OPEN,
    window_end: HOURS_CLOSE,
    prepare_minutes_before: 30,
    continue_next_window: false,
    catch_up_missed: false,
    start_date: todayEAT(),
  };
}

/** Campaign schedule: one-time or recurring, inside the mandatory
 * 08:00–18:30 EAT campaign hours. Saving a changed schedule voids approval. */
export function ScheduleEditor({ c, canConfigure, onChanged }: { c: CampaignDetail; canConfigure: boolean; onChanged: () => void }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [sched, setSched] = useState<ScheduleConfig>(() => fromDetail(c));
  const [busy, setBusy] = useState<string | null>(null);
  // Raw text of the prepare field, so an out-of-range entry stays visible
  // and blocks saving instead of being silently coerced.
  const [prepareRaw, setPrepareRaw] = useState(() => String(fromDetail(c).prepare_minutes_before));
  const archived = !!c.archived_at;
  const editable = canConfigure && !archived;

  // Reset only when the saved schedule itself changes (the detail re-polls).
  const savedKey = JSON.stringify(c.schedule);
  useEffect(() => {
    setSched(fromDetail(c));
    setPrepareRaw(String(fromDetail(c).prepare_minutes_before));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedKey, c.id]);

  const prepareInvalid = prepareError(prepareRaw);
  const outside = sched.window_start < HOURS_OPEN || sched.window_end > HOURS_CLOSE || sched.window_end <= sched.window_start;

  async function run(name: string, fn: () => Promise<unknown>, ok: string, after?: (r: unknown) => void) {
    setBusy(name);
    try {
      const r = await fn();
      toast.success(ok);
      after?.(r);
      onChanged();
    } catch (err) {
      toast.error(`Could not ${name} schedule`, errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function cancelSchedule() {
    const ok = await confirm({
      title: "Cancel this schedule?",
      description: "No further runs will be prepared automatically. Runs already started are not affected.",
      confirmLabel: "Cancel schedule",
      tone: "danger",
    });
    if (ok === null) return;
    run("cancel", () => api.scheduleAction(c.id, "cancel"), "Schedule cancelled.");
  }

  return (
    <Section
      data-testid="schedule-editor"
      title={
        <span className="flex items-center gap-2">
          <CalendarClock className="h-4 w-4 text-ink-faint" aria-hidden="true" /> Schedule (Africa/Dar_es_Salaam)
        </span>
      }
      description={
        <span className="flex flex-wrap items-center gap-2">
          Status <Badge>{c.schedule?.status ?? "NONE"}</Badge>
          {c.next_planned_dates.length > 0 && <span>Next: {c.next_planned_dates.map((d) => fmtDate(d)).join(", ")}</span>}
        </span>
      }
    >
      <p className="mb-4 flex items-center gap-2 text-[12.5px] text-ink-muted">
        <Clock className="h-3.5 w-3.5 text-ink-faint" aria-hidden="true" />
        Mandatory campaign hours are {HOURS_OPEN}–{HOURS_CLOSE} EAT every day. Windows must lie inside them.
      </p>
      <div className="mb-4">
        <Segmented
          aria-label="Schedule type"
          size="sm"
          value={sched.schedule_type}
          onChange={(t) => setSched({ ...sched, schedule_type: t })}
          options={[
            { value: "RECURRING", label: "Recurring" },
            { value: "ONE_TIME", label: "One time" },
          ]}
        />
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {sched.schedule_type === "ONE_TIME" ? (
          <Input size="sm" label="Date" type="date" disabled={!editable} value={sched.run_date ?? ""} onChange={(e) => setSched({ ...sched, run_date: e.target.value })} />
        ) : (
          <>
            <Input size="sm" label="From" type="date" disabled={!editable} value={sched.start_date ?? ""} onChange={(e) => setSched({ ...sched, start_date: e.target.value || null })} />
            <Input
              size="sm"
              label="Until (optional)"
              type="date"
              disabled={!editable}
              value={sched.end_date ?? ""}
              onChange={(e) => setSched({ ...sched, end_date: e.target.value || null })}
            />
          </>
        )}
        <Input
          size="sm"
          label="Window start"
          type="time"
          min={HOURS_OPEN}
          max={HOURS_CLOSE}
          disabled={!editable}
          value={sched.window_start}
          onChange={(e) => setSched({ ...sched, window_start: e.target.value })}
        />
        <Input
          size="sm"
          label="Window end"
          type="time"
          min={HOURS_OPEN}
          max={HOURS_CLOSE}
          disabled={!editable}
          value={sched.window_end}
          onChange={(e) => setSched({ ...sched, window_end: e.target.value })}
        />
        <Input
          size="sm"
          label="Prepare (min before)"
          type="number"
          min={PREPARE_MIN}
          max={PREPARE_MAX}
          step={1}
          inputMode="numeric"
          disabled={!editable}
          value={prepareRaw}
          error={prepareInvalid ?? undefined}
          hint={prepareInvalid ? undefined : "0 to 720 minutes. Default 30; 15 to 30 suits large bases."}
          data-testid="prepare-minutes"
          onChange={(e) => {
            setPrepareRaw(e.target.value);
            if (!prepareError(e.target.value)) setSched({ ...sched, prepare_minutes_before: Number(e.target.value) });
          }}
        />
      </div>
      {outside && (
        <Alert tone="warning" className="mt-3">
          The window must start at or after {HOURS_OPEN}, end by {HOURS_CLOSE} and end after it starts.
        </Alert>
      )}
      {sched.schedule_type === "RECURRING" && (
        <fieldset className="mt-4">
          <legend className="mb-2 text-[13px] font-medium text-ink-muted">Weekdays</legend>
          <div className="flex flex-wrap gap-4">
            {WEEKDAYS.map((d, i) => (
              <Checkbox
                key={d}
                label={d}
                disabled={!editable}
                checked={(sched.weekdays ?? []).includes(i + 1)}
                onChange={() => {
                  const w = new Set(sched.weekdays ?? []);
                  if (w.has(i + 1)) w.delete(i + 1);
                  else w.add(i + 1);
                  setSched({ ...sched, weekdays: Array.from(w).sort() });
                }}
              />
            ))}
          </div>
        </fieldset>
      )}
      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        <Checkbox
          label="Continue an unfinished run in the next window"
          description="Otherwise it is stopped at the window end."
          disabled={!editable}
          checked={sched.continue_next_window}
          onChange={(e) => setSched({ ...sched, continue_next_window: e.target.checked })}
        />
        <Checkbox
          label="Catch up a missed start later in the window"
          description="Default: a missed start is skipped."
          disabled={!editable}
          checked={sched.catch_up_missed}
          onChange={(e) => setSched({ ...sched, catch_up_missed: e.target.checked })}
        />
      </div>
      {editable && (
        <div className="mt-5 flex flex-wrap gap-2">
          <Button
            size="sm"
            loading={busy === "save"}
            disabled={outside || !!prepareInvalid}
            title={prepareInvalid ? `Fix "Prepare (min before)": ${prepareInvalid}` : undefined}
            data-testid="save-schedule"
            onClick={() =>
              run("save", () => api.setSchedule(c.id, sched), "Schedule saved.", (r) => {
                if ((r as { approval_reset: boolean }).approval_reset) toast.warning("Approval voided", "The schedule change voided the approval; re-approve to run.");
              })
            }
          >
            Save schedule
          </Button>
          {c.schedule?.status === "ACTIVE" && (
            <Button size="sm" variant="outline" loading={busy === "disable"} onClick={() => run("disable", () => api.scheduleAction(c.id, "disable"), "Schedule disabled.")}>
              Disable
            </Button>
          )}
          {c.schedule?.status === "DISABLED" && (
            <Button size="sm" variant="outline" loading={busy === "enable"} onClick={() => run("enable", () => api.scheduleAction(c.id, "enable"), "Schedule enabled.")}>
              Enable
            </Button>
          )}
          {c.schedule && (
            <Button size="sm" variant="danger" loading={busy === "cancel"} onClick={cancelSchedule}>
              Cancel schedule
            </Button>
          )}
        </div>
      )}
      {c.schedule_executions.length > 0 && (
        <div className="mt-5 overflow-hidden rounded-xl border border-line bg-surface">
          <p className="eyebrow px-4 pt-3">Automation decisions</p>
          <DataTable
            id="campaign-schedule-executions"
            data={c.schedule_executions}
            rowKey={(e) => `${e.planned_date}-${e.action}-${e.created_at}`}
            searchable={false}
            dense
            pageSize={10}
            initialSort={{ id: "date", desc: true }}
            columns={[
              { id: "date", header: "Date", accessor: (e) => e.planned_date, cell: (e) => fmtDate(e.planned_date) },
              { id: "action", header: "Decision", accessor: (e) => e.action, cell: (e) => <Badge>{e.action}</Badge> },
              { id: "run", header: "Run", accessor: (e) => e.campaign_run_id, cell: (e) => (e.campaign_run_id ? `#${e.campaign_run_id}` : "—") },
              { id: "at", header: "Recorded", accessor: (e) => e.created_at, cell: (e) => <span className="text-ink-muted">{fmtDateTime(e.created_at)}</span> },
              { id: "detail", header: "Detail", accessor: (e) => e.detail, cell: (e) => <span className="text-[12px] text-ink-muted">{e.detail ?? ""}</span> },
            ]}
          />
        </div>
      )}
    </Section>
  );
}
