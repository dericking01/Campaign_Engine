"use client";

import { useState } from "react";
import { Calculator, Download } from "lucide-react";
import { api, downloadFile } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { Button, Card, CardHeader, DataTable, EmptyState, ErrorState, Input, Select, StatTile, useToast, type Column } from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtNumber, fmtPct } from "@/lib/format";

type Row = Record<string, string | number | boolean | null>;

const NUM_COLS: [string, string][] = [
  ["runs", "Runs"],
  ["messages", "Messages"],
  ["accepted", "Accepted"],
  ["failed", "Failed"],
  ["ambiguous", "Ambiguous"],
  ["suppressed", "Suppressed"],
];

const num = (v: unknown): number | null => (v === null || v === undefined || v === "" ? null : Number(v));

/** Per-campaign outcomes over a period, a configurable engagement window
 * for one run (recomputed on request), and CSV export. */
export function CampaignsReportCard() {
  const { can } = useAuth();
  const toast = useToast();
  const [days, setDays] = useState("30");
  const rows = useResource(() => api.campaignsReport(Number(days)) as Promise<Row[]>, [days]);
  const [runId, setRunId] = useState("");
  const [windowDays, setWindowDays] = useState("7");
  const [eng, setEng] = useState<Record<string, unknown> | null>(null);
  const [computing, setComputing] = useState(false);
  const [exporting, setExporting] = useState(false);

  async function loadEngagement() {
    setComputing(true);
    try {
      setEng(await api.runEngagement(Number(runId), Number(windowDays)));
    } catch (e) {
      toast.error("Could not compute engagement", errorMessage(e));
    } finally {
      setComputing(false);
    }
  }

  async function onExport() {
    setExporting(true);
    try {
      await downloadFile(`/reports/campaigns/export.csv?days=${days}`, `campaigns_${days}d.csv`);
      toast.success("Export started", `campaigns_${days}d.csv`);
    } catch (e) {
      toast.error("Export failed", errorMessage(e));
    } finally {
      setExporting(false);
    }
  }

  const columns: Column<Row>[] = [
    {
      id: "name",
      header: "Campaign",
      accessor: (r) => String(r.name ?? ""),
      cell: (r) => <span className="font-medium text-ink">{String(r.name ?? "—")}</span>,
      hideable: false,
    },
    ...NUM_COLS.map(([k, label]) => ({
      id: k,
      header: label,
      align: "right" as const,
      searchable: false,
      accessor: (r: Row) => num(r[k]),
      cell: (r: Row) => fmtNumber(num(r[k])),
    })),
  ];

  const chat = (eng?.chat ?? {}) as Record<string, unknown>;
  const prov = (eng?.provider ?? {}) as Record<string, unknown>;

  return (
    <Card className="mb-6" padded={false}>
      <div className="p-5 pb-0 sm:p-6 sm:pb-0">
        <CardHeader
          title="Campaign outcomes"
          description="Gateway acceptance (not handset delivery), failures, ambiguous outcomes and suppressions per campaign."
          action={
            <>
              <Select size="sm" aria-label="Period" value={days} onChange={(e) => setDays(e.target.value)} wrapperClassName="w-40">
                {["7", "30", "90", "365"].map((d) => (
                  <option key={d} value={d}>
                    Last {d} days
                  </option>
                ))}
              </Select>
              {can("reports:export") && (
                <Button size="sm" variant="outline" icon={<Download />} loading={exporting} onClick={onExport}>
                  Export CSV
                </Button>
              )}
            </>
          }
        />
      </div>
      {rows.error && !rows.data ? (
        <ErrorState compact error={rows.error} onRetry={rows.reload} />
      ) : (
        <DataTable
          id="report-campaign-outcomes"
          data={rows.data}
          loading={rows.loading}
          columns={columns}
          rowKey={(r) => String(r.campaign_id)}
          searchPlaceholder="Search campaigns…"
          initialSort={{ id: "messages", desc: true }}
          pageSize={10}
          empty={<EmptyState compact title="No campaign activity in this period" />}
        />
      )}

      <div className="border-t border-line p-5 sm:p-6">
        <p className="text-[13.5px] font-semibold text-ink">Engagement window for one run</p>
        <p className="mt-0.5 text-[12.5px] text-ink-muted">
          Chatbot and provider activity of the run&apos;s audience within the window. Correlation, not causation.
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <Input size="sm" wrapperClassName="w-32" label="Run ID" inputMode="numeric" value={runId} onChange={(e) => setRunId(e.target.value)} />
          <Input
            size="sm"
            wrapperClassName="w-36"
            label="Window (days)"
            type="number"
            min={1}
            max={60}
            value={windowDays}
            onChange={(e) => setWindowDays(e.target.value)}
          />
          <Button size="sm" variant="outline" icon={<Calculator />} loading={computing} onClick={loadEngagement} disabled={!runId}>
            Compute
          </Button>
        </div>
        {eng && (
          <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatTile size="sm" label="Chat APU / HGU" value={`${fmtNumber(num(chat.apu))} / ${fmtNumber(num(chat.hgu))}`} />
            <StatTile size="sm" label="Chat engagement rate" value={fmtPct(num(chat.engagement_rate), 2)} />
            <StatTile
              size="sm"
              label="Provider engaged"
              value={fmtNumber(num(prov.engaged_count))}
              hint={`${fmtPct(num(prov.engagement_rate), 2)} of audience`}
            />
            <StatTile size="sm" label="Window" value={`${String(eng.window_days ?? windowDays)} days`} />
          </div>
        )}
      </div>
    </Card>
  );
}
