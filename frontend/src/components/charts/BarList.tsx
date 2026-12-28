"use client";

import { cn } from "@/lib/cn";
import { SINGLE_SERIES_HUE } from "./palette";

/** Ranked horizontal bars for one measure (single hue, no legend). Labels
 * and values are text, the bar only carries magnitude. */
export function BarList({
  items,
  format = (v) => v.toLocaleString(),
  className,
  max,
  ariaLabel,
}: {
  items: { key: string; label: React.ReactNode; value: number; hint?: React.ReactNode }[];
  format?: (v: number) => string;
  className?: string;
  max?: number;
  ariaLabel?: string;
}) {
  const top = max ?? Math.max(1, ...items.map((i) => i.value));
  return (
    <ul className={cn("space-y-2.5", className)} aria-label={ariaLabel}>
      {items.map((it) => (
        <li key={it.key} className="group">
          <div className="mb-1 flex items-baseline justify-between gap-3 text-[12.5px]">
            <span className="min-w-0 truncate text-ink-muted">{it.label}</span>
            <span className="shrink-0 font-semibold text-ink" data-tabular>
              {format(it.value)}
              {it.hint && <span className="ml-1.5 font-normal text-ink-faint">{it.hint}</span>}
            </span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-surface-sunken">
            <div
              className="h-full rounded-full transition-[width] duration-500 ease-out group-hover:brightness-110"
              style={{ width: `${Math.max(0.5, (it.value / top) * 100)}%`, backgroundColor: SINGLE_SERIES_HUE }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}
