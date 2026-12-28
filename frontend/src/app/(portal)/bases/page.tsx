"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight, Database, Filter, Gauge, RefreshCw, ShieldOff, UserX, Users } from "lucide-react";
import { api } from "@/services/api";
import type { CampaignBaseSummary, EligibilityPreview } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import { BarList } from "@/components/charts/BarList";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DataTable,
  EmptyState,
  ErrorState,
  Input,
  SkeletonRows,
  SkeletonTiles,
  StatTile,
  type Column,
} from "@/components/ui";
import { useResource } from "@/lib/hooks";
import { fmtDateTime, fmtNumber } from "@/lib/format";

interface BaseVersionItem {
  id: number;
  base_id: number;
  member_count: number | null;
  is_current: boolean;
  committed_at: string | null;
}

function VersionsPanel({ baseId, onPreview, activeVersionId }: { baseId: number; onPreview: (id: number) => void; activeVersionId: number | null }) {
  const versions = useResource(() => api.baseVersions(baseId) as Promise<BaseVersionItem[]>, [baseId]);
  if (versions.error) return <ErrorState compact error={versions.error} onRetry={versions.reload} />;
  if (!versions.data) return <SkeletonRows rows={2} className="p-0" />;
  if (versions.data.length === 0) return <p className="text-[13px] text-ink-muted">No committed versions yet.</p>;
  return (
    <div className="overflow-hidden rounded-xl border border-line bg-surface">
      <table className="w-full text-left text-[13px]" data-tabular>
        <caption className="sr-only">Committed versions</caption>
        <thead className="border-b border-line bg-surface-subtle">
          <tr>
            {["Version", "Members", "Committed", ""].map((h, i) => (
              <th key={i} scope="col" className="px-4 py-2 text-[11px] font-semibold uppercase tracking-wide text-ink-faint">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {versions.data.map((v) => (
            <tr key={v.id} className={activeVersionId === v.id ? "bg-accent-soft/50" : undefined}>
              <td className="px-4 py-2.5">
                <span className="font-medium text-ink">#{v.id}</span>
                {v.is_current && (
                  <Badge tone="brand" className="ml-2">
                    Current
                  </Badge>
                )}
              </td>
              <td className="px-4 py-2.5 font-medium">{fmtNumber(v.member_count)}</td>
              <td className="px-4 py-2.5 text-ink-muted">{fmtDateTime(v.committed_at)}</td>
              <td className="px-4 py-2.5 text-right">
                <Button size="sm" variant="outline" icon={<Gauge />} onClick={() => onPreview(v.id)}>
                  Preview eligibility
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function BasesPage() {
  const bases = useResource(() => api.bases() as Promise<CampaignBaseSummary[]>, []);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [previewVersionId, setPreviewVersionId] = useState<number | null>(null);
  const [excludedProducts, setExcludedProducts] = useState("AFYACALL_SUBSCRIBER");
  const [preview, setPreview] = useState<EligibilityPreview | null>(null);
  const [previewError, setPreviewError] = useState<unknown>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);

  async function runPreview(versionId: number) {
    setPreviewVersionId(versionId);
    setPreview(null);
    setPreviewError(null);
    setLoadingPreview(true);
    try {
      const codes = excludedProducts.split(",").map((c) => c.trim()).filter(Boolean);
      setPreview(await api.previewEligibility(versionId, codes));
    } catch (err) {
      setPreviewError(err);
    } finally {
      setLoadingPreview(false);
    }
  }

  const columns: Column<CampaignBaseSummary>[] = [
    {
      id: "name",
      header: "Name",
      accessor: (b) => b.name,
      cell: (b) => <span className="font-medium text-ink">{b.name}</span>,
      hideable: false,
    },
    { id: "description", header: "Description", accessor: (b) => b.description ?? "", cell: (b) => <span className="text-ink-muted">{b.description ?? "—"}</span> },
    {
      id: "status",
      header: "Status",
      accessor: (b) => (b.is_active ? "Active" : "Inactive"),
      cell: (b) => (
        <Badge tone={b.is_active ? "success" : "neutral"} dot>
          {b.is_active ? "Active" : "Inactive"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      menuLabel: "Actions",
      hideable: false,
      align: "right",
      cell: (b) => (
        <Button
          variant="ghost"
          size="sm"
          aria-expanded={expanded === b.id}
          icon={expanded === b.id ? <ChevronDown /> : <ChevronRight />}
          onClick={() => setExpanded(expanded === b.id ? null : b.id)}
        >
          Versions
        </Button>
      ),
    },
  ];

  const stats: { key: keyof EligibilityPreview; label: string; icon: React.ReactNode; tone?: "warning" | "success" }[] = [
    { key: "total_candidates", label: "Total candidates", icon: <Users /> },
    { key: "dnd_excluded", label: "DND excluded", icon: <ShieldOff />, tone: "warning" },
    { key: "subscriber_excluded", label: "Subscriber excluded", icon: <UserX />, tone: "warning" },
    { key: "cooldown_excluded", label: "Cooldown excluded", icon: <Filter />, tone: "warning" },
    { key: "frequency_excluded", label: "Frequency-cap excluded", icon: <Filter />, tone: "warning" },
    { key: "final_eligible", label: "Final eligible", icon: <Users />, tone: "success" },
  ];

  return (
    <>
      <PageHeader
        title="Bases"
        description="Customer base populations and their committed versions. Expand a base to see its versions and run a live eligibility (audience) preview."
      />

      <Card padded={false}>
        {bases.error && !bases.data ? (
          <ErrorState error={bases.error} onRetry={bases.reload} />
        ) : (
          <DataTable
            id="bases"
            data={bases.data}
            loading={bases.loading}
            columns={columns}
            rowKey={(b) => b.id}
            searchPlaceholder="Search bases…"
            initialSort={{ id: "name", desc: false }}
            rowClassName={(b) => (expanded === b.id ? "bg-accent-soft/40" : undefined)}
            renderExpanded={(b) =>
              expanded === b.id ? <VersionsPanel baseId={b.id} onPreview={runPreview} activeVersionId={previewVersionId} /> : null
            }
            empty={
              <EmptyState
                icon={<Database />}
                title="No bases yet"
                description="Bases are created by approving a BASE-kind import from Data Imports."
              />
            }
          />
        )}
      </Card>

      {previewVersionId != null && (
        <Card className="mt-6 animate-slide-up">
          <CardHeader
            icon={<Gauge />}
            title={`Eligibility preview — base version #${previewVersionId}`}
            description="Set-based DND, subscriber, cooldown and frequency anti-join, computed live on the server."
          />
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <Input
              wrapperClassName="flex-1"
              label="Excluded product codes (comma-separated)"
              value={excludedProducts}
              onChange={(e) => setExcludedProducts(e.target.value)}
            />
            <Button variant="outline" icon={<RefreshCw />} loading={loadingPreview} onClick={() => runPreview(previewVersionId)}>
              Refresh
            </Button>
          </div>

          {previewError != null && (
            <ErrorState compact error={previewError} title="Eligibility preview failed" onRetry={() => runPreview(previewVersionId)} />
          )}
          {loadingPreview && !preview && <SkeletonTiles count={5} className="mt-6 lg:grid-cols-5" />}

          {preview && (
            <>
              <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
                {stats
                  .filter((s) => preview[s.key] !== undefined && preview[s.key] !== null)
                  .map((s) => (
                    <StatTile
                      key={s.key}
                      label={s.label}
                      icon={s.icon}
                      tone={s.tone}
                      value={fmtNumber(preview[s.key] as number)}
                    />
                  ))}
              </div>
              {Object.keys(preview.zone_breakdown).length > 0 && (
                <div className="mt-7">
                  <p className="eyebrow mb-3">Zone breakdown (eligible only)</p>
                  <BarList
                    ariaLabel="Eligible customers by zone"
                    items={Object.entries(preview.zone_breakdown)
                      .sort((a, b) => b[1] - a[1])
                      .map(([zone, n]) => ({ key: zone, label: zone, value: n }))}
                  />
                </div>
              )}
            </>
          )}
        </Card>
      )}
    </>
  );
}
