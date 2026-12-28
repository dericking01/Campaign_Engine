"use client";

import { useMemo, useState } from "react";
import { cn } from "@/lib/cn";
import { AXIS, GRID, SINGLE_SERIES_HUE, seriesColor } from "./palette";
import { ChartTooltip } from "./ChartTooltip";
import { compactTick, niceTicks } from "./scale";
import { useWidth } from "./useSize";

/** Vertical (grouped) column chart over categories such as days. Thin
 * columns with rounded data-ends, a 2px gap between grouped columns,
 * per-column hover tooltip, legend for 2+ series, optional reference
 * line (e.g. capacity). */
export function ColumnChart({
  data,
  xKey,
  series,
  height = 200,
  formatX = (x) => x,
  formatY = (v) => v.toLocaleString(),
  reference,
  className,
  ariaLabel,
}: {
  data: Record<string, string | number | null>[];
  xKey: string;
  series: { key: string; label: string }[];
  height?: number;
  formatX?: (x: string) => string;
  formatY?: (v: number) => string;
  reference?: { value: number; label: string };
  className?: string;
  ariaLabel: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const m = { top: 12, right: 8, bottom: 26, left: 44 };
  const iw = Math.max(10, width - m.left - m.right);
  const ih = height - m.top - m.bottom;
  const single = series.length === 1;
  const color = (i: number) => (single ? SINGLE_SERIES_HUE : seriesColor(i));

  const ticks = useMemo(() => {
    const vals = data.flatMap((d) => series.map((s) => d[s.key])).filter((v): v is number => typeof v === "number");
    if (reference) vals.push(reference.value);
    return niceTicks(0, vals.length ? Math.max(...vals) : 1, 4);
  }, [data, series, reference]);
  const yMax = ticks[ticks.length - 1] || 1;
  const y = (v: number) => ih - (v / yMax) * ih;
  const band = data.length ? iw / data.length : iw;
  const groupW = Math.min(band * 0.7, 18 * series.length + 2 * (series.length - 1));
  const colW = Math.max(2, (groupW - 2 * (series.length - 1)) / series.length);
  const labelEvery = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(iw / 64))));

  return (
    <div className={cn("relative", className)}>
      {!single && (
        <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1.5">
          {series.map((s, i) => (
            <span key={s.key} className="flex items-center gap-1.5 text-[12px] text-ink-muted">
              <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: color(i) }} aria-hidden="true" />
              {s.label}
            </span>
          ))}
          {reference && (
            <span className="flex items-center gap-1.5 text-[12px] text-ink-muted">
              <span className="w-3.5 border-t border-dashed border-ink-faint" aria-hidden="true" />
              {reference.label}
            </span>
          )}
        </div>
      )}
      <div ref={ref} className="relative w-full">
        <svg width={width} height={height} role="img" aria-label={ariaLabel} className="block overflow-visible">
          <g transform={`translate(${m.left},${m.top})`}>
            {ticks.map((t) => (
              <g key={t}>
                <line x1={0} x2={iw} y1={y(t)} y2={y(t)} style={{ stroke: t === 0 ? AXIS : GRID }} />
                <text x={-8} y={y(t)} dy="0.32em" textAnchor="end" className="fill-ink-faint text-[11px]">
                  {compactTick(t)}
                </text>
              </g>
            ))}
            {data.map((d, i) => {
              const gx = i * band + (band - groupW) / 2;
              return (
                <g key={i}>
                  {series.map((s, si) => {
                    const v = d[s.key];
                    if (typeof v !== "number" || v <= 0) return null;
                    const h = Math.max(1, ih - y(v));
                    const r = Math.min(4, colW / 2, h);
                    const cx = gx + si * (colW + 2);
                    const top = y(v);
                    return (
                      <path
                        key={s.key}
                        d={`M${cx},${ih}V${top + r}Q${cx},${top} ${cx + r},${top}H${cx + colW - r}Q${cx + colW},${top} ${cx + colW},${top + r}V${ih}Z`}
                        style={{ fill: color(si), opacity: hover == null || hover === i ? 1 : 0.45 }}
                        className="transition-opacity"
                      />
                    );
                  })}
                  {(i % labelEvery === 0 || i === data.length - 1) && (
                    <text x={i * band + band / 2} y={ih + 18} textAnchor="middle" className="fill-ink-faint text-[11px]">
                      {formatX(String(d[xKey]))}
                    </text>
                  )}
                  <rect
                    x={i * band}
                    y={0}
                    width={band}
                    height={ih}
                    fill="transparent"
                    onMouseEnter={() => setHover(i)}
                    onMouseLeave={() => setHover(null)}
                  />
                </g>
              );
            })}
            {reference && (
              <line
                x1={0}
                x2={iw}
                y1={y(reference.value)}
                y2={y(reference.value)}
                style={{ stroke: "rgb(var(--ink-faint))" }}
                strokeDasharray="4 4"
              />
            )}
          </g>
        </svg>
        {hover != null && data[hover] && (
          <ChartTooltip x={m.left + hover * band + band / 2} y={m.top} width={width}>
            <p className="mb-1 font-semibold text-ink">{formatX(String(data[hover][xKey]))}</p>
            {series.map((s, i) => {
              const v = data[hover][s.key];
              return (
                <p key={s.key} className="flex items-center justify-between gap-4 text-ink-muted">
                  <span className="flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-sm" style={{ backgroundColor: color(i) }} aria-hidden="true" />
                    {s.label}
                  </span>
                  <span className="font-semibold text-ink" data-tabular>
                    {typeof v === "number" ? formatY(v) : "n/a"}
                  </span>
                </p>
              );
            })}
            {reference && (
              <p className="mt-1 border-t border-line pt-1 text-ink-faint">
                {reference.label}: {formatY(reference.value)}
              </p>
            )}
          </ChartTooltip>
        )}
      </div>
      <table className="sr-only">
        <caption>{ariaLabel}</caption>
        <tbody>
          {data.map((d, i) => (
            <tr key={i}>
              <th scope="row">{String(d[xKey])}</th>
              {series.map((s) => (
                <td key={s.key}>
                  {s.label}: {typeof d[s.key] === "number" ? formatY(d[s.key] as number) : "n/a"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
