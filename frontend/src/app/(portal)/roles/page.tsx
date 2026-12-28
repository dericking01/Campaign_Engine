"use client";

import { useState } from "react";
import { Check, KeyRound, Lock, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { ActionCatalogItem, RoleDetail } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { Alert, Badge, Button, Card, Checkbox, Dialog, EmptyState, ErrorState, Input, SkeletonRows, useConfirm, useToast } from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";
import { cn } from "@/lib/cn";

function CreateRoleDialog({
  open,
  onClose,
  actions,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  actions: ActionCatalogItem[];
  onCreated: () => void;
}) {
  const toast = useToast();
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [description, setDescription] = useState("");
  const [granted, setGranted] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!code.trim() || !label.trim()) return setError("Code and label are required.");
    setSaving(true);
    try {
      await api.createRole({ code: code.trim(), label: label.trim(), description: description.trim() || undefined, actions: Array.from(granted) });
      toast.success("Role created", label.trim());
      onCreated();
      onClose();
    } catch (err) {
      setError(errorMessage(err, "Could not create role"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      size="lg"
      title="New role"
      description="Pick a unique code and grant its starting permissions. You can change them at any time."
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" form="role-form" loading={saving} icon={<Plus />}>
            Create role
          </Button>
        </>
      }
    >
      <form id="role-form" onSubmit={submit} className="space-y-5 pb-2" noValidate>
        {error && <Alert tone="error">{error}</Alert>}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Input
            label="Code"
            required
            data-autofocus
            value={code}
            onChange={(e) => setCode(e.target.value.toUpperCase())}
            placeholder="REGIONAL_MANAGER"
            hint="Letters, numbers and underscores"
            className="font-mono"
          />
          <Input label="Label" required value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Regional Manager" />
        </div>
        <Input label="Description" value={description} onChange={(e) => setDescription(e.target.value)} />
        <fieldset>
          <legend className="mb-2 flex w-full items-center justify-between text-[13px] font-medium text-ink-muted">
            <span>Permissions</span>
            <span className="text-[12px] font-normal text-ink-faint">{granted.size} selected</span>
          </legend>
          <div className="grid grid-cols-1 gap-2.5 rounded-xl border border-line bg-surface-subtle p-3 sm:grid-cols-2">
            {actions.map((a) => (
              <Checkbox
                key={a.value}
                label={a.label}
                description={<span className="font-mono">{a.value}</span>}
                checked={granted.has(a.value)}
                onChange={() =>
                  setGranted((prev) => {
                    const next = new Set(prev);
                    if (next.has(a.value)) next.delete(a.value);
                    else next.add(a.value);
                    return next;
                  })
                }
              />
            ))}
          </div>
        </fieldset>
      </form>
    </Dialog>
  );
}

export default function RolesPage() {
  const { can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const allowed = can("user:manage");
  const roles = useResource(allowed ? () => api.roles() : null, [allowed]);
  const actions = useResource(allowed ? () => api.roleActions() : null, [allowed]);
  const [savingCell, setSavingCell] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  async function toggleCell(role: RoleDetail, action: ActionCatalogItem) {
    if (role.code === "SUPER_ADMIN") return;
    const key = `${role.code}:${action.value}`;
    const has = role.actions.includes(action.value);
    setSavingCell(key);
    try {
      await api.updateRole(role.code, { actions: has ? role.actions.filter((a) => a !== action.value) : [...role.actions, action.value] });
      toast.success(has ? "Permission revoked" : "Permission granted", `${action.label} · ${role.label}`);
      roles.reload();
    } catch (err) {
      toast.error("Could not update permission", errorMessage(err));
    } finally {
      setSavingCell(null);
    }
  }

  async function deleteRole(role: RoleDetail) {
    const ok = await confirm({
      title: `Delete the ${role.label} role?`,
      description: "The role and its permission grants are removed. The server refuses if any user still has this role.",
      confirmLabel: "Delete role",
      tone: "danger",
    });
    if (ok === null) return;
    try {
      await api.deleteRole(role.code);
      toast.success("Role deleted", role.label);
      roles.reload();
    } catch (err) {
      toast.error("Could not delete role", errorMessage(err));
    }
  }

  if (!allowed) {
    return (
      <>
        <PageHeader title="Roles & Permissions" description="Define which actions each role can perform." />
        <Card>
          <EmptyState icon={<Lock />} title="Restricted" description="Your role cannot manage roles & permissions." />
        </Card>
      </>
    );
  }

  const error = roles.error ?? actions.error;
  return (
    <>
      <PageHeader
        eyebrow="Administration"
        title="Roles & Permissions"
        description="Select a cell to grant or revoke a permission. SUPER_ADMIN always has every permission and cannot be edited, so there is always a way to fix a mistake."
        action={
          <Button icon={<Plus />} onClick={() => setCreating(true)} disabled={!actions.data}>
            New role
          </Button>
        }
      />

      <Card padded={false}>
        {error && !(roles.data && actions.data) ? (
          <ErrorState
            error={error}
            onRetry={() => {
              roles.reload();
              actions.reload();
            }}
          />
        ) : !roles.data || !actions.data ? (
          <SkeletonRows rows={8} />
        ) : (
          <div className="scrollbar-thin overflow-x-auto">
            <table className="w-full border-collapse text-left text-[13.5px]">
              <caption className="sr-only">Permission matrix: permissions by role</caption>
              <thead>
                <tr className="border-b border-line bg-surface-subtle">
                  <th
                    scope="col"
                    className="sticky left-0 z-10 min-w-[220px] bg-surface-subtle px-4 py-3 text-[11.5px] font-semibold uppercase tracking-wide text-ink-faint"
                  >
                    Permission
                  </th>
                  {roles.data.map((r) => (
                    <th key={r.code} scope="col" className="min-w-[120px] px-3 py-3 text-center align-bottom">
                      <div className="flex flex-col items-center gap-1.5">
                        <span className="text-[13px] font-semibold text-ink">{r.label}</span>
                        <span className="font-mono text-[10.5px] text-ink-faint">{r.code}</span>
                        {r.is_system ? (
                          <Badge tone="neutral">
                            <ShieldCheck className="h-3 w-3" aria-hidden="true" /> System
                          </Badge>
                        ) : (
                          <Button
                            size="xs"
                            variant="ghost"
                            icon={<Trash2 />}
                            onClick={() => deleteRole(r)}
                            aria-label={`Delete role ${r.label}`}
                            className="hover:text-danger-ink"
                          >
                            Delete
                          </Button>
                        )}
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {actions.data.map((a) => (
                  <tr key={a.value} className="group hover:bg-surface-subtle">
                    <th
                      scope="row"
                      className="sticky left-0 z-10 bg-surface px-4 py-2.5 text-left font-normal group-hover:bg-surface-subtle"
                    >
                      <span className="block text-[13px] font-medium text-ink">{a.label}</span>
                      <span className="block font-mono text-[11px] text-ink-faint">{a.value}</span>
                    </th>
                    {roles.data!.map((r) => {
                      const granted = r.actions.includes(a.value);
                      const key = `${r.code}:${a.value}`;
                      const locked = r.code === "SUPER_ADMIN";
                      return (
                        <td key={r.code} className="px-3 py-2.5 text-center">
                          <button
                            type="button"
                            onClick={() => toggleCell(r, a)}
                            disabled={locked || savingCell === key}
                            aria-pressed={granted}
                            aria-label={`${a.label} for ${r.label}`}
                            title={locked ? "SUPER_ADMIN always has every permission" : granted ? "Granted: select to revoke" : "Not granted: select to grant"}
                            className={cn(
                              "focus-ring mx-auto flex h-7 w-7 items-center justify-center rounded-lg border transition-colors",
                              granted
                                ? "border-accent bg-accent text-accent-fg"
                                : "border-line-strong bg-surface text-transparent hover:border-accent/50 hover:text-ink-faint",
                              locked ? "cursor-not-allowed opacity-60" : "cursor-pointer",
                              savingCell === key && "animate-pulse"
                            )}
                          >
                            <Check className="h-4 w-4" strokeWidth={2.5} aria-hidden="true" />
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {roles.data && actions.data && (
        <p className="mt-3 flex items-center gap-1.5 text-[12.5px] text-ink-faint">
          <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
          {roles.data.length} roles · {actions.data.length} permissions. Changes apply on the user&apos;s next request.
        </p>
      )}

      {creating && actions.data && (
        <CreateRoleDialog open onClose={() => setCreating(false)} actions={actions.data} onCreated={roles.reload} />
      )}
    </>
  );
}
