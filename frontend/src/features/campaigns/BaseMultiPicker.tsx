"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/cn";
import { Checkbox } from "@/components/ui";
import { Field, controlBase, controlBorder } from "@/components/ui/Field";
import type { CampaignBaseSummary } from "@/types";

/** Multi-select dropdown of bases. The first base chosen is the campaign's
 *  primary base; every chosen base gets its own zone quotas. */
export function BaseMultiPicker({
  bases,
  value,
  onChange,
  hint,
}: {
  bases: CampaignBaseSummary[];
  value: string[];
  onChange: (ids: string[]) => void;
  hint?: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const toggle = (id: string) => onChange(value.includes(id) ? value.filter((v) => v !== id) : [...value, id]);
  const nameOf = (id: string) => bases.find((b) => String(b.id) === id)?.name ?? `Base ${id}`;
  const summary = value.length === 0 ? "Select one or more bases..." : value.length === 1 ? nameOf(value[0]) : `${value.length} bases: ${value.map(nameOf).join(", ")}`;

  return (
    <Field id="base-picker" label="Bases" required hint={hint}>
      <div
        className="relative"
        ref={ref}
        onKeyDown={(e) => {
          // Escape closes only this list, not the campaign drawer around it.
          if (e.key === "Escape" && open) {
            e.preventDefault();
            e.stopPropagation();
            setOpen(false);
          }
        }}
      >
        <button
          type="button"
          id="base-picker"
          data-testid="base-picker"
          aria-haspopup="listbox"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          className={cn(controlBase, controlBorder(), "flex h-11 items-center px-3.5 pr-9 text-left text-[14.5px]", value.length === 0 && "text-ink-faint")}
        >
          <span className="truncate">{summary}</span>
        </button>
        <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" aria-hidden="true" />
        {open && (
          <div
            role="listbox"
            aria-multiselectable="true"
            className="scrollbar-thin absolute z-20 mt-1 max-h-80 w-full space-y-2.5 overflow-y-auto overscroll-contain rounded-lg border border-line bg-surface p-3 shadow-lg"
          >
            {bases.length === 0 && <p className="text-[13px] text-ink-muted">No bases imported yet.</p>}
            {bases.map((b) => (
              <div key={b.id}>
                <Checkbox
                  data-testid={`base-option-${b.id}`}
                  label={b.name}
                  description={value[0] === String(b.id) && value.length > 1 ? "Primary base" : undefined}
                  checked={value.includes(String(b.id))}
                  onChange={() => toggle(String(b.id))}
                />
              </div>
            ))}
          </div>
        )}
      </div>
    </Field>
  );
}
