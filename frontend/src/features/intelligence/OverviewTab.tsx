"use client";

import { Gauge } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { Card, EmptyState, ErrorState, SkeletonTiles, Skeleton } from "@/components/ui";
import type { IntelFilters } from "@/types";
import { MetaBar, MetricGrid } from "./shared";
import { TrendChart } from "./TrendChart";

export function OverviewTab({ filters }: { filters: IntelFilters }) {
  const key = JSON.stringify(filters);
  const r = useResource(() => api.intelOverview(filters), [key]);
  if (r.error && !r.data) return <Card><ErrorState error={r.error} moduleName="Campaign Intelligence" onRetry={r.reload} /></Card>;
  if (!r.data)
    return (
      <div className="space-y-5">
        <SkeletonTiles count={8} />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  const d = r.data;
  return (
    <div className="space-y-5">
      <MetaBar meta={d.meta} />
      {d.metrics.length === 0 ? (
        <Card><EmptyState icon={<Gauge />} title="No metrics returned for these filters" /></Card>
      ) : (
        <MetricGrid metrics={d.metrics} />
      )}
      <Card>
        <TrendChart trend={d.trend} metrics={d.metrics} title="Daily trend" />
      </Card>
    </div>
  );
}
