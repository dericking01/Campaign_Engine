"use client";

import { useCallback, useEffect, useState } from "react";
import { ShieldOff } from "lucide-react";
import { api, ApiError } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { PageHeader } from "@/components/PageHeader";
import { Alert, Badge, Button, Card, Checkbox, EmptyState, Input, Table, TBody, TD, TH, THead, TR } from "@/components/ui";

interface DndListItem {
  id: number;
  name: string;
  version: number;
  is_active: boolean;
  record_count: number;
}

export default function DndPage() {
  const { can } = useAuth();
  const [lists, setLists] = useState<DndListItem[] | null>(null);
  const [reason, setReason] = useState("");
  const [replace, setReplace] = useState(true);
  const [msg, setMsg] = useState<{ text: string; tone: "success" | "error" } | null>(null);

  const refresh = useCallback(() => {
    api.dndLists().then((data) => setLists(data as DndListItem[])).catch(() => setLists([]));
  }, []);
  useEffect(() => { refresh(); }, [refresh]);

  async function toggle(l: DndListItem) {
    const action = l.is_active ? "deactivate" : "activate";
    if (action === "deactivate" && !window.confirm(`Deactivate ${l.name} v${l.version}? Its ${l.record_count} customers become contactable again.`)) return;
    try {
      await api.toggleDndList(l.id, action, reason, replace);
      setMsg({ text: `${l.name} v${l.version} ${action}d.`, tone: "success" });
      refresh();
    } catch (err) {
      setMsg({ text: err instanceof ApiError ? err.message : "Request failed", tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="DND"
        description={`Do-not-disturb lists, versioned and auditable. "On DND" is the union of all active lists. Import a new DND file from Data Imports (choose kind DND) to add one.`}
      />
      {msg && <Alert tone={msg.tone} className="mb-4">{msg.text}</Alert>}
      {can("dnd:manage") && (
        <Card className="mb-4">
          <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-2">
            <Input label="Reason for activation / deactivation (required, audited)" value={reason} onChange={(e) => setReason(e.target.value)} />
            <Checkbox label="Activating a version replaces the other active versions of the same list" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
          </div>
        </Card>
      )}
      <Card padded={false}>
        {!lists ? (
          <div className="p-6 text-[13.5px] text-ink-muted">Loading...</div>
        ) : lists.length === 0 ? (
          <EmptyState
            icon={<ShieldOff />}
            title="No DND lists yet"
            description={`Import one from Data Imports with import kind "DND".`}
          />
        ) : (
          <Table>
            <THead>
              <TR>
                <TH>Name</TH>
                <TH>Version</TH>
                <TH>Records</TH>
                <TH>Status</TH>
                <TH />
              </TR>
            </THead>
            <TBody>
              {lists.map((l) => (
                <TR key={l.id}>
                  <TD className="font-medium">{l.name}</TD>
                  <TD className="text-ink-muted">v{l.version}</TD>
                  <TD>{l.record_count.toLocaleString()}</TD>
                  <TD>
                    <Badge tone={l.is_active ? "success" : "neutral"}>
                      {l.is_active ? "Active" : "Inactive"}
                    </Badge>
                  </TD>
                  <TD>
                    {can("dnd:manage") && (
                      <Button size="sm" variant={l.is_active ? "danger" : "outline"} onClick={() => toggle(l)}>
                        {l.is_active ? "Deactivate" : "Activate"}
                      </Button>
                    )}
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
      </Card>
    </>
  );
}
