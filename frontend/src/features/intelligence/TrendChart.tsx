"use client";

import { useMemo, useState } from "react";
import { LineChart as LineIcon } from "lucide-react";
import { LineChart } from "@/components/charts/LineChart";
import { EmptyState, Select } from "@/components/ui";
import { fmtDate, fmtMetric } from "@/lib/format";
import type { IntelMetric, IntelTrendPoint } from "@/types";

/** One metric at a time over the trend (single y-scale, nulls as gaps).
 * Trend keys are matched to metric keys for label and unit. */
export function TrendChart({ trend, metrics, title = "Trend" }: { trend: IntelTrendPoint[]; metrics: IntelMetric[]; title?: string }) {
  const keys = useMemo(() => {
    const set = new Set<string>();
    for (const p of trend) for (const k of Object.keys(p)) if (k !== "date") set.add(k);
    return Array.from(set);
  }, [trend]);
  const [picked, setPicked] = useState<string | null>(null);
  const key = picked && keys.includes(picked) ? picked : keys[0];
  const metric = metrics.find((m) => m.key === key);
  const unit = metric?.unit ?? "count";

  if (!trend.length || !key) {
    return <EmptyState compact icon={<LineIcon />} title="No trend data for this period" />;
  }
  const data = trend.map((p) => ({ date: p.date, value: typeof p[key] === "number" ? (p[key] as number) : null }));
  const allNull = data.every((d) => d.value == null);
  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-[14px] font-semibold text-ink">{title}</h3>
        <div className="w-full sm:w-64">
          <Select size="sm" aria-label="Trend metric" value={key} onChange={(e) => setPicked(e.target.value)}>
            {keys.map((k) => (
              <option key={k} value={k}>
                {metrics.find((m) => m.key === k)?.label ?? k}
              </option>
            ))}
          </Select>
        </div>
      </div>
      {metric && !metric.available ? (
        <EmptyState compact icon={<LineIcon />} title={`${metric.label}: not available`} description={metric.reason ?? undefined} />
      ) : allNull ? (
        <EmptyState compact icon={<LineIcon />} title="No values in this period" description="Every point is missing for this metric." />
      ) : (
        <LineChart
          data={data}
          xKey="date"
          series={[{ key: "value", label: metric?.label ?? key }]}
          formatX={(x) => fmtDate(x).slice(0, 6)}
          formatY={(v) => fmtMetric(v, unit)}
          ariaLabel={`${metric?.label ?? key} by day`}
          height={240}
        />
      )}
    </div>
  );
}
