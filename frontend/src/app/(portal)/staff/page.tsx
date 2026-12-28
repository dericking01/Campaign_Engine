"use client";

import { useState } from "react";
import { Pencil, Plus, Trash2, Users } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { StaffContact } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import {
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  DataTable,
  Dialog,
  EmptyState,
  ErrorState,
  Input,
  type Column,
  useConfirm,
  useToast,
} from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";

function StaffDialog({ contact, onClose, onSaved }: { contact: StaffContact | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const editing = !!contact;
  const [name, setName] = useState(contact?.name ?? "");
  const [msisdn, setMsisdn] = useState(contact?.msisdn ?? "");
  const [active, setActive] = useState(contact?.is_active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!name.trim() || !msisdn.trim()) return setError("Name and MSISDN are required.");
    setSaving(true);
    try {
      if (contact) {
        await api.updateStaff(contact.id, { name: name.trim(), msisdn: msisdn.trim(), is_active: active });
        toast.success("Staff contact updated", name.trim());
      } else {
        await api.createStaff(name.trim(), msisdn.trim());
        toast.success("Staff contact added", name.trim());
      }
      onSaved();
      onClose();
    } catch (err) {
      setError(errorMessage(err, editing ? "Could not update staff contact" : "Could not add staff contact"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open
      onClose={onClose}
      size="sm"
      title={editing ? "Edit staff contact" : "Add staff contact"}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" form="staff-form" loading={saving}>
            {editing ? "Save changes" : "Add contact"}
          </Button>
        </>
      }
    >
      <form id="staff-form" onSubmit={submit} className="space-y-4 pb-2" noValidate>
        {error && <Alert tone="error">{error}</Alert>}
        <Input label="Name" required data-autofocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Jane Mwakasege" />
        <Input label="MSISDN" required value={msisdn} onChange={(e) => setMsisdn(e.target.value)} placeholder="255712345678" className="font-mono" />
        {editing && (
          <Checkbox
            label="Active"
            description="Only active contacts receive staff copies."
            checked={active}
            onChange={(e) => setActive(e.target.checked)}
          />
        )}
      </form>
    </Dialog>
  );
}

export default function StaffPage() {
  const { can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const allowed = can("staff:manage");
  const staff = useResource(allowed ? () => api.staff() : null, [allowed]);
  const [dialog, setDialog] = useState<{ contact: StaffContact | null } | null>(null);

  async function remove(s: StaffContact) {
    const ok = await confirm({
      title: `Remove ${s.name}?`,
      description: "They stop receiving staff copies of campaign messages. You can add them again later.",
      confirmLabel: "Remove contact",
      tone: "danger",
    });
    if (ok === null) return;
    try {
      await api.deleteStaff(s.id);
      toast.success("Staff contact removed", s.name);
      staff.reload();
    } catch (err) {
      toast.error("Could not remove staff contact", errorMessage(err));
    }
  }

  const columns: Column<StaffContact>[] = [
    { id: "name", header: "Name", accessor: (s) => s.name, cell: (s) => <span className="font-medium">{s.name}</span>, hideable: false },
    { id: "msisdn", header: "MSISDN", accessor: (s) => s.msisdn, cell: (s) => <span className="font-mono text-[12.5px] text-ink-muted">{s.msisdn}</span> },
    {
      id: "status",
      header: "Status",
      accessor: (s) => (s.is_active ? "Active" : "Inactive"),
      cell: (s) => (
        <Badge tone={s.is_active ? "success" : "neutral"} dot>
          {s.is_active ? "Active" : "Inactive"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      menuLabel: "Actions",
      hideable: false,
      align: "right",
      cell: (s) => (
        <div className="flex justify-end gap-1">
          <Button size="sm" variant="ghost" icon={<Pencil />} onClick={() => setDialog({ contact: s })} aria-label={`Edit ${s.name}`}>
            Edit
          </Button>
          <Button size="icon-sm" variant="ghost" onClick={() => remove(s)} aria-label={`Remove ${s.name}`} className="hover:text-danger-ink">
            <Trash2 className="h-4 w-4" />
          </Button>
        </div>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        eyebrow="Administration"
        title="Staff Directory"
        description="Internal staff MSISDNs. When a campaign has “include staff notifications” enabled, every active contact here receives every message that campaign sends, for compliance."
        action={
          allowed ? (
            <Button icon={<Plus />} onClick={() => setDialog({ contact: null })}>
              Add staff contact
            </Button>
          ) : undefined
        }
      />
      <Card padded={false}>
        {!allowed ? (
          <EmptyState icon={<Users />} title="Restricted" description="Your role cannot manage the staff directory." />
        ) : staff.error && !staff.data ? (
          <ErrorState error={staff.error} onRetry={staff.reload} />
        ) : (
          <DataTable
            id="staff"
            data={staff.data}
            loading={staff.loading}
            columns={columns}
            rowKey={(s) => s.id}
            searchPlaceholder="Search staff…"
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
            empty={
              <EmptyState
                icon={<Users />}
                title="No staff contacts yet"
                description="Add staff MSISDNs so they can be included on any campaign's dispatch for compliance."
              />
            }
            caption="Staff contacts"
          />
        )}
      </Card>
      {dialog && <StaffDialog contact={dialog.contact} onClose={() => setDialog(null)} onSaved={staff.reload} />}
    </>
  );
}
