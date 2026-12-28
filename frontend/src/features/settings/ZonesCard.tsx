"use client";

import { useEffect, useState } from "react";
import { MapPin, Plus, Sprout } from "lucide-react";
import { api } from "@/services/api";
import type { CampaignBaseSummary, ZoneCandidates, ZoneConfig } from "@/types";
import { Badge, Button, Card, CardHeader, DataTable, EmptyState, ErrorState, Input, Select, useConfirm, useToast } from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";

/** Zones: list, add, activate/deactivate, and seed from a base's
 * territories. The server refuses to deactivate a zone that an unfinished
 * run allocates to and never renames a territory. */
export function ZonesCard({ canConfigure }: { canConfigure: boolean }) {
  const toast = useToast();
  const confirm = useConfirm();
  const zones = useResource<ZoneConfig[]>(() => api.zones(), []);
  const bases = useResource<CampaignBaseSummary[]>(
    canConfigure ? () => api.bases() as Promise<CampaignBaseSummary[]> : null,
    [canConfigure]
  );
  const [newCode, setNewCode] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [baseId, setBaseId] = useState("");
  const [candidates, setCandidates] = useState<ZoneCandidates | null>(null);

  useEffect(() => {
    setCandidates(null);
    if (!baseId) return;
    api
      .zoneCandidates(Number(baseId))
      .then(setCandidates)
      .catch((err) => toast.error("Could not read the base's zones", errorMessage(err)));
  }, [baseId, toast]);

  async function run(name: string, action: () => Promise<string>, failTitle: string) {
    setBusy(name);
    try {
      toast.success(await action());
      zones.reload();
    } catch (err) {
      toast.error(failTitle, errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  const onAdd = () =>
    run(
      "add",
      async () => {
        const z = await api.createZone({ code: newCode.trim(), label: newLabel.trim() });
        setNewCode("");
        setNewLabel("");
        return `Zone ${z.code} added`;
      },
      "Could not add zone"
    );

  async function onToggle(z: ZoneConfig) {
    if (z.is_active) {
      const ok = await confirm({
        title: `Deactivate zone ${z.code}?`,
        description:
          "New campaigns can no longer allocate to this zone. The server refuses if an unfinished run still allocates to it.",
        confirmLabel: "Deactivate zone",
        tone: "danger",
      });
      if (ok === null) return;
    }
    run(
      `toggle-${z.id}`,
      async () => {
        await api.updateZone(z.id, { is_active: !z.is_active });
        return `Zone ${z.code} ${z.is_active ? "deactivated" : "activated"}`;
      },
      `Could not update zone ${z.code}`
    );
  }

  const missing = candidates?.zones.filter((z) => !z.configured) ?? [];

  async function onSeed() {
    const ok = await confirm({
      title: `Add ${missing.length} zone${missing.length === 1 ? "" : "s"} from this base?`,
      description: `Creates: ${missing.map((z) => z.territory).join(", ")}. Territories that are not usable as a code are skipped.`,
      confirmLabel: "Add zones",
    });
    if (ok === null) return;
    run(
      "seed",
      async () => {
        const r = await api.seedZonesFromBase(Number(baseId));
        setCandidates(await api.zoneCandidates(Number(baseId)));
        const skipped = r.skipped.length ? ` Skipped: ${r.skipped.map((s) => s.territory).join(", ")}.` : "";
        return r.created.length ? `Added ${r.created.join(", ")}.${skipped}` : `Nothing to add.${skipped}`;
      },
      "Could not seed zones"
    );
  }

  return (
    <Card padded={false}>
      <div className="p-5 pb-0 sm:p-6 sm:pb-0">
        <CardHeader
          icon={<MapPin />}
          title="Zones"
          description="Zone codes match a base's territory values exactly. A zone used by an unfinished run cannot be deactivated."
        />
      </div>
      <div className="border-t border-line">
        {zones.error && !zones.data ? (
          <ErrorState error={zones.error} onRetry={zones.reload} compact />
        ) : (
          <DataTable<ZoneConfig>
            id="zones"
            data={zones.data}
            loading={zones.loading}
            rowKey={(z) => z.id}
            dense
            pageSize={10}
            searchPlaceholder="Search zones…"
            empty={<EmptyState icon={<MapPin />} title="No zones configured yet" description="Add one below or seed from a base." compact />}
            columns={[
              { id: "code", header: "Code", accessor: (z) => z.code, cell: (z) => <span className="font-mono text-[12.5px] font-medium">{z.code}</span> },
              { id: "label", header: "Label", accessor: (z) => z.label, cell: (z) => <span className="text-ink-muted">{z.label}</span> },
              {
                id: "status",
                header: "Status",
                accessor: (z) => (z.is_active ? "Active" : "Inactive"),
                cell: (z) => <Badge tone={z.is_active ? "success" : "neutral"}>{z.is_active ? "Active" : "Inactive"}</Badge>,
              },
              ...(canConfigure
                ? [
                    {
                      id: "actions",
                      header: <span className="sr-only">Actions</span>,
                      menuLabel: "Actions",
                      hideable: false,
                      align: "right" as const,
                      cell: (z: ZoneConfig) => (
                        <Button size="xs" variant={z.is_active ? "ghost" : "outline"} loading={busy === `toggle-${z.id}`} onClick={() => onToggle(z)}>
                          {z.is_active ? "Deactivate" : "Activate"}
                        </Button>
                      ),
                    },
                  ]
                : []),
            ]}
          />
        )}
      </div>
      {canConfigure && (
        <div className="space-y-5 border-t border-line p-5 sm:p-6">
          <form
            className="flex flex-col gap-3 sm:flex-row sm:items-end"
            onSubmit={(e) => {
              e.preventDefault();
              if (newCode.trim() && newLabel.trim()) onAdd();
            }}
          >
            <Input label="New zone code" size="sm" value={newCode} onChange={(e) => setNewCode(e.target.value)} placeholder="e.g. NORTHERN" />
            <Input label="Label" size="sm" value={newLabel} onChange={(e) => setNewLabel(e.target.value)} />
            <Button type="submit" size="sm" icon={<Plus />} loading={busy === "add"} disabled={!newCode.trim() || !newLabel.trim()} className="sm:mb-0">
              Add
            </Button>
          </form>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <Select label="Seed from base" size="sm" value={baseId} onChange={(e) => setBaseId(e.target.value)}>
              <option value="">Select a base</option>
              {(bases.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
            <Button size="sm" icon={<Sprout />} variant="secondary" onClick={onSeed} loading={busy === "seed"} disabled={!baseId || missing.length === 0}>
              {missing.length ? `Add ${missing.length} missing` : "All configured"}
            </Button>
          </div>
          {candidates && (
            <p className="text-[12.5px] text-ink-muted">
              {candidates.zones.length} territories in the current version
              {missing.length ? `; not yet zones: ${missing.map((z) => z.territory).join(", ")}` : "; all configured"}.
            </p>
          )}
        </div>
      )}
    </Card>
  );
}
