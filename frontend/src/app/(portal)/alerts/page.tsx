"use client";

import { useMemo, useState } from "react";
import { AlertTriangle, BellRing, CheckCircle2, ChevronDown, ChevronRight, RefreshCw, Siren } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDateTime, relativeTime } from "@/lib/format";
import { cn } from "@/lib/cn";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, Segmented, StatTile, useToast, type Column } from "@/components/ui";
import type { AlertItem } from "@/types";
import { ALERT_LABELS, alertLabel } from "@/features/alerts/labels";

function DetailView({ a }: { a: AlertItem }) {
  const detail = a.detail;
  return (
    <div className="space-y-3 text-[13px]">
      {ALERT_LABELS[a.alert_key]?.description && <p className="text-ink-muted">{ALERT_LABELS[a.alert_key].description}</p>}
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2 lg:grid-cols-4">
        {(
          [
            ["Alert key", <span key="k" className="font-mono">{a.alert_key}</span>],
            ["Last seen", fmtDateTime(a.last_seen_at)],
            ["Notified", fmtDateTime(a.notified_at)],
            ["Recovery notified", fmtDateTime(a.recovery_notified_at)],
          ] as [string, React.ReactNode][]
        ).map(([k, v]) => (
          <div key={k}>
            <dt className="text-[11.5px] text-ink-faint">{k}</dt>
            <dd className="text-ink">{v}</dd>
          </div>
        ))}
      </dl>
      {detail != null && detail !== "" && (
        <pre className="scrollbar-thin max-h-64 overflow-auto rounded-lg border border-line bg-surface-sunken p-3 font-mono text-[12px] leading-relaxed text-ink-muted">
          {typeof detail === "string" ? detail : JSON.stringify(detail, null, 2)}
        </pre>
      )}
    </div>
  );
}

