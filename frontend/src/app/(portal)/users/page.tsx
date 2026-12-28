"use client";

import { useMemo, useState } from "react";
import { KeyRound, Pencil, Plus, ShieldCheck, ShieldOff, Trash2, UserCog, Users } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { RoleDetail, UserAccount } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import {
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  DataTable,
  Drawer,
  EmptyState,
  ErrorState,
  Input,
  Select,
  StatTile,
  type Column,
  useConfirm,
  useToast,
} from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDateTime, relativeTime } from "@/lib/format";

const PHONE_RE = /^255[0-9]{9}$/;

type FormState = { email: string; phone: string; full_name: string; role: string; is_active: boolean };

function UserDrawer({
  open,
  onClose,
  user,
  roles,
  isSelf,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  user: UserAccount | null;
  roles: RoleDetail[];
  isSelf: boolean;
  onSaved: () => void;
}) {
  const toast = useToast();
  const editing = !!user;
  const [f, setF] = useState<FormState>(() =>
    user
      ? { email: user.email, phone: user.phone ?? "", full_name: user.full_name ?? "", role: user.role, is_active: user.is_active }
      : { email: "", phone: "", full_name: "", role: roles.find((r) => r.code === "VIEWER")?.code ?? roles[0]?.code ?? "VIEWER", is_active: true }
  );
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!editing && !f.email.trim()) return setError("Email is required.");
    if ((!editing || f.phone.trim()) && !PHONE_RE.test(f.phone.trim())) return setError("Phone must be in 255XXXXXXXXX format.");
    setSaving(true);
    try {
      if (editing && user) {
        await api.updateUser(user.id, {
          role: f.role,
          full_name: f.full_name.trim(),
          phone: f.phone.trim() || undefined,
          is_active: f.is_active,
        });
        toast.success("User updated", user.email);
      } else {
        await api.createUser({ email: f.email.trim(), phone: f.phone.trim(), role: f.role, full_name: f.full_name.trim() || undefined });
        toast.success("User created", "Their login details were sent by SMS.");
      }
      onSaved();
      onClose();
    } catch (err) {
      setError(errorMessage(err, editing ? "Could not update user" : "Could not create user"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width="sm"
      title={editing ? "Edit user" : "Add user"}
      description={editing ? user?.email : "A temporary password is generated and sent by SMS with the portal link."}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button type="submit" form="user-form" loading={saving} icon={editing ? undefined : <Plus />}>
            {editing ? "Save changes" : "Create user"}
          </Button>
        </>
      }
    >
      <form id="user-form" onSubmit={submit} className="space-y-4" noValidate>
        {error && <Alert tone="error">{error}</Alert>}
        <Input
          label="Email"
          type="email"
          value={f.email}
          disabled={editing}
          required={!editing}
          onChange={(e) => setF({ ...f, email: e.target.value })}
          data-autofocus={!editing || undefined}
        />
        <Input label="Full name" value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} />
        <Input
          label="Phone number"
          value={f.phone}
          required={!editing}
          placeholder="255XXXXXXXXX"
          hint="Used for the welcome SMS, login codes and password resets."
          onChange={(e) => setF({ ...f, phone: e.target.value })}
        />
        <Select
          label="Role"
          value={f.role}
          disabled={isSelf}
          hint={isSelf ? "You cannot change your own role." : "See Roles & Permissions for what each role can do."}
          onChange={(e) => setF({ ...f, role: e.target.value })}
        >
          {roles.map((r) => (
            <option key={r.code} value={r.code}>
              {r.label}
            </option>
          ))}
        </Select>
        {editing && (
          <Checkbox
            label="Active"
            description={isSelf ? "You cannot deactivate your own account." : "Inactive users cannot sign in."}
            checked={f.is_active}
            disabled={isSelf}
            onChange={(e) => setF({ ...f, is_active: e.target.checked })}
          />
        )}
      </form>
    </Drawer>
  );
}

