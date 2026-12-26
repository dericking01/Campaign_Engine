"use client";

import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import { api, ApiError, downloadFile } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { Alert, Button, Card, CardHeader, Input, Select, Table, TBody, TD, TH, THead, TR } from "@/components/ui";

type Row = Record<string, string | number | boolean | null>;

/** Per-campaign totals over a period, a configurable engagement window
 * for one run (recomputed on request), and CSV exports. */
export function CampaignsReportCard() {
  const { can } = useAuth();
  const [days, setDays] = useState("30");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [runId, setRunId] = useState("");
  const [window, setWindow] = useState("7");
  const [eng, setEng] = useState<Record<string, unknown> | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.campaignsReport(Number(days)).then((r) => setRows(r as Row[])).catch(() => setRows([]));
  }, [days]);

  async function loadEngagement() {
    setErr(null);
    try {
      setEng(await api.runEngagement(Number(runId), Number(window)));
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Could not compute engagement");
    }
  }

  const chat = (eng?.chat ?? {}) as Record<string, unknown>;
  const prov = (eng?.provider ?? {}) as Record<string, unknown>;
  return (
    <Card className="mb-5">
      <CardHeader title="Campaign outcomes"
        description="Gateway acceptance (not handset delivery), failures, ambiguous outcomes and suppressions per campaign." />
      {err && <Alert tone="error" className="mb-3">{err}</Alert>}
      <div className="mb-3 flex flex-wrap items-end gap-2">
        <div className="w-40">
          <Select label="Period" value={days} onChange={(e) => setDays(e.target.value)}>
            {["7", "30", "90", "365"].map((d) => <option key={d} value={d}>Last {d} days</option>)}
          </Select>
        </div>
        {can("reports:export") && (
          <Button size="sm" variant="outline" icon={<Download />}
            onClick={() => downloadFile(`/reports/campaigns/export.csv?days=${days}`, `campaigns_${days}d.csv`).catch((e) => setErr(String(e.message)))}>
            Export CSV
          </Button>
        )}
      </div>
      {rows && rows.length > 0 && (
        <Table>
          <THead><TR>{["Campaign", "Runs", "Messages", "Accepted", "Failed", "Ambiguous", "Suppressed"].map((h) => <TH key={h}>{h}</TH>)}</TR></THead>
          <TBody>{rows.map((r) => (
            <TR key={String(r.campaign_id)}>
              <TD className="font-medium">{String(r.name)}</TD>
              {["runs", "messages", "accepted", "failed", "ambiguous", "suppressed"].map((k) => <TD key={k}>{Number(r[k] ?? 0).toLocaleString()}</TD>)}
            </TR>
          ))}</TBody>
        </Table>
      )}
      <div className="mt-5 border-t border-line pt-4">
        <p className="mb-2 text-[12.5px] font-medium text-ink-muted">Engagement window for one run (chatbot and provider activity of the audience; correlation, not causation)</p>
        <div className="flex flex-wrap items-end gap-2">
          <div className="w-32"><Input label="Run ID" value={runId} onChange={(e) => setRunId(e.target.value)} /></div>
          <div className="w-32"><Input label="Window (days)" type="number" min={1} max={60} value={window} onChange={(e) => setWindow(e.target.value)} /></div>
          <Button size="sm" variant="outline" onClick={loadEngagement} disabled={!runId}>Compute</Button>
        </div>
        {eng && (
          <div className="mt-3 grid grid-cols-2 gap-3 text-[12.5px] sm:grid-cols-4">
            <div>Chat APU / HGU: <b>{String(chat.apu ?? "—")} / {String(chat.hgu ?? "—")}</b></div>
            <div>Chat engagement rate: <b>{chat.engagement_rate != null ? `${(Number(chat.engagement_rate) * 100).toFixed(2)}%` : "—"}</b></div>
            <div>Provider engaged: <b>{String(prov.engaged_count ?? "—")}</b> ({prov.engagement_rate != null ? `${(Number(prov.engagement_rate) * 100).toFixed(2)}%` : "—"})</div>
            <div>Window: {String(eng.window_days)} days</div>
          </div>
        )}
      </div>
    </Card>
  );
}
