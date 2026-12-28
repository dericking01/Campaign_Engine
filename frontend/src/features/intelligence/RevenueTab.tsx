"use client";

import { Card } from "@/components/ui";
import { fmtDate } from "@/lib/format";
import type { IntelFilters } from "@/types";
import { MetricGrid } from "./shared";
import { OverviewFrame, pick } from "./OverviewTab";

export function RevenueTab({ filters }: { filters: IntelFilters }) {
  return (
    <OverviewFrame filters={filters}>
      {(d) => {
        const billing = d.meta.sources.find((s) => s.key === "charges");
        return (
          <>
            <MetricGrid metrics={pick(d.metrics, ["payers", "revenue_tzs", "revenue_per_contact", "activations", "conversion_rate", "sms_cost"])} />
            <Card>
              <h3 className="mb-1.5 text-[13.5px] font-semibold text-ink">Billing coverage</h3>
              <p className="text-[13px] text-ink-muted" data-testid="billing-coverage">
                Revenue is the gross total of successful charges (billing.icg_payments, whole TZS) attributed to a send.
                {billing?.coverage_from
                  ? ` Coverage: ${fmtDate(billing.coverage_from)} to ${fmtDate(billing.coverage_to)}.`
                  : " Coverage: not yet available."}{" "}
                Only partitions attached to the payments table are visible. The source records no refunds or reversals,
                so net revenue is not reported.
              </p>
            </Card>
          </>
        );
      }}
    </OverviewFrame>
  );
}
