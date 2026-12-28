"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ArrowRight, BarChart3, BrainCircuit, Gauge, MessagesSquare, RefreshCw, Stethoscope, TrendingUp } from "lucide-react";
import { api } from "@/services/api";
import type { AnalyticsRollup, CampaignRun, ConversionResult } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Input, Select, SkeletonTiles, StatTile, useToast } from "@/components/ui";
import { BarRow, StackedBarChart } from "@/components/charts/StackedBarChart";
import { SINGLE_SERIES_HUE, statusColor } from "@/components/charts/palette";
import { CampaignsReportCard } from "@/features/reports/CampaignsReportCard";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDate, fmtDateTime, fmtDuration, fmtNumber, fmtPct } from "@/lib/format";

function breakdownToRows(breakdown: Record<string, Record<string, number>>): { rows: BarRow[]; statuses: string[] } {
  const statusSet = new Set<string>();
  for (const statuses of Object.values(breakdown)) for (const s of Object.keys(statuses)) statusSet.add(s);
  const statuses = Array.from(statusSet);
  const rows: BarRow[] = Object.entries(breakdown).map(([category, statusCounts]) => ({
    category,
    segments: statuses.map((s) => ({ key: s, label: s, value: statusCounts[s] ?? 0, color: statusColor(s) })),
  }));
  return { rows, statuses };
}

function BreakdownCard({ title, breakdown }: { title: string; breakdown: Record<string, Record<string, number>> | null | undefined }) {
  if (!breakdown) return null;
  const { rows, statuses } = breakdownToRows(breakdown);
  if (rows.length === 0) return null;
  return (
    <Card>
      <CardHeader title={title} />
      <StackedBarChart rows={rows} legend={statuses.map((s) => ({ key: s, label: s, value: 0, color: statusColor(s) }))} />
    </Card>
  );
}

