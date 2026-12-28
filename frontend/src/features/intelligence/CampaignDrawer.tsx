"use client";

import { ExternalLink } from "lucide-react";
import Link from "next/link";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { fmtDate, fmtDuration, fmtNumber, fmtPct, fmtTzs, humanize } from "@/lib/format";
import { Badge, Drawer, ErrorState, Skeleton, SkeletonTiles, Table, TBody, TD, TH, THead, TR } from "@/components/ui";
import type { IntelBreakdownRow, IntelFilters } from "@/types";
import { ColumnChart } from "@/components/charts/ColumnChart";
import { MetaBar, MetricGrid, SendDefinitions, num } from "./shared";
import { ChurnView } from "./ChurnView";

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[11.5px] font-medium uppercase tracking-wide text-ink-faint">{label}</dt>
      <dd className="mt-0.5 text-[13px] text-ink">{children}</dd>
    </div>
  );
}

function Section({ title, children, open = false }: { title: string; children: React.ReactNode; open?: boolean }) {
  return (
    <details open={open} className="group rounded-2xl border border-line">
      <summary className="focus-ring flex cursor-pointer list-none items-center justify-between rounded-2xl px-4 py-3 text-[13.5px] font-semibold text-ink hover:bg-surface-subtle">
        {title}
        <span aria-hidden="true" className="text-ink-faint transition group-open:rotate-90">›</span>
      </summary>
      <div className="space-y-4 border-t border-line p-4">{children}</div>
    </details>
  );
}

const BREAKDOWN_FIELDS: { key: string; label: string; fmt: (v: number | null) => string }[] = [
  { key: "contacted", label: "Contacted", fmt: (v) => fmtNumber(v) },
  { key: "activations", label: "New subs", fmt: (v) => fmtNumber(v) },
  { key: "conversion_rate", label: "Conversion", fmt: (v) => fmtPct(v, 2) },
  { key: "engaged", label: "Engaged", fmt: (v) => fmtNumber(v) },
  { key: "revenue_tzs", label: "Revenue", fmt: (v) => fmtTzs(v) },
  { key: "opt_outs", label: "Churned", fmt: (v) => fmtNumber(v) },
];

function rowLabel(r: IntelBreakdownRow): string {
  return String(r.label ?? r.zone ?? r.variant_key ?? r.key ?? "—");
}

