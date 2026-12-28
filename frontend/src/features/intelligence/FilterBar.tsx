"use client";

import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { useDebounced } from "@/lib/hooks";
import { humanize } from "@/lib/format";
import { Button, DateRangePicker } from "@/components/ui";
import { CAMPAIGN_INTENTS, CAMPAIGN_TYPES, type CampaignSummary, type IntelFilters, type ZoneConfig } from "@/types";

const control =
  "h-9 rounded-lg border bg-surface px-2.5 text-[13px] focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20";

function FilterSelect({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[];
}) {
  return (
    <label className="inline-flex">
      <span className="sr-only">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={`${control} ${value ? "border-accent/50 text-ink" : "border-line-strong text-ink-muted"} max-w-[200px]`}
      >
        <option value="">{label}: all</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Shared filters for every intelligence view. */
export function FilterBar({
  value,
  onChange,
  campaigns,
  zones,
}: {
  value: IntelFilters;
  onChange: (f: IntelFilters) => void;
  campaigns: CampaignSummary[];
  zones: ZoneConfig[];
}) {
  const [product, setProduct] = useState(value.product_code ?? "");
  const debounced = useDebounced(product, 400);
  useEffect(() => {
    if ((value.product_code ?? "") !== debounced) onChange({ ...value, product_code: debounced || undefined });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const set = (k: keyof IntelFilters) => (v: string) => onChange({ ...value, [k]: v || undefined });
  const active = !!(value.product_code || value.zone || value.campaign_id || value.channel || value.campaign_type || value.intent);

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-line bg-surface p-3 shadow-soft" role="search" aria-label="Intelligence filters">
      <DateRangePicker
        value={{ from: value.from ?? "", to: value.to ?? "" }}
        onChange={(r) => onChange({ ...value, from: r.from, to: r.to })}
      />
      <span className="mx-1 hidden h-6 w-px bg-line md:block" aria-hidden="true" />
      <label className="inline-flex">
        <span className="sr-only">Product code</span>
        <input
          value={product}
          onChange={(e) => setProduct(e.target.value.toUpperCase())}
          placeholder="Product code"
          className={`${control} w-40 ${product ? "border-accent/50 text-ink" : "border-line-strong text-ink"} placeholder:text-ink-faint`}
        />
      </label>
      <FilterSelect label="Zone" value={value.zone ?? ""} onChange={set("zone")} options={zones.map((z) => ({ value: z.code, label: z.label }))} />
      <FilterSelect
        label="Campaign"
        value={value.campaign_id ? String(value.campaign_id) : ""}
        onChange={set("campaign_id")}
        options={campaigns.map((c) => ({ value: String(c.id), label: c.name }))}
      />
      <FilterSelect
        label="Channel"
        value={value.channel ?? ""}
        onChange={set("channel")}
        options={["SMS", "IVR", "DOCTOR"].map((c) => ({ value: c, label: c }))}
      />
      <FilterSelect
        label="Type"
        value={value.campaign_type ?? ""}
        onChange={set("campaign_type")}
        options={CAMPAIGN_TYPES.map((c) => ({ value: c, label: c === "AB" ? "A/B" : humanize(c) }))}
      />
      <FilterSelect
        label="Intent"
        value={value.intent ?? ""}
        onChange={set("intent")}
        options={CAMPAIGN_INTENTS.map((c) => ({ value: c, label: humanize(c) }))}
      />
      {active && (
        <Button
          size="sm"
          variant="ghost"
          icon={<X />}
          onClick={() => {
            setProduct("");
            onChange({ from: value.from, to: value.to });
          }}
        >
          Clear
        </Button>
      )}
    </div>
  );
}
