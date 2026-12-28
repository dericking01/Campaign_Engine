"use client";

import { AlertTriangle, UserMinus } from "lucide-react";
import { ColumnChart } from "@/components/charts/ColumnChart";
import { fmtNumber, fmtPct } from "@/lib/format";
import { Badge, EmptyState, StatTile, Table, TBody, TD, TH, THead, TR, Tooltip } from "@/components/ui";
import type { IntelChurn, IntelChurnRow, IntelFilters } from "@/types";
import { ExportButton, cleanFilters } from "./shared";

function ChurnTable({
  title,
  rows,
  group,
  filters,
}: {
  title: string;
  rows: IntelChurnRow[];
  group: string;
  filters?: IntelFilters;
}) {
  return (
    <section>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-[13.5px] font-semibold text-ink">{title}</h3>
        {filters && (
          <ExportButton
            path="/intelligence/churn"
            filters={{ ...cleanFilters(filters), group_by: group }}
            filename={`intelligence_churn_${group}.csv`}
            label="CSV"
          />
        )}
      </div>
      {rows.length === 0 ? (
        <p className="rounded-xl border border-line bg-surface-subtle px-4 py-3 text-[13px] text-ink-muted">
          No post-campaign churn among contacted subscribers.
        </p>
      ) : (
        <div className="rounded-xl border border-line">
          <Table>
            <THead>
              <TR>
                <TH>{title.replace(/^By /, "")}</TH>
                <TH className="text-right">Subscribers contacted</TH>
                <TH className="text-right">Churned</TH>
                <TH className="text-right">Churn rate</TH>
              </TR>
            </THead>
            <TBody>
              {rows.map((r) => (
                <TR key={r.key}>
                  <TD className="font-medium">
                    <span className="flex items-center gap-1.5">
                      {r.label}
                      {r.low_sample && (
                        <Tooltip content="Fewer than 100 subscribers: treat the rate as indicative.">
                          <span tabIndex={0} className="focus-ring rounded-full">
                            <AlertTriangle className="h-3.5 w-3.5 text-warning" aria-label="Low sample" />
                          </span>
                        </Tooltip>
                      )}
                    </span>
                    {r.note && <span className="block text-[12px] font-normal text-ink-faint">{r.note}</span>}
                  </TD>
                  <TD className="text-right">{fmtNumber(r.subscribers)}</TD>
                  <TD className="text-right">{fmtNumber(r.churned)}</TD>
                  <TD className="text-right">{fmtPct(r.churn_rate, 2)}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
      )}
    </section>
  );
}

/** Post-campaign (attributed) churn among subscribers contacted; never causal. */
export function ChurnView({ data, filters, compact = false }: { data: IntelChurn; filters?: IntelFilters; compact?: boolean }) {
  const d = data;
  const defs = d.definitions;
  if (d.subscribers_contacted === 0 && d.movement.activations === 0 && d.movement.churn_events === 0) {
    return (
      <EmptyState
        icon={<UserMinus />}
        title="No contacted subscribers in this period"
        description="Churn is measured only for customers who were subscribed when their run started dispatching."
      />
    );
  }
  return (
    <div className="space-y-6" data-testid="intel-churn">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatTile label="Subscribers contacted" definition={defs.cohort} value={fmtNumber(d.subscribers_contacted)}
                  hint={`of ${fmtNumber(d.contacted_customers)} customers sent to`} />
        <StatTile label="Post-campaign churn" definition={defs.churned} value={fmtNumber(d.churned_subscribers)}
                  hint={`${fmtNumber(d.churn_events)} plan churn events`} />
        <StatTile label="Churn rate" definition="Churned subscribers / subscribers contacted."
                  value={fmtPct(d.churn_rate, 2)} hint={`within ${d.window_days} days of the send`} />
        <StatTile label="Left every plan" definition={defs.customer_level} value={fmtNumber(d.customer_level_churned)} />
        <StatTile label="Net movement" definition={defs.movement}
                  value={`${d.movement.net > 0 ? "+" : ""}${fmtNumber(d.movement.net)}`}
                  hint={`${fmtNumber(d.movement.activations)} activations − ${fmtNumber(d.movement.churn_events)} churn`} />
        <StatTile label="Reactivations" definition={defs.movement} value={fmtNumber(d.movement.reactivations)} />
      </div>

      <div className="flex flex-wrap gap-2">
        {d.horizons.map((h) => (
          <Badge key={h.days} tone="neutral">
            {`Within ${h.days} day${h.days === 1 ? "" : "s"}: ${fmtNumber(h.churned)} (${fmtPct(h.churn_rate, 2)})`}
          </Badge>
        ))}
      </div>

      <section className="rounded-2xl border border-line p-4">
        <h3 className="mb-3 text-[13.5px] font-semibold text-ink">Churn by day after send</h3>
        <ColumnChart
          data={d.by_day.map((x) => ({ day: `Day ${x.day}`, churned: x.churned }))}
          xKey="day"
          series={[{ key: "churned", label: "Churned subscribers" }]}
          formatY={(v) => fmtNumber(v)}
          ariaLabel="Churned subscribers by day after send"
          height={200}
        />
        <p className="mt-2 text-[12px] text-ink-faint">{defs.by_day}</p>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChurnTable title="By product" rows={d.by_product} group="product" filters={filters} />
        <ChurnTable title="By churn type" rows={d.by_type} group="type" filters={filters} />
        <ChurnTable title="By variant" rows={d.by_variant} group="variant" filters={filters} />
        {!compact && <ChurnTable title="By message" rows={d.by_template} group="template" filters={filters} />}
        <ChurnTable title="By zone" rows={d.by_zone} group="zone" filters={filters} />
      </div>

      <p className="rounded-xl border border-line bg-surface-subtle px-4 py-3 text-[12.5px] text-ink-muted">
        Post-campaign churn is churn observed after a send and attributed by last touch. It is not proof the campaign
        caused it: only an A/B holdout comparison estimates that. {defs.dnd}
      </p>
    </div>
  );
}
