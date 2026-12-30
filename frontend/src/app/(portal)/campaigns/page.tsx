"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Megaphone, Plus } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { useResource } from "@/lib/hooks";
import { fmtDateTime, humanize } from "@/lib/format";
import { CampaignDetailPanel } from "@/features/campaigns/CampaignDetailPanel";
import { CampaignForm } from "@/features/campaigns/CampaignForm";
import { useBreadcrumbs } from "@/components/shell/Breadcrumbs";
import type { CampaignDetail, CampaignSummary } from "@/types";
import { CAMPAIGN_TYPES } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Button, Card, Checkbox, DataTable, EmptyState, ErrorState, StatTile, type Column } from "@/components/ui";

function approvalTone(s?: string): "success" | "danger" | "warning" {
  return s === "APPROVED" ? "success" : s === "REJECTED" ? "danger" : "warning";
}

export default function CampaignsPage() {
  const { can } = useAuth();
  const router = useRouter();
  const campaigns = useResource(() => api.campaigns(), []);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<CampaignDetail | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const detailRef = useRef<HTMLDivElement>(null);

  // Command palette "New campaign" -> /campaigns?new=1
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("new") === "1" && can("campaign:create")) {
      setEditing(null);
      setFormOpen(true);
      router.replace("/campaigns");
    }
    const sel = params.get("campaign");
    if (sel) setSelectedId(Number(sel));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const all = campaigns.data;
  const selected = all?.find((c) => c.id === selectedId) ?? null;
  useBreadcrumbs(selected ? [{ label: selected.name }] : []);

  const visible = useMemo(() => (all ?? []).filter((c) => showArchived || !c.archived_at), [all, showArchived]);
  const counts = useMemo(() => {
    const live = (all ?? []).filter((c) => !c.archived_at);
    return {
      total: live.length,
      approved: live.filter((c) => c.approval_status === "APPROVED").length,
      pending: live.filter((c) => c.approval_status === "PENDING_APPROVAL" || !c.approval_status).length,
      automated: live.filter((c) => c.automation_enabled).length,
    };
  }, [all]);

  function select(c: CampaignSummary) {
    setSelectedId((id) => (id === c.id ? null : c.id));
    requestAnimationFrame(() => detailRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }

  const columns: Column<CampaignSummary>[] = [
    { id: "id", header: "ID", accessor: (c) => c.id, defaultHidden: true, cell: (c) => <span className="text-ink-faint">#{c.id}</span> },
    {
      id: "name",
      header: "Name",
      accessor: (c) => c.name,
      hideable: false,
      cell: (c) => <span className="font-medium text-ink">{c.name}</span>,
    },
    {
      id: "type",
      header: "Type",
      accessor: (c) => c.campaign_type ?? "GENERAL",
      cell: (c) => <span className="text-ink-muted">{c.campaign_type === "AB" ? "A/B" : humanize(c.campaign_type ?? "GENERAL")}</span>,
    },
    { id: "intent", header: "Intent", accessor: (c) => c.intent ?? "", defaultHidden: true, cell: (c) => <span className="text-ink-muted">{humanize(c.intent)}</span> },
    { id: "channels", header: "Channels", accessor: (c) => c.channels.join(", "), cell: (c) => <span className="text-ink-muted">{c.channels.join(", ")}</span> },
    { id: "status", header: "Status", accessor: (c) => (c.archived_at ? "ARCHIVED" : c.status), cell: (c) => <Badge dot>{c.archived_at ? "ARCHIVED" : c.status}</Badge> },
    {
      id: "approval",
      header: "Approval",
      accessor: (c) => c.approval_status ?? "",
      cell: (c) => (
        <span className="flex flex-wrap items-center gap-1">
          <Badge tone={approvalTone(c.approval_status)}>{c.approval_status ?? "—"}</Badge>
          {c.automation_enabled && <Badge tone="brand">AUTO</Badge>}
        </span>
      ),
    },
    { id: "priority", header: "Priority", accessor: (c) => c.priority, align: "right" },
    {
      id: "created",
      header: "Created",
      accessor: (c) => c.created_at ?? "",
      cell: (c) => <span className="whitespace-nowrap text-ink-muted">{fmtDateTime(c.created_at)}</span>,
    },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      menuLabel: "Actions",
      hideable: false,
      align: "right",
      cell: (c) => (
        <Button size="sm" variant={selectedId === c.id ? "subtle" : "ghost"} onClick={() => select(c)} aria-expanded={selectedId === c.id}>
          {selectedId === c.id ? "Hide" : "View"}
        </Button>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        eyebrow="Campaigns"
        title="Campaign workspace"
        description="Create, configure, approve and schedule campaigns. Strategy, variants and audience previews live in each campaign's detail."
        action={
          can("campaign:create") ? (
            <Button
              icon={<Plus />}
              onClick={() => {
                setEditing(null);
                setFormOpen(true);
              }}
            >
              New Campaign
            </Button>
          ) : undefined
        }
      />

      {all && (
        <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <StatTile label="Active campaigns" value={counts.total} size="sm" />
          <StatTile label="Approved" value={counts.approved} tone="success" size="sm" />
          <StatTile label="Awaiting approval" value={counts.pending} tone={counts.pending ? "warning" : "default"} size="sm" />
          <StatTile label="Automation authorised" value={counts.automated} tone="accent" size="sm" />
        </div>
      )}

      <Card padded={false} className="overflow-hidden">
        {campaigns.error && !all ? (
          <ErrorState error={campaigns.error} title="Could not load campaigns" onRetry={campaigns.reload} />
        ) : (
          <DataTable
            id="campaigns"
            data={visible}
            loading={campaigns.loading && !all}
            columns={columns}
            rowKey={(c) => c.id}
            initialSort={{ id: "id", desc: true }}
            pageSize={50}
            searchPlaceholder="Search campaigns…"
            caption="Campaigns"
            rowClassName={(c) => (selectedId === c.id ? "bg-accent-soft/50 hover:bg-accent-soft/60" : undefined)}
            filters={[
              {
                id: "approval",
                label: "Approval",
                options: [
                  { value: "APPROVED", label: "Approved" },
                  { value: "PENDING_APPROVAL", label: "Pending approval" },
                  { value: "REJECTED", label: "Rejected" },
                ],
              },
              { id: "type", label: "Type", options: CAMPAIGN_TYPES.map((t) => ({ value: t, label: t === "AB" ? "A/B" : humanize(t) })) },
            ]}
            toolbar={<Checkbox label="Show archived" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />}
            empty={
              <EmptyState
                icon={<Megaphone />}
                title={all && all.length > 0 ? "Only archived campaigns" : "No campaigns yet"}
                description={
                  all && all.length > 0
                    ? "Tick “Show archived” to see them."
                    : "Use the button at the top of the page to configure a campaign's base, exclusions, quotas and content."
                }
              />
            }
          />
        )}
      </Card>

      <div ref={detailRef} className="scroll-mt-20">
        {selectedId != null && (
          <CampaignDetailPanel
            key={selectedId}
            campaignId={selectedId}
            onClose={() => setSelectedId(null)}
            onEdit={(c) => {
              setEditing(c);
              setFormOpen(true);
            }}
            onChanged={(selectId) => {
              campaigns.reload();
              if (selectId) setSelectedId(selectId);
            }}
          />
        )}
      </div>

      <CampaignForm
        open={formOpen}
        editing={editing}
        onClose={() => setFormOpen(false)}
        onSaved={(saved) => {
          setFormOpen(false);
          campaigns.reload();
          setSelectedId(null);
          requestAnimationFrame(() => setSelectedId(saved.id));
        }}
      />
    </>
  );
}
