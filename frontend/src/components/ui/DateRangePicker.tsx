"use client";

import { useId } from "react";
import { CalendarRange } from "lucide-react";
import { addDays, todayEAT } from "@/lib/format";
import { cn } from "@/lib/cn";

export interface DateRange {
  from: string;
  to: string;
}

const PRESETS: { label: string; days: number }[] = [
  { label: "7d", days: 7 },
  { label: "30d", days: 30 },
  { label: "90d", days: 90 },
];

export function rangeForDays(days: number): DateRange {
  const to = todayEAT();
  return { from: addDays(to, -(days - 1)), to };
}

/** Simple from/to range with quick presets; native date inputs. */
export function DateRangePicker({
  value,
  onChange,
  className,
  label = "Date range",
}: {
  value: DateRange;
  onChange: (r: DateRange) => void;
  className?: string;
  label?: string;
}) {
  const id = useId();
  const activePreset = PRESETS.find((p) => {
    const r = rangeForDays(p.days);
    return r.from === value.from && r.to === value.to;
  });
  const input =
    "h-9 rounded-lg border border-line-strong bg-surface px-2.5 text-[13px] text-ink focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20";
  return (
    <fieldset className={cn("flex flex-wrap items-center gap-2", className)}>
      <legend className="sr-only">{label}</legend>
      <div className="inline-flex rounded-lg border border-line bg-surface-sunken p-0.5" role="group" aria-label="Quick ranges">
        {PRESETS.map((p) => (
          <button
            key={p.label}
            type="button"
            aria-pressed={activePreset === p}
            onClick={() => onChange(rangeForDays(p.days))}
            className={cn(
              "focus-ring rounded-md px-2.5 py-1 text-[12.5px] font-medium transition-colors",
              activePreset === p ? "bg-surface text-ink shadow-soft" : "text-ink-muted hover:text-ink"
            )}
          >
            {p.label}
          </button>
        ))}
      </div>
      <div className="flex items-center gap-1.5">
        <CalendarRange className="h-4 w-4 text-ink-faint" aria-hidden="true" />
        <label htmlFor={`${id}-from`} className="sr-only">
          From
        </label>
        <input
          id={`${id}-from`}
          type="date"
          className={input}
          value={value.from}
          max={value.to}
          onChange={(e) => e.target.value && onChange({ ...value, from: e.target.value })}
        />
        <span className="text-ink-faint" aria-hidden="true">
          –
        </span>
        <label htmlFor={`${id}-to`} className="sr-only">
          To
        </label>
        <input
          id={`${id}-to`}
          type="date"
          className={input}
          value={value.to}
          min={value.from}
          onChange={(e) => e.target.value && onChange({ ...value, to: e.target.value })}
        />
      </div>
    </fieldset>
  );
}
