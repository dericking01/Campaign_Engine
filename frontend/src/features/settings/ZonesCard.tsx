"use client";

import { useCallback, useEffect, useState } from "react";
import { MapPin, Plus, Sprout } from "lucide-react";
import { api, ApiError } from "@/services/api";
import type { CampaignBaseSummary, ZoneCandidates, ZoneConfig } from "@/types";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  Input,
  Select,
  Table,
  TBody,
  TD,
  TH,
  THead,
  TR,
} from "@/components/ui";

type Message = { text: string; tone: "success" | "error" } | null;

/** Zones: list, add, activate/deactivate, and seed from a base's
 * territories. The server refuses to deactivate a zone that an unfinished
 * run allocates to and never renames a territory - its messages are shown
 * as-is. */
export function ZonesCard({ canConfigure }: { canConfigure: boolean }) {
  const [zones, setZones] = useState<ZoneConfig[] | null>(null);
  const [message, setMessage] = useState<Message>(null);
  const [newCode, setNewCode] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [bases, setBases] = useState<CampaignBaseSummary[]>([]);
  const [baseId, setBaseId] = useState("");
  const [candidates, setCandidates] = useState<ZoneCandidates | null>(null);

  const refresh = useCallback(() => {
    api.zones().then(setZones).catch(() => setZones([]));
  }, []);

  useEffect(() => {
    refresh();
    if (canConfigure) {
      api.bases().then((data) => setBases(data as CampaignBaseSummary[])).catch(() => setBases([]));
    }
  }, [refresh, canConfigure]);

  useEffect(() => {
    setCandidates(null);
    if (!baseId) return;
    api.zoneCandidates(Number(baseId)).then(setCandidates).catch((err) =>
      setMessage({ text: err instanceof ApiError ? err.message : "Could not read the base's zones", tone: "error" })
    );
  }, [baseId]);

  async function run(action: () => Promise<string>) {
    setBusy(true);
    setMessage(null);
    try {
      setMessage({ text: await action(), tone: "success" });
      refresh();
    } catch (err) {
      setMessage({ text: err instanceof ApiError ? err.message : "Request failed", tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  const onAdd = () =>
    run(async () => {
      const z = await api.createZone({ code: newCode, label: newLabel });
      setNewCode("");
      setNewLabel("");
      return `Zone ${z.code} added.`;
    });

  const onToggle = (z: ZoneConfig) =>
    run(async () => {
      await api.updateZone(z.id, { is_active: !z.is_active });
      return `Zone ${z.code} ${z.is_active ? "deactivated" : "activated"}.`;
    });

  const onSeed = () =>
    run(async () => {
      const r = await api.seedZonesFromBase(Number(baseId));
      setCandidates(await api.zoneCandidates(Number(baseId)));
      const skipped = r.skipped.length ? ` Skipped (not usable as a code): ${r.skipped.map((s) => s.territory).join(", ")}.` : "";
      return r.created.length ? `Added ${r.created.join(", ")}.${skipped}` : `Nothing to add.${skipped}`;
    });

  const missing = candidates?.zones.filter((z) => !z.configured) ?? [];

  return (
    <Card padded={false}>
      <div className="p-6 pb-0">
        <CardHeader
          title="Zones"
          description="Zone codes match a base's territory values exactly. A zone used by an unfinished run cannot be deactivated."
        />
      </div>
      {message && (
        <div className="px-6">
          <Alert tone={message.tone} className="mb-4">
            {message.text}
          </Alert>
        </div>
      )}
      {!zones ? (
        <div className="px-6 pb-6 text-[13.5px] text-ink-muted">Loading...</div>
      ) : zones.length === 0 ? (
        <EmptyState icon={<MapPin />} title="No zones configured yet" description="Add one below or seed from a base." />
      ) : (
        <Table>
          <THead>
            <TR>
              <TH>Code</TH>
              <TH>Label</TH>
              <TH>Status</TH>
              {canConfigure && <TH />}
            </TR>
          </THead>
          <TBody>
            {zones.map((z) => (
              <TR key={z.id}>
                <TD className="font-medium">{z.code}</TD>
                <TD className="text-ink-muted">{z.label}</TD>
                <TD>
                  <Badge tone={z.is_active ? "success" : "neutral"}>{z.is_active ? "Active" : "Inactive"}</Badge>
                </TD>
                {canConfigure && (
                  <TD>
                    <div className="flex justify-end">
                      <Button size="sm" variant="ghost" disabled={busy} onClick={() => onToggle(z)}>
                        {z.is_active ? "Deactivate" : "Activate"}
                      </Button>
                    </div>
                  </TD>
                )}
              </TR>
            ))}
          </TBody>
        </Table>
      )}
      {canConfigure && (
        <div className="flex flex-col gap-5 p-6">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <div className="flex-1">
              <Input label="New zone code" value={newCode} onChange={(e) => setNewCode(e.target.value)} placeholder="e.g. NORTHERN" />
            </div>
            <div className="flex-1">
              <Input label="Label" value={newLabel} onChange={(e) => setNewLabel(e.target.value)} />
            </div>
            <Button icon={<Plus />} onClick={onAdd} loading={busy} disabled={!newCode.trim() || !newLabel.trim()}>
              Add
            </Button>
          </div>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <div className="flex-1">
              <Select label="Seed from base" value={baseId} onChange={(e) => setBaseId(e.target.value)}>
                <option value="">Select a base</option>
                {bases.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </Select>
            </div>
            <Button icon={<Sprout />} variant="secondary" onClick={onSeed} loading={busy} disabled={!baseId || missing.length === 0}>
              {missing.length ? `Add ${missing.length} missing` : "All configured"}
            </Button>
          </div>
          {candidates && (
            <p className="text-[13px] text-ink-muted">
              {candidates.zones.length} territories in the current version
              {missing.length ? `; not yet zones: ${missing.map((z) => z.territory).join(", ")}` : "; all configured"}.
            </p>
          )}
        </div>
      )}
    </Card>
  );
}
