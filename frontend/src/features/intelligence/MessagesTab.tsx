"use client";

import { useMemo, useState } from "react";
import { AlertTriangle, MessageSquareText } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtNumber, fmtPct, fmtTzs } from "@/lib/format";
import { Badge, Card, DataTable, EmptyState, ErrorState, Segmented, Tooltip, type Column } from "@/components/ui";
import type { IntelFilters, IntelGroupBy, IntelMessageRow } from "@/types";
import { ExportButton, MetaBar, cleanFilters } from "./shared";

const GROUPS: { value: IntelGroupBy; label: string }[] = [
  { value: "template", label: "Template" },
  { value: "variant", label: "Variant" },
  { value: "campaign_type", label: "Campaign type" },
  { value: "product", label: "Product" },
  { value: "zone", label: "Zone" },
  { value: "hour", label: "Hour" },
];

export function MessagesTab({ filters }: { filters: IntelFilters }) {
  const [groupBy, setGroupBy] = useState<IntelGroupBy>("template");
  const key = JSON.stringify(filters);
  const r = useResource(() => api.intelMessages(groupBy, filters), [key, groupBy]);
  const groupLabel = GROUPS.find((g) => g.value === groupBy)?.label ?? groupBy;

  const columns = useMemo<Column<IntelMessageRow>[]>(
    () => [
      {
        id: "label",
        header: groupLabel,
        menuLabel: "Group",
        hideable: false,
        accessor: (x) => x.label,
        cell: (x) => (
          <div className="flex min-w-[160px] items-center gap-2">
            <span className="font-medium">{x.label}</span>
            {x.low_sample && (
              <Tooltip content="Sample too small for a reliable rate. Treat differences as noise.">
                <span tabIndex={0} className="focus-ring rounded-full">
                  <Badge tone="warning">
                    <AlertTriangle className="h-3 w-3" aria-hidden="true" /> Low sample
                  </Badge>
                </span>
              </Tooltip>
            )}
          </div>
        ),
      },
      { id: "sample_size", header: "Sample", accessor: (x) => x.sample_size, align: "right", cell: (x) => fmtNumber(x.sample_size) },
      { id: "contacted", header: "Contacted", accessor: (x) => x.contacted, align: "right", cell: (x) => fmtNumber(x.contacted) },
      { id: "activations", header: "Activations", accessor: (x) => x.activations, align: "right", cell: (x) => fmtNumber(x.activations) },
      { id: "conversion_rate", header: "Conversion", accessor: (x) => x.conversion_rate, align: "right", cell: (x) => fmtPct(x.conversion_rate, 2) },
      { id: "engaged", header: "Engaged", accessor: (x) => x.engaged, align: "right", cell: (x) => fmtNumber(x.engaged), defaultHidden: true },
      { id: "engagement_rate", header: "Engagement", accessor: (x) => x.engagement_rate, align: "right", cell: (x) => fmtPct(x.engagement_rate, 2) },
      { id: "revenue_tzs", header: "Revenue", accessor: (x) => x.revenue_tzs, align: "right", cell: (x) => fmtTzs(x.revenue_tzs) },
      { id: "revenue_per_contact", header: "Rev / contact", accessor: (x) => x.revenue_per_contact, align: "right", cell: (x) => fmtTzs(x.revenue_per_contact) },
      { id: "opt_outs", header: "Opt-outs", accessor: (x) => x.opt_outs, align: "right", cell: (x) => fmtNumber(x.opt_outs), defaultHidden: true },
      { id: "opt_out_rate", header: "Opt-out rate", accessor: (x) => x.opt_out_rate, align: "right", cell: (x) => fmtPct(x.opt_out_rate, 2) },
    ],
    [groupLabel]
  );

  const lowCount = r.data?.rows.filter((x) => x.low_sample).length ?? 0;
  const f = cleanFilters(filters);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Segmented size="sm" aria-label="Group messages by" options={GROUPS} value={groupBy} onChange={setGroupBy} />
        {lowCount > 0 && (
          <p className="flex items-center gap-1.5 text-[12.5px] text-warning-ink">
            <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
            {lowCount} {lowCount === 1 ? "group has" : "groups have"} a low sample size
          </p>
        )}
      </div>
      {r.error && !r.data ? (
        <Card><ErrorState error={r.error} moduleName="Message intelligence" onRetry={r.reload} /></Card>
      ) : (
        <>
          <MetaBar meta={r.data?.meta} />
          <Card padded={false}>
            <DataTable
              id={`intel-messages-${groupBy}`}
              data={r.data && (r.data.group_by === groupBy || !r.loading) ? r.data.rows : null}
              loading={r.loading}
              columns={columns}
              rowKey={(x) => x.key}
              initialSort={{ id: groupBy === "hour" ? "label" : "sample_size", desc: groupBy !== "hour" }}
              searchPlaceholder={`Search ${groupLabel.toLowerCase()}s…`}
              rowClassName={(x) => (x.low_sample ? "text-ink-muted" : undefined)}
              toolbar={<ExportButton path="/intelligence/messages" filters={{ ...f, group_by: groupBy }} filename={`intelligence_messages_${groupBy}.csv`} />}
              empty={<EmptyState icon={<MessageSquareText />} title="No message data for this grouping" />}
              caption={`Message performance by ${groupLabel}`}
            />
          </Card>
        </>
      )}
    </div>
  );
}
