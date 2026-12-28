"use client";

import { useMemo } from "react";
import { Megaphone } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtNumber, fmtPct, fmtTzs, humanize } from "@/lib/format";
import { Badge, Card, DataTable, EmptyState, ErrorState, type Column } from "@/components/ui";
import type { IntelCampaignRow, IntelFilters } from "@/types";
import { ExportButton, MetaBar, cleanFilters } from "./shared";

export function CampaignsTab({ filters, onOpen }: { filters: IntelFilters; onOpen: (id: number) => void }) {
  const key = JSON.stringify(filters);
  const r = useResource(() => api.intelCampaigns(filters), [key]);

  const columns = useMemo<Column<IntelCampaignRow>[]>(
    () => [
      {
        id: "campaign_name",
        header: "Campaign",
        accessor: (x) => x.campaign_name,
        hideable: false,
        cell: (x) => (
          <div className="min-w-[180px]">
            <button
              type="button"
              onClick={() => onOpen(x.campaign_id)}
              className="focus-ring rounded text-left font-medium text-ink hover:text-accent-ink hover:underline"
            >
              {x.campaign_name}
            </button>
            <p className="text-[12px] text-ink-faint">{x.base_name ?? "—"}</p>
          </div>
        ),
      },
      { id: "campaign_type", header: "Type", accessor: (x) => x.campaign_type ?? "", cell: (x) => (x.campaign_type ? <Badge tone="neutral">{x.campaign_type}</Badge> : "—") },
      { id: "intent", header: "Intent", accessor: (x) => x.intent ?? "", cell: (x) => humanize(x.intent) },
      { id: "channels", header: "Channels", accessor: (x) => x.channels.join(", "), cell: (x) => <span className="text-ink-muted">{x.channels.join(", ") || "—"}</span> },
      { id: "product_codes", header: "Products", accessor: (x) => x.product_codes.join(", "), defaultHidden: true },
      { id: "runs", header: "Runs", accessor: (x) => x.runs, align: "right", cell: (x) => fmtNumber(x.runs) },
      { id: "targeted", header: "Targeted", accessor: (x) => x.targeted, align: "right", cell: (x) => fmtNumber(x.targeted), defaultHidden: true },
      { id: "eligible", header: "Eligible", accessor: (x) => x.eligible, align: "right", cell: (x) => fmtNumber(x.eligible), defaultHidden: true },
      { id: "contacted", header: "Customer contacts", accessor: (x) => x.contacted, align: "right", cell: (x) => fmtNumber(x.contacted) },
      { id: "accepted_rate", header: "Accepted", accessor: (x) => x.accepted_rate, align: "right", cell: (x) => fmtPct(x.accepted_rate) },
      { id: "failed", header: "Failed", accessor: (x) => x.failed, align: "right", cell: (x) => fmtNumber(x.failed), defaultHidden: true },
      { id: "ambiguous", header: "Ambiguous", accessor: (x) => x.ambiguous, align: "right", cell: (x) => fmtNumber(x.ambiguous), defaultHidden: true },
      { id: "suppressed", header: "Suppressed", accessor: (x) => x.suppressed, align: "right", cell: (x) => fmtNumber(x.suppressed), defaultHidden: true },
      { id: "activations", header: "New subscriptions", accessor: (x) => x.activations, align: "right", cell: (x) => fmtNumber(x.activations) },
      { id: "conversion_rate", header: "Conversion", accessor: (x) => x.conversion_rate, align: "right", cell: (x) => fmtPct(x.conversion_rate, 2) },
      { id: "engaged", header: "Engaged", accessor: (x) => x.engaged, align: "right", cell: (x) => fmtNumber(x.engaged), defaultHidden: true },
      { id: "payers", header: "Payers", accessor: (x) => x.payers, align: "right", cell: (x) => fmtNumber(x.payers), defaultHidden: true },
      { id: "revenue_tzs", header: "Revenue", accessor: (x) => x.revenue_tzs, align: "right", cell: (x) => fmtTzs(x.revenue_tzs) },
      { id: "revenue_per_contact", header: "Rev / contact", accessor: (x) => x.revenue_per_contact, align: "right", cell: (x) => fmtTzs(x.revenue_per_contact), defaultHidden: true },
      { id: "churned_subscribers", header: "Post-campaign churn", accessor: (x) => x.churned_subscribers, align: "right", cell: (x) => fmtNumber(x.churned_subscribers) },
      { id: "churn_rate", header: "Churn rate", accessor: (x) => x.churn_rate, align: "right", cell: (x) => fmtPct(x.churn_rate, 2) },
      { id: "subscribers_contacted", header: "Subscribers contacted", accessor: (x) => x.subscribers_contacted, align: "right", cell: (x) => fmtNumber(x.subscribers_contacted), defaultHidden: true },
      { id: "opt_outs", header: "Churned (all contacted)", accessor: (x) => x.opt_outs, align: "right", cell: (x) => fmtNumber(x.opt_outs), defaultHidden: true },
    ],
    [onOpen]
  );

  if (r.error && !r.data) return <Card><ErrorState error={r.error} moduleName="Campaign Intelligence" onRetry={r.reload} /></Card>;
  return (
    <div className="space-y-4">
      <MetaBar meta={r.data?.meta} />
      <Card padded={false}>
        <DataTable
          id="intel-campaigns"
          data={r.data?.rows}
          loading={r.loading}
          columns={columns}
          rowKey={(x) => x.campaign_id}
          onRowClick={(x) => onOpen(x.campaign_id)}
          searchPlaceholder="Search campaigns…"
          initialSort={{ id: "contacted", desc: true }}
          toolbar={<ExportButton path="/intelligence/campaigns" filters={cleanFilters(filters)} filename="intelligence_campaigns.csv" />}
          empty={<EmptyState icon={<Megaphone />} title="No campaign activity in this period" description="Widen the date range or clear filters." />}
          caption="Campaign performance"
        />
      </Card>
    </div>
  );
}
