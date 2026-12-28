"use client";

import { useId, useRef } from "react";
import { cn } from "@/lib/cn";

export interface TabItem<K extends string = string> {
  key: K;
  label: React.ReactNode;
  icon?: React.ReactNode;
  count?: number | null;
  disabled?: boolean;
}

/** WAI-ARIA tabs: roving tabindex, Arrow/Home/End to move. Render the
 * active panel with <TabPanel> using the same `idBase`. */
export function Tabs<K extends string>({
  items,
  value,
  onChange,
  className,
  idBase,
  variant = "underline",
  "aria-label": ariaLabel,
}: {
  items: TabItem<K>[];
  value: K;
  onChange: (k: K) => void;
  className?: string;
  idBase?: string;
  variant?: "underline" | "pill";
  "aria-label"?: string;
}) {
  const auto = useId();
  const base = idBase ?? auto;
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const enabled = items.filter((i) => !i.disabled);

  function onKeyDown(e: React.KeyboardEvent, idx: number) {
    const keys = ["ArrowRight", "ArrowLeft", "Home", "End"];
    if (!keys.includes(e.key)) return;
    e.preventDefault();
    const cur = enabled.findIndex((i) => i.key === items[idx].key);
    let next = cur;
    if (e.key === "ArrowRight") next = (cur + 1) % enabled.length;
    if (e.key === "ArrowLeft") next = (cur - 1 + enabled.length) % enabled.length;
    if (e.key === "Home") next = 0;
    if (e.key === "End") next = enabled.length - 1;
    const target = enabled[next];
    onChange(target.key);
    refs.current[items.indexOf(target)]?.focus();
  }

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        "scrollbar-thin flex max-w-full gap-1 overflow-x-auto",
        variant === "underline" ? "border-b border-line" : "w-fit rounded-xl border border-line bg-surface-sunken p-1",
        className
      )}
    >
      {items.map((t, i) => {
        const selected = t.key === value;
        return (
          <button
            key={t.key}
            ref={(el) => {
              refs.current[i] = el;
            }}
            id={`${base}-tab-${t.key}`}
            role="tab"
            type="button"
            aria-selected={selected}
            aria-controls={`${base}-panel-${t.key}`}
            tabIndex={selected ? 0 : -1}
            disabled={t.disabled}
            onClick={() => onChange(t.key)}
            onKeyDown={(e) => onKeyDown(e, i)}
            className={cn(
              "focus-ring inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-[13px] font-medium transition-colors disabled:opacity-40",
              variant === "underline"
                ? cn(
                    "-mb-px rounded-t-md border-b-2 px-3 py-2.5",
                    selected ? "border-accent text-ink" : "border-transparent text-ink-muted hover:text-ink"
                  )
                : cn(
                    "rounded-lg px-3 py-1.5",
                    selected ? "bg-surface text-ink shadow-soft" : "text-ink-muted hover:text-ink"
                  )
            )}
          >
            {t.icon && <span className="[&>svg]:h-4 [&>svg]:w-4" aria-hidden="true">{t.icon}</span>}
            {t.label}
            {t.count != null && (
              <span className="rounded-full bg-surface-sunken px-1.5 py-0.5 text-[11px] text-ink-muted" data-tabular>
                {t.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export function TabPanel({
  idBase,
  tabKey,
  children,
  className,
}: {
  idBase: string;
  tabKey: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div role="tabpanel" id={`${idBase}-panel-${tabKey}`} aria-labelledby={`${idBase}-tab-${tabKey}`} className={className}>
      {children}
    </div>
  );
}

/** Compact single-choice control (radio-group semantics). */
export function Segmented<K extends string>({
  options,
  value,
  onChange,
  className,
  size = "md",
  "aria-label": ariaLabel,
}: {
  options: { value: K; label: React.ReactNode; icon?: React.ReactNode }[];
  value: K;
  onChange: (k: K) => void;
  className?: string;
  size?: "sm" | "md";
  "aria-label"?: string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  function onKeyDown(e: React.KeyboardEvent, idx: number) {
    if (!["ArrowRight", "ArrowLeft"].includes(e.key)) return;
    e.preventDefault();
    const next = (idx + (e.key === "ArrowRight" ? 1 : -1) + options.length) % options.length;
    onChange(options[next].value);
    refs.current[next]?.focus();
  }
  return (
    <div role="radiogroup" aria-label={ariaLabel} className={cn("inline-flex rounded-xl border border-line bg-surface-sunken p-1", className)}>
      {options.map((o, i) => {
        const selected = o.value === value;
        return (
          <button
            key={o.value}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={selected}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) => onKeyDown(e, i)}
            className={cn(
              "focus-ring inline-flex items-center gap-1.5 rounded-lg font-medium transition-colors",
              size === "sm" ? "px-2.5 py-1 text-[12.5px]" : "px-3.5 py-1.5 text-[13px]",
              selected ? "bg-surface text-ink shadow-soft" : "text-ink-muted hover:text-ink"
            )}
          >
            {o.icon && <span className="[&>svg]:h-3.5 [&>svg]:w-3.5" aria-hidden="true">{o.icon}</span>}
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
