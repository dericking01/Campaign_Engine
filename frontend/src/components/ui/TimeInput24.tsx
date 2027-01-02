"use client";

import { useId } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/cn";
import { Field, controlBase, controlBorder } from "./Field";

const pad = (n: number) => String(n).padStart(2, "0");

/** A time of day as HH:MM in 24-hour form, whatever the browser's locale
 *  (the native time input shows AM/PM on 12-hour systems). Hours are limited
 *  to [min, max]; minutes past ``max`` in its last hour are left out. */
export function TimeInput24({
  label,
  value,
  onChange,
  min = "00:00",
  max = "23:59",
  disabled,
  size = "md",
  error,
  hint,
}: {
  label?: React.ReactNode;
  value: string;
  onChange: (value: string) => void;
  min?: string;
  max?: string;
  disabled?: boolean;
  size?: "sm" | "md";
  error?: string;
  hint?: React.ReactNode;
}) {
  const id = useId();
  const [h, m] = (value || "").split(":").map((x) => parseInt(x, 10));
  const hh = Number.isNaN(h) ? null : h;
  const mm = Number.isNaN(m) ? 0 : m;
  const [minH, minM] = min.split(":").map(Number);
  const [maxH, maxM] = max.split(":").map(Number);
  const hours = Array.from({ length: maxH - minH + 1 }, (_, i) => minH + i);
  if (hh != null && !hours.includes(hh)) hours.push(hh); // keep an existing value visible
  const minutes = Array.from({ length: 60 }, (_, i) => i).filter(
    (x) => (hh !== maxH || x <= maxM) && (hh !== minH || x >= minM) || x === mm
  );
  const cls = cn(
    controlBase,
    controlBorder(error),
    "appearance-none pr-8 tabular-nums",
    size === "sm" ? "h-9 px-3 text-[13.5px]" : "h-11 px-3.5 text-[14.5px]"
  );
  const set = (nh: number, nm: number) => {
    let m2 = nm;
    if (nh === maxH && m2 > maxM) m2 = maxM;
    if (nh === minH && m2 < minM) m2 = minM;
    onChange(`${pad(nh)}:${pad(m2)}`);
  };

  return (
    <Field id={id} label={label} hint={hint ?? "24-hour, EAT"} error={error}>
      <div className="flex items-center gap-1.5">
        <div className="relative flex-1">
          <select id={id} aria-label="Hour" className={cls} disabled={disabled} value={hh ?? ""} onChange={(e) => set(Number(e.target.value), mm)}>
            {hh == null && <option value="">--</option>}
            {hours.sort((a, b) => a - b).map((x) => (
              <option key={x} value={x}>
                {pad(x)}
              </option>
            ))}
          </select>
          <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" aria-hidden="true" />
        </div>
        <span className="text-ink-muted" aria-hidden="true">
          :
        </span>
        <div className="relative flex-1">
          <select aria-label="Minute" className={cls} disabled={disabled || hh == null} value={mm} onChange={(e) => set(hh ?? minH, Number(e.target.value))}>
            {minutes.map((x) => (
              <option key={x} value={x}>
                {pad(x)}
              </option>
            ))}
          </select>
          <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" aria-hidden="true" />
        </div>
      </div>
    </Field>
  );
}
