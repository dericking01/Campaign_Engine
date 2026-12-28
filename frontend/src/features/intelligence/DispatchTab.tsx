"use client";

import type { IntelFilters } from "@/types";
import { MetricGrid, SendDefinitions } from "./shared";
import { OverviewFrame, pick } from "./OverviewTab";

export function DispatchTab({ filters }: { filters: IntelFilters }) {
  return (
    <OverviewFrame filters={filters}>
      {(d) => (
        <>
          <MetricGrid
            metrics={pick(d.metrics, ["runs", "eligible", "contacted", "messages_sent", "accepted_rate", "suppressed", "frequency_excluded"])}
          />
          <SendDefinitions />
        </>
      )}
    </OverviewFrame>
  );
}
