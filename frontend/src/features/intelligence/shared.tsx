"use client";

import { Database, Download, RefreshCw, Timer } from "lucide-react";
import { useState } from "react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { errorMessage } from "@/lib/hooks";
import { fmtDate, fmtDateTime, fmtMetric, relativeTime } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Badge, Button, StatTile, Tooltip, useToast } from "@/components/ui";
import type { IntelFilters, IntelMeta, IntelMetric } from "@/types";

/** Filters sent to the API: empty values dropped. */
export function cleanFilters(f: IntelFilters): Record<string, string | number | undefined> {
  const out: Record<string, string | number | undefined> = {};
  for (const [k, v] of Object.entries(f)) if (v !== undefined && v !== null && v !== "") out[k] = v as string | number;
  return out;
}

/** refreshed_at, attribution window/model and data sources for one response. */
export function MetaBar({ meta, className }: { meta: IntelMeta | null | undefined; className?: string }) {
  if (!meta) return null;
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-line bg-surface-subtle/70 px-4 py-2.5 text-[12px] text-ink-muted",
        className
      )}
    >
      <span className="flex items-center gap-1.5" title={fmtDateTime(meta.refreshed_at, { seconds: true })}>
        <RefreshCw className="h-3.5 w-3.5 text-ink-faint" aria-hidden="true" />
        Refreshed{" "}
        <span className="font-medium text-ink">{meta.refreshed_at ? `${relativeTime(meta.refreshed_at)} · ${fmtDateTime(meta.refreshed_at)} EAT` : "never"}</span>
      </span>
      <span className="flex items-center gap-1.5">
        <Timer className="h-3.5 w-3.5 text-ink-faint" aria-hidden="true" />
        Attribution{" "}
        <span className="font-medium text-ink">
          {meta.attribution_window_days}-day window · {meta.attribution_model}
        </span>
      </span>
      {meta.sources.length > 0 && (
        <span className="flex flex-wrap items-center gap-1.5">
          <Database className="h-3.5 w-3.5 text-ink-faint" aria-hidden="true" />
          Sources
          {meta.sources.map((s) => {
            const coverage =
              s.coverage_from || s.coverage_to ? `Coverage ${fmtDate(s.coverage_from)} – ${fmtDate(s.coverage_to)}` : "Coverage unknown";
            return (
              <Tooltip
                key={s.key}
                content={
                  <span>
                    <b>{s.label}</b> — {s.available ? "available" : "unavailable"}
                    <br />
                    {coverage}
                    {s.note && (
                      <>
                        <br />
                        {s.note}
                      </>
                    )}
                  </span>
                }
              >
                <span tabIndex={0} className="focus-ring rounded-full">
                  <Badge tone={s.available ? "success" : "neutral"} dot>
                    {s.label}
                    {!s.available && " (unavailable)"}
                  </Badge>
                </span>
              </Tooltip>
            );
          })}
        </span>
      )}
    </div>
  );
}

/** Metric -> StatTile; unavailable metrics show the explicit state + reason. */
export function MetricTile({ m }: { m: IntelMetric }) {
  return (
    <StatTile
      label={m.label}
      definition={m.definition}
      value={fmtMetric(m.value, m.unit)}
      unavailable={!m.available ? m.reason || "Cannot be computed from verified data." : null}
      hint={m.denominator ? `of ${m.denominator}` : undefined}
      data-testid={`metric-${m.key}`}
    />
  );
}

export function MetricGrid({ metrics }: { metrics: IntelMetric[] }) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4">
      {metrics.map((m) => (
        <MetricTile key={m.key} m={m} />
      ))}
    </div>
  );
}

/** CSV export of an intelligence list endpoint; hidden without reports:export. */
export function ExportButton({
  path,
  filters,
  filename,
  label = "Export CSV",
}: {
  path: string;
  filters: Record<string, string | number | undefined>;
  filename: string;
  label?: string;
}) {
  const { can } = useAuth();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (!can("reports:export")) return null;
  return (
    <Button
      size="sm"
      variant="outline"
      icon={<Download />}
      loading={busy}
      onClick={async () => {
        setBusy(true);
        try {
          await api.intelExport(path, filters, filename);
          toast.success("Export started", filename);
        } catch (e) {
          toast.error("Export failed", errorMessage(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      {label}
    </Button>
  );
}

/** "—" for null; the raw number otherwise. */
export const num = (v: unknown): number | null => (typeof v === "number" && !Number.isNaN(v) ? v : null);
