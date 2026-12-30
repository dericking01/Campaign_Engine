"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/cn";
import { fmtNumber } from "@/lib/format";
import { Checkbox } from "@/components/ui";
import { Field, controlBase, controlBorder } from "@/components/ui/Field";
import type { CustomerProductStatus } from "@/types";

/** Multi-select dropdown of the configured AfyaCall products. With
 *  EXCLUDE_SUBSCRIBED the chosen products' current subscribers are left out;
 *  with TARGET_ACTIVE_SUBSCRIBERS only they are reached. */
export function ProductExclusionPicker({
  products,
  value,
  onChange,
  targeting,
}: {
  products: CustomerProductStatus[];
  value: string[];
  onChange: (codes: string[]) => void;
  targeting: boolean;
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

  const toggle = (code: string) => onChange(value.includes(code) ? value.filter((c) => c !== code) : [...value, code]);
  const labelOf = (code: string) => products.find((p) => p.product_code === code)?.label ?? code;
  const summary = value.length === 0 ? (targeting ? "Select a product" : "None, current subscribers are not excluded") : value.map(labelOf).join(", ");
  const hint = targeting
    ? "Only current subscribers of the selected products are reached."
    : value.length === 0
      ? "Warning: with nothing selected, current subscribers receive this campaign."
      : "Current subscribers of the selected products are left out. AFYACALL_SUBSCRIBER covers every product.";

  return (
    <Field id="product-exclusion" label={targeting ? "Target subscribers of" : "Exclude subscribers of"} hint={hint}>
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
          id="product-exclusion"
          data-testid="product-exclusion"
          aria-haspopup="listbox"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          className={cn(controlBase, controlBorder(), "flex h-11 items-center px-3.5 pr-9 text-left text-[14.5px]", value.length === 0 && "text-ink-faint")}
        >
          <span className="truncate">{summary}</span>
        </button>
        <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" aria-hidden="true" />
        {open && (
          <div role="listbox" aria-multiselectable="true" className="absolute z-20 mt-1 w-full space-y-3 rounded-lg border border-line bg-surface p-3 shadow-lg">
            {products.length === 0 && <p className="text-[13px] text-ink-muted">No products configured.</p>}
            {products.map((p) => (
              <div key={p.product_code}>
                <Checkbox
                  data-testid={`product-${p.product_code}`}
                  label={p.label === p.product_code ? p.product_code : `${p.label} (${p.product_code})`}
                  description={
                    p.last_success_at && p.subscribed_count != null
                      ? `${fmtNumber(p.subscribed_count)} subscribed now`
                      : "Not synced yet: the hourly sync picks it up once a campaign uses it, and runs wait until then"
                  }
                  checked={value.includes(p.product_code)}
                  onChange={() => toggle(p.product_code)}
                />
              </div>
            ))}
          </div>
        )}
      </div>
    </Field>
  );
}