export default function ReportsPage() {
  const toast = useToast();
  const campaigns = useResource(() => api.campaigns(), []);
  const allRuns = useResource(() => api.campaignRuns(), []);
  const [campaignId, setCampaignId] = useState("");
  const [runId, setRunId] = useState("");
  const summary = useResource(campaignId ? () => api.campaignAnalyticsSummary(Number(campaignId)) : null, [campaignId]);

  const [rollup, setRollup] = useState<AnalyticsRollup | null>(null);
  const [rollupError, setRollupError] = useState<unknown>(null);
  const [loadingRollup, setLoadingRollup] = useState(false);

  const [productCode, setProductCode] = useState("AFYACALL_SUBSCRIBER");
  const [conversion, setConversion] = useState<ConversionResult | null>(null);
  const [checking, setChecking] = useState(false);

  const runs: CampaignRun[] = useMemo(
    () =>
      (allRuns.data ?? [])
        .filter((r) => r.campaign_id === Number(campaignId))
        .sort((a, b) => b.run_date.localeCompare(a.run_date)),
    [allRuns.data, campaignId]
  );

  useEffect(() => {
    setRunId("");
    setRollup(null);
    setConversion(null);
  }, [campaignId]);

  const loadRollup = useCallback(
    (id: number, refresh = false) => {
      setLoadingRollup(true);
      setRollupError(null);
      api
        .runRollup(id, refresh)
        .then((r) => {
          setRollup(r);
          if (refresh) toast.success("Analytics recomputed");
        })
        .catch((err) => setRollupError(err))
        .finally(() => setLoadingRollup(false));
    },
    [toast]
  );

  useEffect(() => {
    setConversion(null);
    if (!runId) {
      setRollup(null);
      return;
    }
    loadRollup(Number(runId));
  }, [runId, loadRollup]);

  async function onCheckConversion() {
    if (!runId) return;
    setChecking(true);
    try {
      setConversion(await api.runConversion(Number(runId), productCode.trim()));
    } catch (err) {
      toast.error("Could not compute conversion", errorMessage(err));
    } finally {
      setChecking(false);
    }
  }

  const core = rollup?.core_metrics;
  const daysActiveRows: BarRow[] | null = rollup?.chat_engagement
    ? Object.entries(rollup.chat_engagement.days_active_distribution)
        .sort((a, b) => Number(a[0]) - Number(b[0]))
        .map(([d, users]) => ({
          category: `${d} day${d === "1" ? "" : "s"}`,
          segments: [{ key: "users", label: "users", value: users, color: SINGLE_SERIES_HUE }],
        }))
    : null;

  return (
    <>
      <PageHeader
        title="Reports & Analytics"
        description="Campaign, zone, channel and demographic performance, engagement primitives and subscription attribution per run."
      />

      <Link
        href="/intelligence"
        className="focus-ring group mb-6 flex items-center gap-4 rounded-2xl border border-line bg-gradient-to-r from-accent-soft via-surface to-surface p-4 shadow-soft transition-colors hover:border-accent/40"
      >
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent text-accent-fg">
          <BrainCircuit className="h-5 w-5" aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[14px] font-semibold text-ink">Campaign Intelligence</span>
          <span className="block text-[13px] text-ink-muted">
            Conversion, revenue, message performance and experiments across campaigns live in the Intelligence module.
          </span>
        </span>
        <ArrowRight className="h-4 w-4 shrink-0 text-ink-faint transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
      </Link>

      <CampaignsReportCard />

      <Card className="mb-6">
        <CardHeader title="Run analytics" description="Pick a campaign, then one of its runs." />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Select label="Campaign" value={campaignId} onChange={(e) => setCampaignId(e.target.value)} disabled={!campaigns.data}>
            <option value="">{campaigns.data ? "Select a campaign…" : "Loading campaigns…"}</option>
            {(campaigns.data ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          <Select label="Run" value={runId} onChange={(e) => setRunId(e.target.value)} disabled={!campaignId || runs.length === 0}>
            <option value="">{campaignId && runs.length === 0 ? "No runs yet" : "Select a run…"}</option>
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                #{r.id} · {fmtDate(r.run_date)} · {r.status.replace(/_/g, " ")}
              </option>
            ))}
          </Select>
        </div>
        {campaigns.error && <ErrorState compact error={campaigns.error} onRetry={campaigns.reload} />}
      </Card>

      {!campaignId ? (
        <Card>
          <EmptyState icon={<BarChart3 />} title="Select a campaign to view its analytics" />
        </Card>
      ) : (
        <>
          {summary.error ? (
            <Card className="mb-6">
              <ErrorState compact error={summary.error} onRetry={summary.reload} />
            </Card>
          ) : summary.data ? (
            <Card className="mb-6">
              <CardHeader
                title="Campaign summary"
                description={`Aggregated across ${summary.data.rolled_up_runs} of ${summary.data.total_runs} run(s) with computed analytics.`}
              />
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
                <StatTile size="sm" label="Total audience" value={fmtNumber(summary.data.total_audience)} />
                <StatTile size="sm" label="Total sent" tone="success" value={fmtNumber(summary.data.total_sent)} />
                <StatTile size="sm" label="Total dead" tone="danger" value={fmtNumber(summary.data.total_dead)} />
                <StatTile size="sm" label="Failed unconfirmed" tone="warning" value={fmtNumber(summary.data.total_failed_unconfirmed)} />
                <StatTile size="sm" label="Avg success rate" value={fmtPct(summary.data.avg_success_rate)} />
                <StatTile size="sm" label="Avg engagement rate" value={fmtPct(summary.data.avg_engagement_rate)} />
              </div>
            </Card>
          ) : (
            <SkeletonTiles count={6} className="mb-6 xl:grid-cols-6" />
          )}

          {!runId ? (
            <Card>
              <EmptyState icon={<Gauge />} title="Select a run to see its full analytics" />
            </Card>
          ) : rollupError != null && !rollup ? (
            <Card>
              <ErrorState error={rollupError} title="Could not load run analytics" onRetry={() => loadRollup(Number(runId))} />
            </Card>
          ) : loadingRollup && !rollup ? (
            <SkeletonTiles count={6} className="xl:grid-cols-6" />
          ) : (
            core &&
            rollup && (
              <>
                <Card className="mb-6">
                  <CardHeader
                    title={core.campaign_name}
                    description={`Run ${fmtDate(core.run_date)} · computed ${fmtDateTime(rollup.computed_at)}`}
                    action={
                      <>
                        <Badge dot>{core.run_status}</Badge>
                        <Button size="sm" variant="outline" icon={<RefreshCw />} loading={loadingRollup} onClick={() => loadRollup(Number(runId), true)}>
                          Recompute
                        </Button>
                      </>
                    }
                  />
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
                    <StatTile size="sm" label="Total audience" value={fmtNumber(core.total_audience)} />
                    <StatTile size="sm" label="Unique customers messaged" value={fmtNumber(core.unique_customers_messaged)} />
                    <StatTile size="sm" label="Success rate" tone="success" value={fmtPct(core.success_rate)} />
                    <StatTile size="sm" label="Actual TPS" value={core.actual_tps != null ? core.actual_tps.toFixed(2) : "—"} />
                    <StatTile size="sm" label="Duration" value={fmtDuration(core.duration_seconds)} />
                    <StatTile
                      size="sm"
                      label="Sent / Dead / Unconfirmed"
                      value={`${fmtNumber(core.status_counts.SENT ?? 0)} / ${fmtNumber(core.status_counts.DEAD ?? 0)} / ${fmtNumber(
                        core.status_counts.FAILED_UNCONFIRMED ?? 0
                      )}`}
                    />
                  </div>
                </Card>

                <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                  <BreakdownCard title="Zone performance" breakdown={core.zone_breakdown} />
                  <BreakdownCard title="Channel performance" breakdown={core.channel_breakdown} />
                  <BreakdownCard title="Performance by gender" breakdown={core.demographic_breakdown?.by_gender} />
                  <BreakdownCard title="Performance by ARPU segment" breakdown={core.demographic_breakdown?.by_arpu_segment} />
                </div>

                {rollup.chat_engagement && (
                  <Card className="mt-6">
                    <CardHeader
                      icon={<MessagesSquare />}
                      title="Chatbot engagement"
                      description="APU (active promo users), HGU (highly engaged users, more than 5 SMS) and engagement rate = HGU / APU."
                    />
                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5">
                      <StatTile size="sm" label="APU" value={fmtNumber(rollup.chat_engagement.apu)} />
                      <StatTile size="sm" label="HGU" value={fmtNumber(rollup.chat_engagement.hgu)} />
                      <StatTile size="sm" label="Engagement rate" value={fmtPct(rollup.chat_engagement.engagement_rate)} />
                      <StatTile size="sm" label="Avg messages / user" value={fmtNumber(rollup.chat_engagement.avg_messages_per_user, 1)} />
                      <StatTile size="sm" label="Avg active days / user" value={fmtNumber(rollup.chat_engagement.avg_active_days_per_user, 1)} />
                    </div>
                    {daysActiveRows && daysActiveRows.length > 0 && (
                      <div className="mt-6">
                        <p className="eyebrow mb-3">Days active distribution (users)</p>
                        <StackedBarChart rows={daysActiveRows} legend={[]} />
                      </div>
                    )}
                  </Card>
                )}

                {rollup.provider_engagement && (
                  <Card className="mt-6">
                    <CardHeader
                      icon={<Stethoscope />}
                      title="Provider (doctor discovery) engagement"
                      description="Customers who had a provider surfaced or viewed during the run window: the closest available proxy for doctor calls (no telephony call log exists)."
                    />
                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                      <StatTile size="sm" label="Audience" value={fmtNumber(rollup.provider_engagement.audience_size)} />
                      <StatTile size="sm" label="Engaged" value={fmtNumber(rollup.provider_engagement.engaged_count)} />
                      <StatTile size="sm" label="Engagement rate" value={fmtPct(rollup.provider_engagement.engagement_rate)} />
                      <StatTile size="sm" label="Total events" value={fmtNumber(rollup.provider_engagement.total_events)} />
                    </div>
                  </Card>
                )}

                <Card className="mt-6">
                  <CardHeader
                    icon={<TrendingUp />}
                    title="Subscription conversion"
                    description="By product code. Reports correlation among the run's audience, not proven causation."
                  />
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
                    <Input wrapperClassName="flex-1" label="Product code" value={productCode} onChange={(e) => setProductCode(e.target.value)} />
                    <Button icon={<TrendingUp />} loading={checking} onClick={onCheckConversion} disabled={!productCode.trim()}>
                      Check conversion
                    </Button>
                  </div>
                  {conversion && (
                    <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3">
                      <StatTile size="sm" label="Audience" value={fmtNumber(conversion.audience_size)} />
                      <StatTile size="sm" label="Subscribed" tone="success" value={fmtNumber(conversion.subscribed_count)} />
                      <StatTile size="sm" label="Conversion rate" value={fmtPct(conversion.conversion_rate)} />
                    </div>
                  )}
                </Card>
              </>
            )
          )}
        </>
      )}
    </>
  );
}