function Breakdown({ title, rows, empty }: { title: string; rows: IntelBreakdownRow[]; empty: string }) {
  const fields = BREAKDOWN_FIELDS.filter((f) => rows.some((r) => f.key in r));
  return (
    <section>
      <h3 className="mb-2 text-[13.5px] font-semibold text-ink">{title}</h3>
      {rows.length === 0 ? (
        <p className="rounded-xl border border-line bg-surface-subtle px-4 py-3 text-[13px] text-ink-muted">{empty}</p>
      ) : (
        <div className="rounded-xl border border-line">
          <Table>
            <THead>
              <TR>
                <TH>{title.replace(/^By /, "")}</TH>
                {fields.map((f) => (
                  <TH key={f.key} className="text-right">
                    {f.label}
                  </TH>
                ))}
              </TR>
            </THead>
            <TBody>
              {rows.map((r, i) => (
                <TR key={i}>
                  <TD className="font-medium">{rowLabel(r)}</TD>
                  {fields.map((f) => (
                    <TD key={f.key} className="text-right">
                      {f.fmt(num(r[f.key]))}
                    </TD>
                  ))}
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
      )}
    </section>
  );
}

/** Per-campaign drill-down: metrics, runs with exclusion breakdown, zones, variants, trend. */
export function CampaignDrawer({
  campaignId,
  filters,
  onClose,
}: {
  campaignId: number | null;
  filters: IntelFilters;
  onClose: () => void;
}) {
  const key = JSON.stringify(filters);
  const r = useResource(campaignId != null ? () => api.intelCampaign(campaignId, filters) : null, [campaignId, key]);
  const d = r.data;
  return (
    <Drawer
      open={campaignId != null}
      onClose={onClose}
      width="xl"
      title={d?.campaign.name ?? (campaignId != null ? `Campaign #${campaignId}` : "")}
      description={
        d ? (
          <span className="flex flex-wrap items-center gap-1.5">
            {d.campaign.campaign_type && <Badge tone="neutral">{d.campaign.campaign_type}</Badge>}
            {d.campaign.intent && <Badge tone="info">{humanize(d.campaign.intent)}</Badge>}
          </span>
        ) : undefined
      }
      headerAction={
        campaignId != null ? (
          <Link
            href="/campaigns"
            className="focus-ring hidden items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[12.5px] font-medium text-ink-muted hover:bg-surface-sunken hover:text-ink sm:inline-flex"
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" /> Campaigns
          </Link>
        ) : undefined
      }
      data-testid="intel-campaign-drawer"
    >
      {r.error && !d ? (
        <ErrorState error={r.error} moduleName="Campaign drill-down" onRetry={r.reload} />
      ) : !d ? (
        <div className="space-y-4">
          <SkeletonTiles count={4} />
          <Skeleton className="h-48 w-full" />
        </div>
      ) : (
        <div className="space-y-6">
          <MetaBar meta={d.meta} />
          <dl className="grid grid-cols-2 gap-4 rounded-2xl border border-line p-4 md:grid-cols-4" data-testid="intel-campaign-facts">
            <Fact label="Goal">{humanize(d.campaign.intent)}{d.campaign.description ? ` · ${d.campaign.description}` : ""}</Fact>
            <Fact label="Audience">
              {d.campaign.base_name ?? "—"}
              {d.campaign.subscriber_policy ? ` · ${humanize(d.campaign.subscriber_policy)}` : ""}
            </Fact>
            <Fact label="Products">{d.campaign.product_codes.join(", ") || "—"}</Fact>
            <Fact label="Channels">{d.campaign.channels.join(", ") || "—"}</Fact>
          </dl>

          <section>
            <h3 className="mb-2 text-[13.5px] font-semibold text-ink">Message</h3>
            {d.campaign.messages.length === 0 ? (
              <p className="text-[13px] text-ink-muted">No message text recorded.</p>
            ) : (
              <div className="space-y-2">
                {d.campaign.messages.map((m, i) => (
                  <div key={i} className="rounded-xl border border-line bg-surface-subtle px-4 py-3">
                    <div className="mb-1 flex flex-wrap gap-1.5">
                      {m.variant_key && <Badge tone={m.is_control ? "neutral" : "info"}>{m.variant_key}{m.is_control ? " (control)" : ""}</Badge>}
                      {m.channel && <Badge tone="neutral">{m.channel}</Badge>}
                      {m.template && <Badge tone="neutral">{m.template}</Badge>}
                    </div>
                    <p className="whitespace-pre-wrap text-[13px] text-ink">{m.body ?? <span className="text-ink-faint">No body (holdout or channel without text)</span>}</p>
                  </div>
                ))}
              </div>
            )}
          </section>

          {d.executive.length > 0 && (
            <MetricGrid metrics={d.executive.filter((m) => m.key !== "active_campaigns" && m.key !== "frequency_excluded")} />
          )}

          <section className="rounded-2xl border border-line p-4">
            <h3 className="mb-3 text-[13.5px] font-semibold text-ink">Subscriber movement</h3>
            <ColumnChart
              data={d.trend.map((p) => ({ date: p.date, activations: num(p.activations), churn: num(p.churn) }))}
              xKey="date"
              series={[
                { key: "activations", label: "New subscriptions" },
                { key: "churn", label: "Post-campaign churn" },
              ]}
              formatX={(x) => fmtDate(x).slice(0, 6)}
              formatY={(v) => fmtNumber(v)}
              ariaLabel="Attributed new subscriptions and churn by day"
              height={200}
            />
          </section>

          <Section title="Subscription & churn">
            <ChurnView data={d.churn} compact />
          </Section>

          <Section title="Dispatch & technical">
          {d.metrics.length > 0 && <MetricGrid metrics={d.metrics.filter((m) => ["runs", "eligible", "contacted", "messages_sent", "accepted_rate", "suppressed", "frequency_excluded"].includes(m.key))} />}
          <SendDefinitions />
          <section>
            <h3 className="mb-2 text-[13.5px] font-semibold text-ink">Runs</h3>
            {d.runs.length === 0 ? (
              <p className="rounded-xl border border-line bg-surface-subtle px-4 py-3 text-[13px] text-ink-muted">No runs in this period.</p>
            ) : (
              <div className="rounded-xl border border-line">
                <Table>
                  <THead>
                    <TR>
                      <TH>Run</TH>
                      <TH>Date</TH>
                      <TH>Status</TH>
                      <TH className="text-right">Contacted</TH>
                      <TH className="text-right">Accepted</TH>
                      <TH>Exclusions</TH>
                      <TH className="text-right">Duration</TH>
                      <TH className="text-right">Actual TPS</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {d.runs.map((run) => {
                      const excl = Object.entries(run.exclusion_breakdown ?? {}).filter(([, v]) => v > 0);
                      return (
                        <TR key={run.run_id}>
                          <TD>
                            <Link href={`/runs?run=${run.run_id}`} className="focus-ring rounded font-medium text-accent-ink hover:underline">
                              #{run.run_id}
                            </Link>
                          </TD>
                          <TD className="whitespace-nowrap text-ink-muted">{fmtDate(run.run_date)}</TD>
                          <TD>
                            <Badge>{run.status}</Badge>
                          </TD>
                          <TD className="text-right">{fmtNumber(num(run.contacted))}</TD>
                          <TD className="text-right">{fmtPct(num(run.accepted_rate))}</TD>
                          <TD>
                            {excl.length === 0 ? (
                              <span className="text-ink-faint">none</span>
                            ) : (
                              <div className="flex max-w-[280px] flex-wrap gap-1">
                                {excl.map(([k, v]) => (
                                  <Badge key={k} tone={k === "FREQUENCY_CAP" ? "warning" : "neutral"}>
                                    {`${humanize(k)} ${fmtNumber(v)}`}
                                  </Badge>
                                ))}
                              </div>
                            )}
                          </TD>
                          <TD className="text-right">{fmtDuration(run.duration_s)}</TD>
                          <TD className="text-right">{run.actual_tps == null ? "—" : fmtNumber(run.actual_tps, 1)}</TD>
                        </TR>
                      );
                    })}
                  </TBody>
                </Table>
              </div>
            )}
          </section>

          </Section>

          <Section title="Messages, variants & zones">
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <Breakdown title="By zone" rows={d.by_zone} empty="No zone breakdown available." />
              <Breakdown title="By variant" rows={d.by_variant} empty="Single-variant campaign or no variant data." />
            </div>
          </Section>
        </div>
      )}
    </Drawer>
  );
}
