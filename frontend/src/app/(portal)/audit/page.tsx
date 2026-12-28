"use client";

import { useMemo, useState } from "react";
import { History } from "lucide-react";
import { api } from "@/services/api";
import type { AuditLogEntry } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, type Column } from "@/components/ui";
import { useResource } from "@/lib/hooks";
import { fmtDateTime, relativeTime } from "@/lib/format";

function stringify(v: unknown): string {
  if (v === null || v === undefined) return "∅";
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

/** Key-by-key old → new rendering; keys whose value didn't change are hidden. */
function ChangeDiff({ oldValue, newValue }: { oldValue: Record<string, unknown> | null; newValue: Record<string, unknown> | null }) {
  const keys = Array.from(new Set([...Object.keys(oldValue ?? {}), ...Object.keys(newValue ?? {})]));
  const changed = keys.filter((k) => stringify(oldValue?.[k]) !== stringify(newValue?.[k]));
  if (changed.length === 0) return <span className="text-ink-faint">No field changes</span>;
  return (
    <dl className="space-y-1 font-mono text-[11.5px] leading-relaxed">
      {changed.map((k) => (
        <div key={k} className="flex flex-wrap items-baseline gap-x-1.5">
          <dt className="text-ink-faint">{k}:</dt>
          <dd className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
            {oldValue && k in oldValue && (
              <span className="break-all rounded bg-danger-soft px-1 text-danger-ink line-through decoration-danger/40">
                {stringify(oldValue[k])}
              </span>
            )}
            {oldValue && k in oldValue && newValue && k in newValue && <span className="text-ink-faint" aria-label="changed to">→</span>}
            {newValue && k in newValue && (
              <span className="break-all rounded bg-success-soft px-1 text-success-ink">{stringify(newValue[k])}</span>
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export default function AuditPage() {
  const logs = useResource(() => api.auditLogs(), []);
  const [expanded, setExpanded] = useState<number | null>(null);

  const options = useMemo(() => {
    const rows = logs.data ?? [];
    const uniq = (xs: string[]) => Array.from(new Set(xs)).sort().map((v) => ({ value: v, label: v }));
    return { actions: uniq(rows.map((r) => r.action)), entities: uniq(rows.map((r) => r.entity_type)) };
  }, [logs.data]);

  const columns: Column<AuditLogEntry>[] = [
    {
      id: "when",
      header: "When",
      accessor: (l) => l.created_at,
      searchable: false,
      cell: (l) => (
        <span className="whitespace-nowrap" title={relativeTime(l.created_at)}>
          <span className="block text-ink">{fmtDateTime(l.created_at, { seconds: true })}</span>
          <span className="block text-[11.5px] text-ink-faint">{relativeTime(l.created_at)}</span>
        </span>
      ),
    },
    { id: "action", header: "Action", accessor: (l) => l.action, cell: (l) => <span className="font-medium text-ink">{l.action}</span> },
    {
      id: "entity",
      header: "Entity",
      accessor: (l) => l.entity_type,
      cell: (l) => (
        <Badge tone="neutral">
          {l.entity_type}
          {l.entity_id ? ` #${l.entity_id}` : ""}
        </Badge>
      ),
    },
    { id: "actor", header: "Actor", accessor: (l) => (l.actor_id != null ? `user #${l.actor_id}` : "system"), cell: (l) => <span className="text-ink-muted">{l.actor_id != null ? `User #${l.actor_id}` : "System"}</span> },
    {
      id: "change",
      header: "Change",
      accessor: (l) => `${l.old_value ? JSON.stringify(l.old_value) : ""} ${l.new_value ? JSON.stringify(l.new_value) : ""}`,
      sortable: false,
      className: "max-w-xl",
      cell: (l) =>
        !l.old_value && !l.new_value ? (
          <span className="text-ink-faint">—</span>
        ) : (
          <Button size="xs" variant="ghost" aria-expanded={expanded === l.id} onClick={() => setExpanded(expanded === l.id ? null : l.id)}>
            {expanded === l.id ? "Hide change" : "Show change"}
          </Button>
        ),
    },
  ];

  return (
    <>
      <PageHeader
        title="Audit Log"
        description="Who did what, when: import approvals, campaign start, pause and stop, approvals and configuration changes."
      />
      <Card padded={false}>
        {logs.error && !logs.data ? (
          <ErrorState error={logs.error} onRetry={logs.reload} />
        ) : (
          <DataTable
            id="audit"
            data={logs.data}
            loading={logs.loading}
            columns={columns}
            rowKey={(l) => l.id}
            searchPlaceholder="Search actions, entities, values…"
            initialSort={{ id: "when", desc: true }}
            pageSize={50}
            filters={[
              { id: "action", label: "Action", options: options.actions },
              { id: "entity", label: "Entity", options: options.entities },
            ]}
            renderExpanded={(l) =>
              expanded === l.id ? <ChangeDiff oldValue={l.old_value} newValue={l.new_value} /> : null
            }
            empty={<EmptyState icon={<History />} title="No audit events yet" />}
          />
        )}
      </Card>
    </>
  );
}
