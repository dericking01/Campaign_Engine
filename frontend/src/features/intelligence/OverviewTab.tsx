"use client";

import { Gauge } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { Card, EmptyState, ErrorState, SkeletonTiles, Skeleton } from "@/components/ui";
import type { IntelFilters, IntelMetric, IntelOverview } from "@/types";
import { MetaBar, MetricGrid, SendDefinitions } from "./shared";
import { TrendChart } from "./TrendChart";

/** Overview data shared by the overview, billing and dispatch tabs. */
export function useOverview(filters: IntelFilters) {
  const key = JSON.stringify(filters);
  return useResource(() => api.intelOverview(filters), [key]);
}

export function pick(metrics: IntelMetric[], keys: string[]): IntelMetric[] {
  const by = new Map(metrics.map((m) => [m.key, m]));
  return keys.map((k) => by.get(k)).filter((m): m is IntelMetric => !!m);
}

export function OverviewFrame({
  filters,
  children,
}: {
  filters: IntelFilters;
  children: (d: IntelOverview) => React.ReactNode;
}) {
  const r = useOverview(filters);
  if (r.error && !r.data) return <Card><ErrorState error={r.error} moduleName="Campaign Intelligence" onRetry={r.reload} /></Card>;
  if (!r.data)
    return (
      <div className="space-y-5">
        <SkeletonTiles count={8} />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  return (
    <div className="space-y-5">
      <MetaBar meta={r.data.meta} />
      {children(r.data)}
    </div>
  );
}

export function OverviewTab({ filters }: { filters: IntelFilters }) {
  return (
    <OverviewFrame filters={filters}>
      {(d) => (
        <>
          {d.executive.length === 0 ? (
            <Card><EmptyState icon={<Gauge />} title="No metrics returned for these filters" /></Card>
          ) : (
            <MetricGrid metrics={d.executive.slice(0, 8)} />
          )}
          <Card>
            <TrendChart trend={d.trend} metrics={[...d.executive, ...d.metrics]} title="Daily trend" />
          </Card>
          <SendDefinitions />
        </>
      )}
    </OverviewFrame>
  );
}
