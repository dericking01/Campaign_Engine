"use client";

import { ExternalLink } from "lucide-react";
import Link from "next/link";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtDate, fmtDuration, fmtNumber, fmtPct, fmtTzs, humanize } from "@/lib/format";
import { Badge, Drawer, ErrorState, Skeleton, SkeletonTiles, Table, TBody, TD, TH, THead, TR } from "@/components/ui";
import type { IntelBreakdownRow, IntelFilters } from "@/types";
import { MetaBar, MetricGrid, num } from "./shared";
import { TrendChart } from "./TrendChart";

const BREAKDOWN_FIELDS: { key: string; label: string; fmt: (v: number | null) => string }[] = [
  { key: "contacted", label: "Contacted", fmt: (v) => fmtNumber(v) },
  { key: "activations", label: "Activations", fmt: (v) => fmtNumber(v) },
  { key: "conversion_rate", label: "Conversion", fmt: (v) => fmtPct(v, 2) },
  { key: "engaged", label: "Engaged", fmt: (v) => fmtNumber(v) },
  { key: "revenue_tzs", label: "Revenue", fmt: (v) => fmtTzs(v) },
  { key: "opt_outs", label: "Opt-outs", fmt: (v) => fmtNumber(v) },
];

function rowLabel(r: IntelBreakdownRow): string {
  return String(r.label ?? r.zone ?? r.variant_key ?? r.key ?? "—");
}

function Breakdown({ title, rows, empty }: { title: string; rows: IntelBreakdownRow[]; empty: string }) {
  const fields = BREAKDOWN_FIELDS.filter((f) => rows.some((r) => f.key in r));
  return (
    <section>
      <h3 className="mb-2 text-[13.5px] font-semibold text-ink">{title}</h3>
      {rows.length === 0 ? (
        <p className="rounded-xl border border-line bg-surface-subtle px-4 py-3 text-[13px] text-ink-muted">{empty}</p>
      ) : (
        <div className="rounded-xl border border-line">
          <Table>
            <THead>
              <TR>
                <TH>{title.replace(/^By /, "")}</TH>
                {fields.map((f) => (
                  <TH key={f.key} className="text-right">
                    {f.label}
                  </TH>
                ))}
              </TR>
            </THead>
            <TBody>
              {rows.map((r, i) => (
                <TR key={i}>
                  <TD className="font-medium">{rowLabel(r)}</TD>
                  {fields.map((f) => (
                    <TD key={f.key} className="text-right">
                      {f.fmt(num(r[f.key]))}
                    </TD>
                  ))}
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
      )}
    </section>
  );
}

/** Per-campaign drill-down: metrics, runs with exclusion breakdown, zones, variants, trend. */
export function CampaignDrawer({
  campaignId,
  filters,
  onClose,
}: {
  campaignId: number | null;
  filters: IntelFilters;
  onClose: () => void;
}) {
  const key = JSON.stringify(filters);
  const r = useResource(campaignId != null ? () => api.intelCampaign(campaignId, filters) : null, [campaignId, key]);
  const d = r.data;
  return (
    <Drawer
      open={campaignId != null}
      onClose={onClose}
      width="xl"
      title={d?.campaign.name ?? (campaignId != null ? `Campaign #${campaignId}` : "")}
      description={
        d ? (
          <span className="flex flex-wrap items-center gap-1.5">
            {d.campaign.campaign_type && <Badge tone="neutral">{d.campaign.campaign_type}</Badge>}
            {d.campaign.intent && <Badge tone="info">{humanize(d.campaign.intent)}</Badge>}
          </span>
        ) : undefined
      }
      headerAction={
        campaignId != null ? (
          <Link
            href="/campaigns"
            className="focus-ring hidden items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[12.5px] font-medium text-ink-muted hover:bg-surface-sunken hover:text-ink sm:inline-flex"
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" /> Campaigns
          </Link>
        ) : undefined
      }
      data-testid="intel-campaign-drawer"
    >
      {r.error && !d ? (
        <ErrorState error={r.error} moduleName="Campaign drill-down" onRetry={r.reload} />
      ) : !d ? (
        <div className="space-y-4">
          <SkeletonTiles count={4} />
          <Skeleton className="h-48 w-full" />
        </div>
      ) : (
        <div className="space-y-6">
          <MetaBar meta={d.meta} />
          {d.metrics.length > 0 && <MetricGrid metrics={d.metrics} />}

          <section>
            <h3 className="mb-2 text-[13.5px] font-semibold text-ink">Runs</h3>
            {d.runs.length === 0 ? (
              <p className="rounded-xl border border-line bg-surface-subtle px-4 py-3 text-[13px] text-ink-muted">No runs in this period.</p>
            ) : (
              <div className="rounded-xl border border-line">
                <Table>
                  <THead>
                    <TR>
                      <TH>Run</TH>
                      <TH>Date</TH>
                      <TH>Status</TH>
                      <TH className="text-right">Contacted</TH>
                      <TH className="text-right">Accepted</TH>
                      <TH>Exclusions</TH>
                      <TH className="text-right">Duration</TH>
                      <TH className="text-right">Actual TPS</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {d.runs.map((run) => {
                      const excl = Object.entries(run.exclusion_breakdown ?? {}).filter(([, v]) => v > 0);
                      return (
                        <TR key={run.run_id}>
                          <TD>
                            <Link href={`/runs?run=${run.run_id}`} className="focus-ring rounded font-medium text-accent-ink hover:underline">
                              #{run.run_id}
                            </Link>
                          </TD>
                          <TD className="whitespace-nowrap text-ink-muted">{fmtDate(run.run_date)}</TD>
                          <TD>
                            <Badge>{run.status}</Badge>
                          </TD>
                          <TD className="text-right">{fmtNumber(num(run.contacted))}</TD>
                          <TD className="text-right">{fmtPct(num(run.accepted_rate))}</TD>
                          <TD>
                            {excl.length === 0 ? (
                              <span className="text-ink-faint">none</span>
                            ) : (
                              <div className="flex max-w-[280px] flex-wrap gap-1">
                                {excl.map(([k, v]) => (
                                  <Badge key={k} tone={k === "FREQUENCY_CAP" ? "warning" : "neutral"}>
                                    {`${humanize(k)} ${fmtNumber(v)}`}
                                  </Badge>
                                ))}
                              </div>
                            )}
                          </TD>
                          <TD className="text-right">{fmtDuration(run.duration_s)}</TD>
                          <TD className="text-right">{run.actual_tps == null ? "—" : fmtNumber(run.actual_tps, 1)}</TD>
                        </TR>
                      );
                    })}
                  </TBody>
                </Table>
              </div>
            )}
          </section>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Breakdown title="By zone" rows={d.by_zone} empty="No zone breakdown available." />
            <Breakdown title="By variant" rows={d.by_variant} empty="Single-variant campaign or no variant data." />
          </div>

          <section className="rounded-2xl border border-line p-4">
            <TrendChart trend={d.trend} metrics={d.metrics} title="Campaign trend" />
          </section>
        </div>
      )}
    </Drawer>
  );
}