export default function ManageUsersPage() {
  const { user: currentUser, can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const allowed = can("user:manage");
  const users = useResource(allowed ? () => api.users() : null, [allowed]);
  const roles = useResource(allowed ? () => api.roles() : null, [allowed]);
  const [drawer, setDrawer] = useState<{ user: UserAccount | null } | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const roleLabel = useMemo(() => {
    const m = new Map((roles.data ?? []).map((r) => [r.code, r.label]));
    return (code: string) => m.get(code) ?? code.replace(/_/g, " ");
  }, [roles.data]);

  async function resetPassword(u: UserAccount) {
    const ok = await confirm({
      title: `Reset password for ${u.email}?`,
      description: `A new temporary password is sent by SMS to ${u.phone}. Their current password stops working immediately.`,
      confirmLabel: "Send new password",
    });
    if (ok === null) return;
    setBusyId(u.id);
    try {
      await api.resetUserPassword(u.id);
      toast.success("Temporary password sent", `Sent by SMS to ${u.email}.`);
      users.reload();
    } catch (err) {
      toast.error("Could not reset password", errorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  async function remove(u: UserAccount) {
    const ok = await confirm({
      title: `Remove ${u.email}?`,
      description: "The account is deleted and can no longer sign in. This cannot be undone.",
      confirmLabel: "Remove user",
      tone: "danger",
    });
    if (ok === null) return;
    setBusyId(u.id);
    try {
      await api.deleteUser(u.id);
      toast.success("User removed", u.email);
      users.reload();
    } catch (err) {
      toast.error("Could not remove user", errorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  const columns: Column<UserAccount>[] = [
    {
      id: "email",
      header: "User",
      accessor: (u) => `${u.full_name ?? ""} ${u.email}`,
      cell: (u) => (
        <div className="min-w-0">
          <p className="truncate font-medium text-ink">
            {u.full_name || u.email}
            {u.id === currentUser?.id && <span className="ml-2 text-[11.5px] font-normal text-ink-faint">(you)</span>}
          </p>
          {u.full_name && <p className="truncate text-[12.5px] text-ink-faint">{u.email}</p>}
        </div>
      ),
      hideable: false,
    },
    { id: "phone", header: "Phone", accessor: (u) => u.phone ?? "", cell: (u) => <span className="font-mono text-[12.5px] text-ink-muted">{u.phone ?? "—"}</span> },
    { id: "role", header: "Role", accessor: (u) => u.role, cell: (u) => <Badge tone="brand">{roleLabel(u.role)}</Badge> },
    {
      id: "2fa",
      header: "2FA",
      accessor: (u) => (u.two_factor_enabled ? "On" : "Off"),
      cell: (u) =>
        u.two_factor_enabled ? (
          <Badge tone="success">
            <ShieldCheck className="h-3 w-3" aria-hidden="true" /> On
          </Badge>
        ) : (
          <Badge tone="neutral">
            <ShieldOff className="h-3 w-3" aria-hidden="true" /> Off
          </Badge>
        ),
    },
    {
      id: "status",
      header: "Status",
      accessor: (u) => (u.is_active ? "Active" : "Inactive"),
      cell: (u) => (
        <Badge tone={u.is_active ? "success" : "neutral"} dot>
          {u.is_active ? "Active" : "Inactive"}
        </Badge>
      ),
    },
    {
      id: "last_login",
      header: "Last login",
      accessor: (u) => u.last_login_at ?? "",
      cell: (u) =>
        u.last_login_at ? (
          <span className="whitespace-nowrap text-ink-muted" title={fmtDateTime(u.last_login_at)}>
            {relativeTime(u.last_login_at)}
          </span>
        ) : (
          <span className="text-ink-faint">Never</span>
        ),
    },
    {
      id: "client",
      header: "Browser / IP",
      defaultHidden: true,
      accessor: (u) => `${u.last_login_browser ?? ""} ${u.last_login_ip ?? ""}`,
      cell: (u) =>
        u.last_login_browser || u.last_login_ip ? (
          <span className="text-[12.5px] text-ink-faint">
            {u.last_login_browser ?? "Unknown"}
            {u.last_login_ip && <span className="font-mono"> · {u.last_login_ip}</span>}
          </span>
        ) : (
          "—"
        ),
    },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      menuLabel: "Actions",
      hideable: false,
      align: "right",
      cell: (u) => (
        <div className="flex justify-end gap-1">
          <Button
            size="sm"
            variant="ghost"
            icon={<KeyRound />}
            loading={busyId === u.id}
            disabled={!u.phone}
            title={u.phone ? "Send a new temporary password by SMS" : "No phone on file"}
            onClick={() => resetPassword(u)}
          >
            Reset
          </Button>
          <Button size="sm" variant="ghost" icon={<Pencil />} onClick={() => setDrawer({ user: u })} aria-label={`Edit ${u.email}`}>
            Edit
          </Button>
          {u.id !== currentUser?.id && (
            <Button size="icon-sm" variant="ghost" onClick={() => remove(u)} aria-label={`Remove ${u.email}`} className="hover:text-danger-ink">
              <Trash2 className="h-4 w-4" />
            </Button>
          )}
        </div>
      ),
    },
  ];

  if (!allowed) {
    return (
      <>
        <PageHeader title="Users" description="Create, edit and deactivate portal accounts." />
        <Card>
          <EmptyState icon={<Users />} title="Restricted" description="Your role cannot manage user accounts." />
        </Card>
      </>
    );
  }

  const list = users.data ?? [];
  return (
    <>
      <PageHeader
        eyebrow="Administration"
        title="Users"
        description="Portal accounts and their roles. See Roles & Permissions to define what each role can do."
        action={
          <Button icon={<Plus />} onClick={() => setDrawer({ user: null })} disabled={!roles.data}>
            Add user
          </Button>
        }
      />

      {users.data && (
        <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <StatTile label="Accounts" value={list.length.toLocaleString()} icon={<UserCog />} />
          <StatTile label="Active" value={list.filter((u) => u.is_active).length.toLocaleString()} tone="success" />
          <StatTile label="Two-factor on" value={list.filter((u) => u.two_factor_enabled).length.toLocaleString()} icon={<ShieldCheck />} />
          <StatTile label="Never signed in" value={list.filter((u) => !u.last_login_at).length.toLocaleString()} />
        </div>
      )}

      <Card padded={false}>
        {users.error && !users.data ? (
          <ErrorState error={users.error} onRetry={users.reload} />
        ) : (
          <DataTable
            id="users"
            data={users.data}
            loading={users.loading}
            columns={columns}
            rowKey={(u) => u.id}
            searchPlaceholder="Search users…"
            initialSort={{ id: "email", desc: false }}
            filters={[
              { id: "role", label: "Role", options: (roles.data ?? []).map((r) => ({ value: r.code, label: r.label })) },
              {
                id: "status",
                label: "Status",
                options: [
                  { value: "Active", label: "Active" },
                  { value: "Inactive", label: "Inactive" },
                ],
              },
            ]}
            empty={<EmptyState icon={<Users />} title="No users yet" description="Add the first operator account." />}
            caption="Portal users"
          />
        )}
      </Card>

      {drawer && roles.data && (
        <UserDrawer
          key={drawer.user?.id ?? "new"}
          open
          onClose={() => setDrawer(null)}
          user={drawer.user}
          roles={roles.data}
          isSelf={drawer.user?.id === currentUser?.id}
          onSaved={users.reload}
        />
      )}
    </>
  );
}
