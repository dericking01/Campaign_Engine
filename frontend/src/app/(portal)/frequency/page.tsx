"use client";

import { BarChart3, Lock, ShieldCheck } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtDate, fmtDateTime, fmtNumber, relativeTime } from "@/lib/format";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Card, CardHeader, EmptyState, ErrorState, Skeleton, SkeletonTiles, StatTile } from "@/components/ui";
import { ColumnChart } from "@/components/charts/ColumnChart";
import { CustomerLookup } from "@/features/frequency/CustomerLookup";

export default function FrequencyPage() {
  const r = useResource(() => api.frequencySummary(), [], { intervalMs: 60_000 });
  const s = r.data;
  const days = s ? Math.round(s.window_hours / 24) : 7;

  return (
    <>
      <PageHeader
        eyebrow="Customer protection"
        title="Frequency protection"
        description="Every customer can receive at most a fixed number of campaign contacts in a rolling window, across all campaigns and channels. The cap protects customers and is not configurable."
        meta={
          s && (
            <span title={fmtDateTime(s.updated_at, { seconds: true })}>
              Updated {relativeTime(s.updated_at)} · {fmtDateTime(s.updated_at)} EAT
            </span>
          )
        }
      />

      {r.error && !s ? (
        <Card>
          <ErrorState error={r.error} moduleName="Frequency protection" onRetry={r.reload} />
        </Card>
      ) : !s ? (
        <div className="space-y-5">
          <Skeleton className="h-24 w-full" />
          <SkeletonTiles count={8} />
        </div>
      ) : (
        <div className="space-y-5">
          <Card className="overflow-hidden">
            <div className="pointer-events-none absolute -right-16 -top-20 h-56 w-56 rounded-full bg-highlight/15 blur-3xl" aria-hidden="true" />
            <div className="relative flex flex-col gap-5 md:flex-row md:items-center">
              <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-accent-soft text-accent-ink">
                <ShieldCheck className="h-7 w-7" aria-hidden="true" />
              </div>
              <div className="min-w-0 flex-1">
                <p className="text-[22px] font-semibold tracking-tight text-ink">
                  {s.cap} contacts per customer per rolling {s.window_hours} h
                  <span className="ml-2 align-middle text-[13px] font-normal text-ink-faint">({days} days)</span>
                </p>
                <p className="mt-1 max-w-3xl text-[13.5px] leading-relaxed text-ink-muted">
                  Before a message is reserved, the engine counts the customer&apos;s confirmed, ambiguous and reserved contacts in
                  the last {s.window_hours} hours. Customers at the cap are excluded from the run (exclusion reason
                  <span className="font-mono"> FREQUENCY_CAP</span>); ambiguous gateway outcomes count until reconciled, so a
                  customer is never over-contacted.
                </p>
              </div>
              <Badge tone="neutral" className="self-start md:self-center">
                <Lock className="h-3 w-3" aria-hidden="true" /> Not configurable
              </Badge>
            </div>
          </Card>

          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatTile label={`Customers contacted (${s.window_hours} h)`} value={fmtNumber(s.customers_contacted_window)} />
            <StatTile label="At the cap" value={fmtNumber(s.customers_at_cap)} tone="warning" hint={`${s.cap} of ${s.cap} contacts used`} />
            <StatTile label="One contact used" value={fmtNumber(s.customers_one_contact)} />
            <StatTile label="Ambiguous, held" value={fmtNumber(s.ambiguous_held)} hint="Counted until reconciled" tone={s.ambiguous_held > 0 ? "warning" : "default"} />
            <StatTile label="Open reservations" value={fmtNumber(s.reservations_open)} hint="Reserved, not yet submitted" />
            <StatTile label="Excluded today" value={fmtNumber(s.exclusions.today)} hint="Frequency-cap exclusions" />
            <StatTile label={`Excluded (${s.window_hours} h)`} value={fmtNumber(s.exclusions.window)} />
            <StatTile label="Legacy entries" value={fmtNumber(s.legacy_entries)} hint="Imported pre-engine contact history" />
          </div>

          <Card>
            <CardHeader icon={<BarChart3 />} title="Contacts and cap exclusions by day" description="Campaign contacts counted against the cap, and customers excluded because they had reached it." />
            {s.by_day.length === 0 ? (
              <EmptyState compact icon={<BarChart3 />} title="No daily data yet" />
            ) : (
              <ColumnChart
                data={s.by_day.map((d) => ({ date: d.date, contacts: d.contacts, exclusions: d.exclusions }))}
                xKey="date"
                series={[
                  { key: "contacts", label: "Contacts" },
                  { key: "exclusions", label: "Cap exclusions" },
                ]}
                formatX={(x) => fmtDate(x).slice(0, 6)}
                formatY={(v) => fmtNumber(v)}
                ariaLabel="Contacts and frequency-cap exclusions by day"
                height={230}
              />
            )}
          </Card>

          <CustomerLookup />
        </div>
      )}
    </>
  );
}
