"use client";

import { useState } from "react";
import Link from "next/link";
import { ShieldCheck, ShieldOff, UploadCloud } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { PageHeader } from "@/components/PageHeader";
import {
  Badge,
  Button,
  Card,
  Checkbox,
  DataTable,
  EmptyState,
  ErrorState,
  StatTile,
  useConfirm,
  useToast,
  type Column,
} from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtNumber } from "@/lib/format";

interface DndListItem {
  id: number;
  name: string;
  version: number;
  is_active: boolean;
  record_count: number;
}

export default function DndPage() {
  const { can } = useAuth();
  const confirm = useConfirm();
  const toast = useToast();
  const lists = useResource(() => api.dndLists() as Promise<DndListItem[]>, []);
  const [replace, setReplace] = useState(true);
  const [busyId, setBusyId] = useState<number | null>(null);

  async function toggle(l: DndListItem) {
    const action = l.is_active ? "deactivate" : "activate";
    const reason = await confirm(
      action === "deactivate"
        ? {
            title: `Deactivate ${l.name} v${l.version}?`,
            description: `Its ${fmtNumber(l.record_count)} customers stop being protected by this list and become contactable again (unless another active list covers them).`,
            confirmLabel: "Deactivate list",
            tone: "danger",
            reason: { label: "Reason (required, audited)", required: true },
          }
        : {
            title: `Activate ${l.name} v${l.version}?`,
            description: replace
              ? `Its ${fmtNumber(l.record_count)} customers become do-not-disturb immediately, and other active versions of "${l.name}" are deactivated.`
              : `Its ${fmtNumber(l.record_count)} customers become do-not-disturb immediately. Other active versions stay active.`,
            confirmLabel: "Activate list",
            reason: { label: "Reason (required, audited)", required: true },
          }
    );
    if (reason === null) return;
    setBusyId(l.id);
    try {
      await api.toggleDndList(l.id, action, reason.trim(), replace);
      toast.success(`${l.name} v${l.version} ${action}d`);
      lists.reload();
    } catch (err) {
      toast.error(`Could not ${action} the list`, errorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  const data = lists.data ?? [];
  const active = data.filter((l) => l.is_active);
  const protectedRecords = active.reduce((s, l) => s + l.record_count, 0);

  const columns: Column<DndListItem>[] = [
    { id: "name", header: "Name", accessor: (l) => l.name, cell: (l) => <span className="font-medium">{l.name}</span>, hideable: false },
    { id: "version", header: "Version", accessor: (l) => l.version, cell: (l) => <span className="text-ink-muted">v{l.version}</span> },
    { id: "records", header: "Records", accessor: (l) => l.record_count, align: "right", cell: (l) => fmtNumber(l.record_count) },
    {
      id: "status",
      header: "Status",
      accessor: (l) => (l.is_active ? "Active" : "Inactive"),
      cell: (l) => (
        <Badge tone={l.is_active ? "success" : "neutral"} dot>
          {l.is_active ? "Active" : "Inactive"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      menuLabel: "Actions",
      hideable: false,
      align: "right",
      cell: (l) =>
        can("dnd:manage") ? (
          <Button
            size="sm"
            variant={l.is_active ? "danger" : "outline"}
            loading={busyId === l.id}
            onClick={() => toggle(l)}
          >
            {l.is_active ? "Deactivate" : "Activate"}
          </Button>
        ) : null,
    },
  ];

  return (
    <>
      <PageHeader
        title="DND"
        description={`Do-not-disturb lists, versioned and auditable. "On DND" is the union of all active lists. To add one, import a DND file from Data Imports with import kind DND.`}
        action={
          <Link
            href="/imports"
            className="focus-ring inline-flex h-10 items-center gap-2 rounded-lg border border-line-strong bg-surface px-4 text-[14px] font-medium text-ink shadow-soft hover:bg-surface-subtle"
          >
            <UploadCloud className="h-4 w-4" aria-hidden="true" /> Import a DND file
          </Link>
        }
      />

      {lists.data && (
        <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-3">
          <StatTile label="Active lists" value={fmtNumber(active.length)} icon={<ShieldCheck />} tone="accent" />
          <StatTile label="Records on active lists" value={fmtNumber(protectedRecords)} hint="Sum across active lists; a number may appear on more than one." icon={<ShieldOff />} />
          <StatTile label="List versions" value={fmtNumber(data.length)} />
        </div>
      )}

      <Card padded={false}>
        {lists.error && !lists.data ? (
          <ErrorState error={lists.error} onRetry={lists.reload} />
        ) : (
          <DataTable
            id="dnd-lists"
            data={lists.data}
            loading={lists.loading}
            columns={columns}
            rowKey={(l) => l.id}
            searchPlaceholder="Search lists…"
            initialSort={{ id: "name", desc: false }}
            filters={[
              {
                id: "status",
                label: "Status",
                options: [
                  { value: "Active", label: "Active" },
                  { value: "Inactive", label: "Inactive" },
                ],
              },
            ]}
            toolbar={
              can("dnd:manage") ? (
                <Checkbox
                  label="Activating replaces other active versions of the same list"
                  checked={replace}
                  onChange={(e) => setReplace(e.target.checked)}
                />
              ) : undefined
            }
            empty={
              <EmptyState
                icon={<ShieldOff />}
                title="No DND lists yet"
                description={`Import one from Data Imports with import kind "DND".`}
              />
            }
          />
        )}
      </Card>
    </>
  );
}
