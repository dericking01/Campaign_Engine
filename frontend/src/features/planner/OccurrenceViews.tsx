"use client";

import Link from "next/link";
import { AlertTriangle, Clock, Radar } from "lucide-react";
import type { Occurrence, PlannerCalendar } from "@/types";
import { cn } from "@/lib/cn";
import { fmtDate, fmtNumber, humanize, todayEAT } from "@/lib/format";
import { Alert, Badge, DescriptionList, Drawer, EmptyState, Progress } from "@/components/ui";
import { STATUS_DOT, groupByDate, hhmm, shortDay } from "./utils";

export type CapacityDay = PlannerCalendar["capacity"][number];

export function capacityMap(cal: PlannerCalendar | null): Record<string, CapacityDay> {
  const m: Record<string, CapacityDay> = {};
  for (const c of cal?.capacity ?? []) m[c.date] = c;
  return m;
}

export const isOver = (c?: CapacityDay) => !!c && c.daily_capacity > 0 && c.planned_messages > c.daily_capacity;

/** Compact, clickable occurrence. Identity is carried by text; the dot only reinforces status. */
export function OccurrenceChip({
  o,
  onOpen,
  compact,
}: {
  o: Occurrence;
  onOpen: (o: Occurrence) => void;
  compact?: boolean;
}) {
  const warn = o.warnings.length > 0 || o.status === "BLOCKED";
  return (
    <button
      type="button"
      onClick={() => onOpen(o)}
      aria-label={`${o.campaign_name}, ${hhmm(o.window_start)} to ${hhmm(o.window_end)}, ${humanize(o.status)}${warn ? ", has warnings" : ""}`}
      className={cn(
        "focus-ring group w-full rounded-lg border bg-surface text-left transition-[border-color,box-shadow] hover:border-line-strong hover:shadow-soft",
        warn ? "border-warning/40" : "border-line",
        compact ? "px-1.5 py-1" : "px-2.5 py-2"
      )}
    >
      <span className="flex items-center gap-1.5">
        <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", STATUS_DOT[o.status])} aria-hidden="true" />
        <span className={cn("min-w-0 flex-1 truncate font-medium text-ink", compact ? "text-[11.5px]" : "text-[12.5px]")}>
          {o.campaign_name}
        </span>
        {warn && <AlertTriangle className="h-3 w-3 shrink-0 text-warning" aria-hidden="true" />}
      </span>
      <span className={cn("mt-0.5 flex items-center gap-1.5 text-ink-faint", compact ? "text-[10.5px]" : "text-[11.5px]")} data-tabular>
        {hhmm(o.window_start)}–{hhmm(o.window_end)}
        {!compact && o.channels.length > 0 && <span className="truncate">· {o.channels.join(", ")}</span>}
      </span>
      {!compact && (
        <span className="mt-1.5 flex flex-wrap items-center gap-1">
          <Badge>{o.status}</Badge>
          {o.plan_name && <span className="truncate text-[11px] text-ink-faint">{o.plan_name}</span>}
        </span>
      )}
    </button>
  );
}

export function CapacityMeter({ c }: { c?: CapacityDay }) {
  if (!c) return null;
  const over = isOver(c);
  return (
    <div className="mt-1.5" title={`${fmtNumber(c.planned_messages)} planned of ${fmtNumber(c.daily_capacity)} daily capacity`}>
      <Progress
        value={c.planned_messages}
        max={Math.max(c.daily_capacity, 1)}
        tone={over ? "danger" : c.planned_messages > c.daily_capacity * 0.85 ? "warning" : "accent"}
        className="h-1"
        label={`Capacity ${fmtNumber(c.planned_messages)} of ${fmtNumber(c.daily_capacity)}`}
      />
      <p className={cn("mt-1 text-[10.5px]", over ? "font-semibold text-danger-ink" : "text-ink-faint")} data-tabular>
        {over ? "Over capacity · " : ""}
        {fmtNumber(c.planned_messages)} / {fmtNumber(c.daily_capacity)}
      </p>
    </div>
  );
}

