"use client";

import { useMemo, useState } from "react";
import { FlaskConical } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtNumber, fmtPct } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Alert, Badge, Card, CardHeader, EmptyState, ErrorState, Select, Skeleton } from "@/components/ui";
import type { CampaignSummary, IntelExperiment, IntelFilters } from "@/types";
import { MetaBar } from "./shared";

const CONCLUSION: Record<IntelExperiment["conclusion"], { tone: "info" | "warning" | "success"; title: string }> = {
  INSUFFICIENT_DATA: { tone: "warning", title: "Insufficient data" },
  NO_SIGNIFICANT_DIFFERENCE: { tone: "info", title: "No significant difference" },
  SIGNIFICANT: { tone: "success", title: "Significant difference" },
};

/** Conversion rate with confidence interval per variant, on one shared 0..max scale. */
function CiBars({ variants }: { variants: IntelExperiment["variants"] }) {
  const max = Math.max(0.0001, ...variants.map((v) => v.ci_high ?? v.rate ?? 0));
  const pos = (x: number) => `${Math.min(100, (x / max) * 100)}%`;
  return (
    <ul className="space-y-4" aria-label="Conversion rate by variant with confidence interval">
      {variants.map((v) => (
        <li key={v.key}>
          <div className="mb-1.5 flex flex-wrap items-baseline justify-between gap-2 text-[13px]">
            <span className="flex items-center gap-2 font-medium text-ink">
              Variant {v.key}
              {v.is_control && <Badge tone="neutral">Control</Badge>}
            </span>
            <span className="text-ink-muted" data-tabular>
              <b className="font-semibold text-ink">{fmtPct(v.rate, 2)}</b>
              {v.ci_low != null && v.ci_high != null && ` (CI ${fmtPct(v.ci_low, 2)} – ${fmtPct(v.ci_high, 2)})`} ·{" "}
              {fmtNumber(v.conversions)} / {fmtNumber(v.contacted)}
            </span>
          </div>
          <div className="relative h-3 rounded-full bg-surface-sunken">
            {v.ci_low != null && v.ci_high != null && (
              <div
                className={cn("absolute top-0 h-3 rounded-full", v.is_control ? "bg-ink-faint/35" : "bg-accent/30")}
                style={{ left: pos(v.ci_low), width: `calc(${pos(v.ci_high)} - ${pos(v.ci_low)})` }}
              />
            )}
            {v.rate != null && (
              <div
                className={cn("absolute -top-0.5 h-4 w-1 -translate-x-1/2 rounded-full", v.is_control ? "bg-ink-muted" : "bg-accent")}
                style={{ left: pos(v.rate) }}
              />
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

export function ExperimentsTab({ filters, campaigns }: { filters: IntelFilters; campaigns: CampaignSummary[] }) {
  const abCampaigns = useMemo(() => campaigns.filter((c) => c.campaign_type === "AB"), [campaigns]);
  const [picked, setPicked] = useState<string>("");
  const fromFilter = filters.campaign_id ? String(filters.campaign_id) : "";
  const campaignId = picked || fromFilter || (abCampaigns[0] ? String(abCampaigns[0].id) : "");
  const key = JSON.stringify(filters);
  const r = useResource(campaignId ? () => api.intelExperiment(Number(campaignId), filters) : null, [campaignId, key]);
  const options = abCampaigns.length ? abCampaigns : campaigns;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          icon={<FlaskConical />}
          title="Experiments"
          description="A/B variants compared against the control by conversion rate with confidence intervals. A difference counts only when the server marks it significant."
          action={
            <div className="w-full sm:w-72">
              <Select size="sm" aria-label="Experiment campaign" value={campaignId} onChange={(e) => setPicked(e.target.value)}>
                <option value="">Select a campaign…</option>
                {options.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </div>
          }
        />
        {abCampaigns.length === 0 && (
          <p className="mb-4 text-[12.5px] text-ink-faint">No campaign is marked as A/B yet; any campaign can be selected.</p>
        )}
        {!campaignId ? (
          <EmptyState compact icon={<FlaskConical />} title="Pick a campaign to view its experiment" />
        ) : r.error && !r.data ? (
          <ErrorState compact error={r.error} moduleName="Experiments" onRetry={r.reload} />
        ) : !r.data ? (
          <div className="space-y-3">
            <Skeleton className="h-6 w-1/2" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-full" />
          </div>
        ) : r.data.variants.length === 0 ? (
          <EmptyState compact icon={<FlaskConical />} title="No variant results yet" />
        ) : (
          <div className="space-y-5">
            <Alert tone={CONCLUSION[r.data.conclusion]?.tone ?? "info"} title={CONCLUSION[r.data.conclusion]?.title ?? r.data.conclusion}>
              {r.data.note}
            </Alert>
            <CiBars variants={r.data.variants} />
            <MetaBar meta={r.data.meta} />
          </div>
        )}
      </Card>
    </div>
  );
}
