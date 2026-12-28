"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { FileText, Plus } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { MessageTemplate } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, SkeletonTiles, StatTile } from "@/components/ui";
import type { Column } from "@/components/ui";
import { useResource } from "@/lib/hooks";
import { fmtDateTime, fmtNumber, humanize, relativeTime } from "@/lib/format";
import { TemplateEditor } from "@/features/templates/TemplateEditor";
import { CHANNELS, LANGUAGE_LABEL, STATUSES } from "@/features/templates/constants";

const filterSelect =
  "h-9 rounded-lg border border-line-strong bg-surface px-2.5 text-[13px] text-ink focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20";

export default function TemplatesPage() {
  const { can } = useAuth();
  const router = useRouter();
  const [status, setStatus] = useState("");
  const [channel, setChannel] = useState("");
  const [language, setLanguage] = useState("");
  const [editor, setEditor] = useState<{ open: boolean; id: number | null }>({ open: false, id: null });

  const list = useResource(() => api.templates({ status, channel, language }), [status, channel, language]);

  // Command palette "New message template" -> /templates?new=1
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("new") === "1") {
      if (can("campaign:create")) setEditor({ open: true, id: null });
      router.replace("/templates");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const counts = useMemo(() => {
    const rows = list.data ?? [];
    return {
      total: rows.length,
      approved: rows.filter((t) => t.status === "APPROVED").length,
      draft: rows.filter((t) => t.status === "DRAFT").length,
      multi: rows.filter((t) => t.current_version.analysis.segments > 1).length,
    };
  }, [list.data]);

  const columns: Column<MessageTemplate>[] = [
    {
      id: "name",
      header: "Template",
      accessor: (t) => `${t.name} ${t.category ?? ""} ${t.product_code ?? ""}`,
      cell: (t) => (
        <div className="min-w-0">
          <p className="truncate font-medium text-ink">{t.name}</p>
          <p className="mt-0.5 max-w-[420px] truncate text-[12px] text-ink-faint">{t.current_version.body}</p>
        </div>
      ),
      hideable: false,
    },
    { id: "channel", header: "Channel", accessor: (t) => t.channel, cell: (t) => <Badge tone="neutral">{t.channel}</Badge> },
    { id: "language", header: "Language", accessor: (t) => LANGUAGE_LABEL[t.language] ?? t.language },
    { id: "category", header: "Category", accessor: (t) => t.category ?? "", cell: (t) => t.category ?? "—", defaultHidden: true },
    { id: "type", header: "Campaign type", accessor: (t) => t.campaign_type ?? "", cell: (t) => (t.campaign_type ? humanize(t.campaign_type) : "Any"), defaultHidden: true },
    { id: "status", header: "Status", accessor: (t) => t.status, cell: (t) => <Badge dot>{t.status}</Badge> },
    { id: "version", header: "Version", accessor: (t) => t.current_version.version, cell: (t) => `v${t.current_version.version}`, align: "right" },
    {
      id: "segments",
      header: "Segments",
      accessor: (t) => t.current_version.analysis.segments,
      cell: (t) => (
        <span className="inline-flex items-center gap-1.5">
          <span className={t.current_version.analysis.segments > 1 ? "font-semibold text-warning-ink" : "text-ink"}>
            {t.current_version.analysis.segments}
          </span>
          <span className="text-[11.5px] text-ink-faint">{t.current_version.analysis.encoding === "UCS2" ? "UCS-2" : "GSM-7"}</span>
        </span>
      ),
      align: "right",
    },
    { id: "usage", header: "Used by", accessor: (t) => t.usage_count, cell: (t) => fmtNumber(t.usage_count), align: "right" },
    {
      id: "updated",
      header: "Updated",
      accessor: (t) => t.updated_at,
      cell: (t) => (
        <span className="text-ink-muted" title={fmtDateTime(t.updated_at)}>
          {relativeTime(t.updated_at)}
        </span>
      ),
    },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      menuLabel: "Actions",
      hideable: false,
      align: "right",
      cell: (t) => (
        <Button size="xs" variant="ghost" onClick={() => setEditor({ open: true, id: t.id })} aria-label={`Open ${t.name}`}>
          Open
        </Button>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        eyebrow="Campaigns"
        title="Message templates"
        description="Reusable, versioned message content with variables and fallbacks. Campaign variants bind an approved template version."
        action={
          can("campaign:create") ? (
            <Button icon={<Plus />} onClick={() => setEditor({ open: true, id: null })}>
              New template
            </Button>
          ) : undefined
        }
      />

      {list.error && !list.data ? (
        <Card>
          <ErrorState error={list.error} moduleName="Template library" onRetry={list.reload} />
        </Card>
      ) : (
        <>
          {!list.data ? (
            <SkeletonTiles count={4} className="mb-5" />
          ) : (
            <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
              <StatTile label="Templates (filtered)" value={fmtNumber(counts.total)} />
              <StatTile label="Approved" value={fmtNumber(counts.approved)} tone="success" />
              <StatTile label="Drafts awaiting approval" value={fmtNumber(counts.draft)} tone={counts.draft ? "warning" : "default"} />
              <StatTile label="Multi-segment" value={fmtNumber(counts.multi)} hint="More than one SMS segment per send" />
            </div>
          )}

          <Card padded={false} className="overflow-hidden">
            <DataTable
              id="templates"
              data={list.data}
              loading={list.loading}
              columns={columns}
              rowKey={(t) => t.id}
              onRowClick={(t) => setEditor({ open: true, id: t.id })}
              initialSort={{ id: "updated", desc: true }}
              searchPlaceholder="Search templates…"
              toolbarStart={
                <>
                  <label>
                    <span className="sr-only">Status</span>
                    <select className={filterSelect} value={status} onChange={(e) => setStatus(e.target.value)}>
                      <option value="">All statuses</option>
                      {STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {humanize(s)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span className="sr-only">Channel</span>
                    <select className={filterSelect} value={channel} onChange={(e) => setChannel(e.target.value)}>
                      <option value="">All channels</option>
                      {CHANNELS.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span className="sr-only">Language</span>
                    <select className={filterSelect} value={language} onChange={(e) => setLanguage(e.target.value)}>
                      <option value="">All languages</option>
                      <option value="sw">Swahili</option>
                      <option value="en">English</option>
                    </select>
                  </label>
                </>
              }
              empty={
                <EmptyState
                  icon={<FileText />}
                  title={status || channel || language ? "No templates match these filters" : "No templates yet"}
                  description="Templates hold reusable message content with {{variables}} and fallbacks."
                />
              }
            />
          </Card>
        </>
      )}

      <TemplateEditor
        open={editor.open}
        templateId={editor.id}
        onClose={() => setEditor({ open: false, id: null })}
        onChanged={(t) => {
          list.reload();
          if (t) setEditor((e) => (e.open ? { open: true, id: t.id } : e));
        }}
      />
    </>
  );
}