/** Day-grouped list (day view, and week/month on small screens). */
export function AgendaList({
  dates,
  occurrences,
  capacity,
  onOpen,
  emptyLabel = "Nothing planned in this period.",
}: {
  dates: string[];
  occurrences: Occurrence[];
  capacity: Record<string, CapacityDay>;
  onOpen: (o: Occurrence) => void;
  emptyLabel?: string;
}) {
  const grouped = groupByDate(occurrences);
  const shown = dates.filter((d) => grouped[d]?.length || isOver(capacity[d]));
  if (shown.length === 0) return <EmptyState compact icon={<Clock />} title={emptyLabel} />;
  const today = todayEAT();
  return (
    <ol className="space-y-4">
      {shown.map((d) => (
        <li key={d}>
          <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-[13px] font-semibold text-ink">
              {fmtDate(d, { weekday: true })}
              {d === today && <span className="ml-2 rounded-full bg-accent-soft px-2 py-0.5 text-[11px] font-medium text-accent-ink">Today</span>}
            </h3>
            {capacity[d] && (
              <span className={cn("text-[11.5px]", isOver(capacity[d]) ? "font-semibold text-danger-ink" : "text-ink-faint")} data-tabular>
                {isOver(capacity[d]) && "Over capacity · "}
                {fmtNumber(capacity[d].planned_messages)} / {fmtNumber(capacity[d].daily_capacity)} messages
              </span>
            )}
          </div>
          <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {(grouped[d] ?? []).map((o, i) => (
              <li key={i}>
                <OccurrenceChip o={o} onOpen={onOpen} />
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  );
}

export function WeekGrid({
  dates,
  occurrences,
  capacity,
  onOpen,
}: {
  dates: string[];
  occurrences: Occurrence[];
  capacity: Record<string, CapacityDay>;
  onOpen: (o: Occurrence) => void;
}) {
  const grouped = groupByDate(occurrences);
  const today = todayEAT();
  return (
    <div className="grid grid-cols-7 gap-2" role="list" aria-label="Week">
      {dates.map((d) => {
        const items = grouped[d] ?? [];
        return (
          <div
            key={d}
            role="listitem"
            aria-label={`${fmtDate(d, { weekday: true })}: ${items.length} occurrence${items.length === 1 ? "" : "s"}`}
            className={cn(
              "flex min-h-[220px] min-w-0 flex-col rounded-xl border p-2",
              d === today ? "border-accent/40 bg-accent-soft/40" : "border-line bg-surface-subtle/60",
              isOver(capacity[d]) && "border-danger/40"
            )}
          >
            <div className="mb-2 px-0.5">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-faint">
                {new Date(`${d}T12:00:00Z`).toLocaleDateString("en-GB", { timeZone: "UTC", weekday: "short" })}
              </p>
              <p className={cn("text-[15px] font-semibold", d === today ? "text-accent-ink" : "text-ink")}>{shortDay(d)}</p>
              <CapacityMeter c={capacity[d]} />
            </div>
            <div className="space-y-1.5">
              {items.map((o, i) => (
                <OccurrenceChip key={i} o={o} onOpen={onOpen} compact />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function MonthGrid({
  dates,
  month,
  occurrences,
  capacity,
  onOpen,
  onPickDay,
}: {
  dates: string[];
  month: string;
  occurrences: Occurrence[];
  capacity: Record<string, CapacityDay>;
  onOpen: (o: Occurrence) => void;
  onPickDay: (d: string) => void;
}) {
  const grouped = groupByDate(occurrences);
  const today = todayEAT();
  return (
    <div>
      <div className="mb-1 grid grid-cols-7 gap-1.5" aria-hidden="true">
        {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((w) => (
          <p key={w} className="px-1 text-[11px] font-semibold uppercase tracking-wider text-ink-faint">
            {w}
          </p>
        ))}
      </div>
      <div className="grid grid-cols-7 gap-1.5" role="list" aria-label="Month">
        {dates.map((d) => {
          const items = grouped[d] ?? [];
          const inMonth = d.slice(0, 7) === month.slice(0, 7);
          const over = isOver(capacity[d]);
          const warn = items.some((o) => o.warnings.length || o.status === "BLOCKED");
          return (
            <div
              key={d}
              role="listitem"
              className={cn(
                "flex min-h-[112px] min-w-0 flex-col rounded-xl border p-1.5",
                inMonth ? "bg-surface" : "bg-surface-subtle/50 opacity-70",
                d === today ? "border-accent/50" : over ? "border-danger/40" : "border-line"
              )}
            >
              <button
                type="button"
                onClick={() => onPickDay(d)}
                aria-label={`Open ${fmtDate(d, { weekday: true })}: ${items.length} occurrence${items.length === 1 ? "" : "s"}${over ? ", over capacity" : ""}`}
                className="focus-ring mb-1 flex items-center justify-between rounded-md px-1 text-left"
              >
                <span
                  className={cn(
                    "flex h-6 min-w-[24px] items-center justify-center rounded-full text-[12px] font-semibold",
                    d === today ? "bg-accent text-accent-fg" : inMonth ? "text-ink" : "text-ink-faint"
                  )}
                >
                  {Number(d.slice(8, 10))}
                </span>
                <span className="flex items-center gap-1">
                  {warn && <AlertTriangle className="h-3 w-3 text-warning" aria-hidden="true" />}
                  {over && <span className="rounded bg-danger-soft px-1 text-[10px] font-semibold text-danger-ink">Over</span>}
                </span>
              </button>
              <div className="space-y-1">
                {items.slice(0, 3).map((o, i) => (
                  <OccurrenceChip key={i} o={o} onOpen={onOpen} compact />
                ))}
                {items.length > 3 && (
                  <button
                    type="button"
                    onClick={() => onPickDay(d)}
                    className="focus-ring w-full rounded px-1 text-left text-[11px] font-medium text-accent-ink hover:underline"
                  >
                    +{items.length - 3} more
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function OccurrenceDrawer({ o, onClose }: { o: Occurrence | null; onClose: () => void }) {
  return (
    <Drawer
      open={!!o}
      onClose={onClose}
      title={o?.campaign_name ?? ""}
      description={o ? `${fmtDate(o.date, { weekday: true })} · ${hhmm(o.window_start)}–${hhmm(o.window_end)} EAT` : undefined}
      footer={
        o?.run_id ? (
          <Link
            href={`/runs?run=${o.run_id}`}
            className="focus-ring inline-flex h-10 items-center gap-2 rounded-lg bg-accent px-4 text-[14px] font-medium text-accent-fg shadow-soft hover:bg-accent-hover"
          >
            <Radar className="h-4 w-4" aria-hidden="true" />
            Open run #{o.run_id} in monitor
          </Link>
        ) : undefined
      }
    >
      {o && (
        <div className="space-y-5">
          <div className="flex flex-wrap gap-2">
            <Badge dot>{o.status}</Badge>
            <Badge tone="neutral">{humanize(o.campaign_type)}</Badge>
            <Badge tone="neutral">{humanize(o.intent)}</Badge>
          </div>
          {o.status === "BLOCKED" && (
            <Alert tone="error" title="Blocked">
              This occurrence cannot execute as planned. See the warnings below.
            </Alert>
          )}
          {o.warnings.length > 0 && (
            <Alert tone="warning" title={`${o.warnings.length} warning${o.warnings.length === 1 ? "" : "s"}`}>
              <ul className="ml-4 list-disc space-y-0.5">
                {o.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </Alert>
          )}
          <DescriptionList
            items={[
              ["Campaign", <Link key="c" href="/campaigns" className="text-accent-ink underline-offset-2 hover:underline">{o.campaign_name} (#{o.campaign_id})</Link>],
              ["Plan", o.plan_name ?? (o.schedule_id ? `Campaign schedule #${o.schedule_id}` : "—")],
              ["Window", `${hhmm(o.window_start)}–${hhmm(o.window_end)} EAT`],
              ["Channels", o.channels.join(", ") || "—"],
              ["Priority", String(o.priority)],
              ["Estimated audience", o.estimated_audience == null ? "Not estimated" : fmtNumber(o.estimated_audience)],
              ["Estimated duration", o.estimated_minutes == null ? "Not estimated" : `${fmtNumber(o.estimated_minutes, 1)} min`],
              ["Run", o.run_id ? `#${o.run_id}` : "Not started"],
            ]}
          />
        </div>
      )}
    </Drawer>
  );
}