export default function AlertsPage() {
  const { can } = useAuth();
  const toast = useToast();
  const [scope, setScope] = useState<"open" | "all">("open");
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [evaluating, setEvaluating] = useState(false);
  const r = useResource(() => api.alerts(scope === "all", 500), [scope], { intervalMs: 30_000 });
  const alerts = r.data;

  const open = alerts?.filter((a) => !a.resolved_at) ?? [];
  const critical = open.filter((a) => a.severity === "CRITICAL").length;

  const toggle = (id: number) =>
    setExpanded((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  const keys = useMemo(() => Array.from(new Set((alerts ?? []).map((a) => a.alert_key))).sort(), [alerts]);

  const columns = useMemo<Column<AlertItem>[]>(
    () => [
      {
        id: "expand",
        header: <span className="sr-only">Details</span>,
        menuLabel: "Details",
        hideable: false,
        cell: (a) => (
          <button
            type="button"
            onClick={() => toggle(a.id)}
            aria-expanded={expanded.has(a.id)}
            aria-label={`${expanded.has(a.id) ? "Hide" : "Show"} details for ${alertLabel(a.alert_key)}`}
            className="focus-ring flex h-7 w-7 items-center justify-center rounded-md text-ink-faint hover:bg-surface-sunken hover:text-ink"
          >
            {expanded.has(a.id) ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          </button>
        ),
        className: "w-10",
      },
      {
        id: "severity",
        header: "Severity",
        accessor: (a) => a.severity,
        cell: (a) => (
          <Badge tone={a.severity === "CRITICAL" ? "danger" : "warning"} dot>
            {a.severity}
          </Badge>
        ),
      },
      {
        id: "alert_key",
        header: "Alert",
        accessor: (a) => `${alertLabel(a.alert_key)} ${a.alert_key}`,
        hideable: false,
        cell: (a) => (
          <div className="min-w-[220px]">
            <p className="font-medium text-ink">{alertLabel(a.alert_key)}</p>
            <p className="text-[12.5px] text-ink-muted">{a.summary}</p>
          </div>
        ),
      },
      {
        id: "first_seen_at",
        header: "First seen",
        accessor: (a) => a.first_seen_at,
        cell: (a) => (
          <span className="whitespace-nowrap text-ink-muted" title={fmtDateTime(a.first_seen_at, { seconds: true })}>
            {relativeTime(a.first_seen_at)}
          </span>
        ),
      },
      {
        id: "last_seen_at",
        header: "Last seen",
        accessor: (a) => a.last_seen_at,
        cell: (a) => <span className="whitespace-nowrap text-ink-muted">{fmtDateTime(a.last_seen_at)}</span>,
      },
      {
        id: "state",
        header: "State",
        accessor: (a) => (a.resolved_at ? "RESOLVED" : "OPEN"),
        cell: (a) =>
          a.resolved_at ? (
            <Badge tone="success" title={`Resolved ${fmtDateTime(a.resolved_at)}`}>
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" /> Resolved
            </Badge>
          ) : (
            <Badge tone="danger">
              <AlertTriangle className="h-3 w-3" aria-hidden="true" /> Open
            </Badge>
          ),
      },
    ],
    [expanded]
  );

  async function evaluate() {
    setEvaluating(true);
    try {
      await api.evaluateAlerts();
      toast.success("Alert rules re-evaluated");
      r.reload();
    } catch (e) {
      toast.error("Could not evaluate alerts", errorMessage(e));
    } finally {
      setEvaluating(false);
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="Monitoring"
        title="Alerts"
        description="Operational and data-integrity alerts raised by the engine's monitors. Open alerts clear automatically once the condition recovers."
        meta={<span>Refreshes every 30 s</span>}
        action={
          <>
            <Button variant="outline" size="sm" icon={<RefreshCw />} onClick={r.reload} loading={r.loading && !!alerts}>
              Refresh
            </Button>
            {can("system:configure") && (
              <Button size="sm" icon={<Siren />} onClick={evaluate} loading={evaluating}>
                Re-evaluate now
              </Button>
            )}
          </>
        }
      />

      {r.error && !alerts ? (
        <Card>
          <ErrorState error={r.error} moduleName="Alerts" onRetry={r.reload} />
        </Card>
      ) : (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatTile label="Open alerts" value={alerts ? open.length : "—"} tone={open.length ? "warning" : "success"} />
            <StatTile label="Critical" value={alerts ? critical : "—"} tone={critical ? "danger" : "default"} />
            <StatTile label="Warnings" value={alerts ? open.length - critical : "—"} />
            <StatTile
              label="Most recent"
              size="sm"
              value={alerts?.length ? relativeTime([...alerts].sort((a, b) => b.last_seen_at.localeCompare(a.last_seen_at))[0].last_seen_at) : "—"}
            />
          </div>
          {r.error && alerts && (
            <p className="text-[12.5px] text-danger-ink">Last refresh failed: {errorMessage(r.error)}. Showing the previous result.</p>
          )}
          <Card padded={false}>
            <DataTable
              id="alerts"
              data={alerts}
              loading={r.loading}
              columns={columns}
              rowKey={(a) => a.id}
              searchPlaceholder="Search alerts…"
              initialSort={{ id: "first_seen_at", desc: true }}
              toolbarStart={
                <Segmented
                  size="sm"
                  aria-label="Alert scope"
                  value={scope}
                  onChange={setScope}
                  options={[
                    { value: "open", label: "Open" },
                    { value: "all", label: "All incl. resolved" },
                  ]}
                />
              }
              filters={[
                {
                  id: "severity",
                  label: "Severity",
                  options: [
                    { value: "CRITICAL", label: "Critical" },
                    { value: "WARNING", label: "Warning" },
                  ],
                },
                {
                  id: "key",
                  label: "Alert",
                  options: keys.map((k) => ({ value: k, label: alertLabel(k) })),
                  predicate: (a, v) => a.alert_key === v,
                },
              ]}
              rowClassName={(a) => cn(a.resolved_at && "text-ink-muted")}
              renderExpanded={(a) => (expanded.has(a.id) ? <DetailView a={a} /> : null)}
              empty={
                <EmptyState
                  icon={<BellRing />}
                  title={scope === "open" ? "No open alerts" : "No alerts recorded"}
                  description={scope === "open" ? "All monitored conditions are healthy." : undefined}
                />
              }
              caption="Alerts"
            />
          </Card>
        </div>
      )}
    </>
  );
}
