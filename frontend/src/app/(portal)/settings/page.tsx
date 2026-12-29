"use client";

import { useState } from "react";
import { Pencil, RefreshCw, Zap } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { ChannelConfigItem } from "@/types";
import { ZonesCard } from "@/features/settings/ZonesCard";
import { OperationsCard } from "@/features/settings/OperationsCard";
import { PageHeader } from "@/components/PageHeader";
import { Button, Card, CardHeader, DataTable, EmptyState, ErrorState, Input, useConfirm, useToast } from "@/components/ui";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtNumber } from "@/lib/format";

export default function SettingsPage() {
  const { can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const canConfigure = can("system:configure");
  const channels = useResource<ChannelConfigItem[]>(() => api.channels(), []);
  const [editingChannel, setEditingChannel] = useState<string | null>(null);
  const [editSenderId, setEditSenderId] = useState("");
  const [savingChannel, setSavingChannel] = useState(false);
  const [productCode, setProductCode] = useState("AFYACALL_SUBSCRIBER");
  const [syncing, setSyncing] = useState(false);
  const [lastSync, setLastSync] = useState<string | null>(null);

  async function onSaveChannelSenderId(c: ChannelConfigItem) {
    const next = editSenderId.trim();
    if (!next) return toast.warning("Sender ID cannot be empty");
    if (next === c.sender_id) return setEditingChannel(null);
    const ok = await confirm({
      title: `Change the ${c.channel} sender ID?`,
      description: `Every ${c.channel} message from campaigns without their own override will show "${next}" instead of "${c.sender_id}".`,
      confirmLabel: "Change sender ID",
    });
    if (ok === null) return;
    setSavingChannel(true);
    try {
      await api.updateChannelSenderId(c.channel, next);
      setEditingChannel(null);
      toast.success(`${c.channel} sender ID updated`, `Default is now "${next}".`);
      channels.reload();
    } catch (err) {
      toast.error("Could not update sender ID", errorMessage(err));
    } finally {
      setSavingChannel(false);
    }
  }

  async function onSync() {
    setSyncing(true);
    try {
      const result = await api.syncSubscriptions(productCode.trim());
      const text = `${fmtNumber(result.upserted)} upserted, ${fmtNumber(result.unsubscribed)} flagged unsubscribed.`;
      setLastSync(`Last sync of ${result.product_code}: ${text}`);
      toast.success(`Synced ${result.product_code}`, text);
    } catch (err) {
      toast.error("Sync failed", errorMessage(err));
    } finally {
      setSyncing(false);
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="Administration"
        title="Settings & Operations"
        description="Kill switches and campaign hours, zones, channel sender IDs and gateway allocation, and subscriber sync."
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <OperationsCard canConfigure={canConfigure} />
        <ZonesCard canConfigure={canConfigure} />

        <div className="flex flex-col gap-5">
          <Card padded={false}>
            <div className="p-5 pb-0 sm:p-6 sm:pb-0">
              <CardHeader
                icon={<Zap />}
                title="Channels & sender IDs"
                description="Default sender ID per channel (a campaign can still override it) and its TPS cap. All channels share one global ceiling (200 TPS, 195 effective): a single channel can use all of it, and together they never exceed it."
              />
            </div>
            <div className="border-t border-line">
              {channels.error && !channels.data ? (
                <ErrorState error={channels.error} onRetry={channels.reload} compact />
              ) : (
                <DataTable<ChannelConfigItem>
                  id="channels"
                  data={channels.data}
                  loading={channels.loading}
                  rowKey={(c) => c.channel}
                  dense
                  searchable={false}
                  empty={<EmptyState icon={<Zap />} title="No channels configured" compact />}
                  columns={[
                    { id: "channel", header: "Channel", accessor: (c) => c.channel, cell: (c) => <span className="font-medium">{c.channel}</span> },
                    {
                      id: "sender",
                      header: "Default sender ID",
                      accessor: (c) => c.sender_id,
                      cell: (c) =>
                        editingChannel === c.channel ? (
                          <Input
                            size="sm"
                            aria-label={`${c.channel} sender ID`}
                            value={editSenderId}
                            autoFocus
                            onChange={(e) => setEditSenderId(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") onSaveChannelSenderId(c);
                              if (e.key === "Escape") setEditingChannel(null);
                            }}
                          />
                        ) : (
                          <span className="font-mono text-[12.5px]">{c.sender_id}</span>
                        ),
                    },
                    { id: "tps", header: "Max TPS", align: "right", accessor: (c) => c.tps_allocation, cell: (c) => <span className="text-ink-muted">{c.tps_allocation} TPS</span> },
                    ...(canConfigure
                      ? [
                          {
                            id: "actions",
                            header: <span className="sr-only">Actions</span>,
                            menuLabel: "Actions",
                            hideable: false,
                            align: "right" as const,
                            cell: (c: ChannelConfigItem) =>
                              editingChannel === c.channel ? (
                                <div className="flex justify-end gap-1.5">
                                  <Button size="xs" loading={savingChannel} onClick={() => onSaveChannelSenderId(c)}>
                                    Save
                                  </Button>
                                  <Button size="xs" variant="ghost" onClick={() => setEditingChannel(null)}>
                                    Discard
                                  </Button>
                                </div>
                              ) : (
                                <Button
                                  size="xs"
                                  variant="ghost"
                                  icon={<Pencil />}
                                  aria-label={`Edit ${c.channel} sender ID`}
                                  onClick={() => {
                                    setEditingChannel(c.channel);
                                    setEditSenderId(c.sender_id);
                                  }}
                                >
                                  Edit
                                </Button>
                              ),
                          },
                        ]
                      : []),
                  ]}
                />
              )}
            </div>
          </Card>

          <Card>
            <CardHeader
              icon={<RefreshCw />}
              title="Subscriber sync"
              description="Set-based sync of customer_subscription_state against the live subscription.subscribers table — never a per-row or in-memory diff."
            />
            <form
              className="flex flex-col gap-3 sm:flex-row sm:items-end"
              onSubmit={(e) => {
                e.preventDefault();
                if (productCode.trim()) onSync();
              }}
            >
              <Input label="Product code" size="sm" value={productCode} onChange={(e) => setProductCode(e.target.value)} />
              <Button type="submit" size="sm" loading={syncing} icon={<RefreshCw />} disabled={!canConfigure || !productCode.trim()}>
                {syncing ? "Syncing" : "Run sync"}
              </Button>
            </form>
            {lastSync && <p className="mt-3 text-[12.5px] text-ink-muted">{lastSync}</p>}
          </Card>
        </div>
      </div>
    </>
  );
}
