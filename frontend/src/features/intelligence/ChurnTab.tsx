"use client";

import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { Card, ErrorState, Skeleton, SkeletonTiles } from "@/components/ui";
import type { IntelFilters } from "@/types";
import { ChurnView } from "./ChurnView";
import { MetaBar } from "./shared";

export function ChurnTab({ filters }: { filters: IntelFilters }) {
  const key = JSON.stringify(filters);
  const r = useResource(() => api.intelChurn(filters), [key]);
  if (r.error && !r.data) return <Card><ErrorState error={r.error} moduleName="Subscription & churn" onRetry={r.reload} /></Card>;
  if (!r.data)
    return (
      <div className="space-y-5">
        <SkeletonTiles count={6} />
        <Skeleton className="h-48 w-full" />
      </div>
    );
  return (
    <div className="space-y-5">
      <MetaBar meta={r.data.meta} />
      <Card>
        <ChurnView data={r.data} filters={filters} />
      </Card>
    </div>
  );
}
