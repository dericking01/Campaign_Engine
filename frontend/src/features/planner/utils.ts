import type { Occurrence, OccurrenceStatus, PlanRecurrence } from "@/types";
import { addDays } from "@/lib/format";

/** Mandatory campaign hours (EAT). Plan windows must lie inside them. */
export const HOURS_OPEN = "08:00";
export const HOURS_CLOSE = "18:30";

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export const WEEKDAYS_LONG = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export type CalendarView = "day" | "week" | "month";

/** Mon=0 .. Sun=6 for a YYYY-MM-DD date. */
export function weekdayIndex(ymd: string): number {
  return (new Date(`${ymd}T12:00:00Z`).getUTCDay() + 6) % 7;
}

export function startOfWeek(ymd: string): string {
  return addDays(ymd, -weekdayIndex(ymd));
}

export function startOfMonth(ymd: string): string {
  return `${ymd.slice(0, 7)}-01`;
}

export function endOfMonth(ymd: string): string {
  const d = new Date(`${startOfMonth(ymd)}T12:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() + 1);
  d.setUTCDate(0);
  return d.toISOString().slice(0, 10);
}

export function shiftMonth(ymd: string, months: number): string {
  const d = new Date(`${startOfMonth(ymd)}T12:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() + months);
  return d.toISOString().slice(0, 10);
}

/** Inclusive date range the view displays (month = full Mon-Sun grid). */
export function rangeFor(view: CalendarView, anchor: string): { from: string; to: string } {
  if (view === "day") return { from: anchor, to: anchor };
  if (view === "week") {
    const from = startOfWeek(anchor);
    return { from, to: addDays(from, 6) };
  }
  const from = startOfWeek(startOfMonth(anchor));
  const last = endOfMonth(anchor);
  return { from, to: addDays(startOfWeek(last), 6) };
}

export function shiftAnchor(view: CalendarView, anchor: string, dir: 1 | -1): string {
  if (view === "day") return addDays(anchor, dir);
  if (view === "week") return addDays(anchor, 7 * dir);
  return shiftMonth(anchor, dir);
}

export function datesBetween(from: string, to: string): string[] {
  const out: string[] = [];
  for (let d = from; d <= to && out.length < 62; d = addDays(d, 1)) out.push(d);
  return out;
}

export function monthLabel(ymd: string): string {
  return new Date(`${ymd}T12:00:00Z`).toLocaleDateString("en-GB", { timeZone: "UTC", month: "long", year: "numeric" });
}

export function shortDay(ymd: string): string {
  return new Date(`${ymd}T12:00:00Z`).toLocaleDateString("en-GB", { timeZone: "UTC", day: "numeric", month: "short" });
}

export const hhmm = (t: string) => t.slice(0, 5);

/** Client-side check of a plan window against the mandatory hours. */
export function windowError(start: string, end: string): string | null {
  if (!start || !end) return "Set both a start and an end time.";
  const s = hhmm(start);
  const e = hhmm(end);
  if (s < HOURS_OPEN || e > HOURS_CLOSE)
    return `Windows must lie within the mandatory campaign hours ${HOURS_OPEN}–${HOURS_CLOSE} EAT.`;
  if (s >= e) return "The window must end after it starts.";
  return null;
}

export function sortOccurrences(list: Occurrence[]): Occurrence[] {
  return [...list].sort(
    (a, b) =>
      a.date.localeCompare(b.date) ||
      a.window_start.localeCompare(b.window_start) ||
      a.priority - b.priority ||
      a.campaign_name.localeCompare(b.campaign_name)
  );
}

export function groupByDate(list: Occurrence[]): Record<string, Occurrence[]> {
  const out: Record<string, Occurrence[]> = {};
  for (const o of sortOccurrences(list)) (out[o.date] ??= []).push(o);
  return out;
}

export const STATUS_DOT: Record<OccurrenceStatus, string> = {
  PLANNED: "bg-info",
  RUNNING: "bg-accent",
  PAUSED: "bg-warning",
  BLOCKED: "bg-danger",
  FAILED: "bg-danger",
  COMPLETED: "bg-success",
  SKIPPED: "bg-ink-faint",
  CANCELLED: "bg-ink-faint",
};

export const UPCOMING_STATUSES: OccurrenceStatus[] = ["PLANNED", "BLOCKED", "RUNNING", "PAUSED"];

export const RECURRENCE_LABEL: Record<PlanRecurrence, string> = {
  NONE: "One-off dates",
  WEEKLY: "Weekly",
  MONTHLY: "Monthly",
};

export function occurrenceKey(o: Occurrence): string {
  return `${o.date}|${o.plan_id ?? "s"}|${o.entry_id ?? o.schedule_id ?? "x"}|${o.campaign_id}|${o.window_start}`;
}
