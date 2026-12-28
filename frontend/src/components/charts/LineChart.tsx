"use client";

import { useId, useMemo, useState } from "react";
import { cn } from "@/lib/cn";
import { AXIS, GRID, SINGLE_SERIES_HUE, seriesColor } from "./palette";
import { ChartTooltip } from "./ChartTooltip";
import { compactTick, niceTicks } from "./scale";
import { useWidth } from "./useSize";

export interface LineSeries {
  key: string;
  label: string;
}

/** Time-series line chart (one y-scale). One series renders as a soft
 * area in the single-series hue with no legend; 2-4 series get fixed
 * categorical slots plus a legend. Crosshair tooltip on hover, and arrow
 * keys step through points when the chart is focused. Missing values
 * (null) leave gaps instead of being drawn as zero. */
export function LineChart({
  data,
  xKey,
  series,
  height = 220,
  formatY = (v) => v.toLocaleString(),
  formatX = (x) => x,
  className,
  ariaLabel,
}: {
  data: Record<string, string | number | null>[];
  xKey: string;
  series: LineSeries[];
  height?: number;
  formatY?: (v: number) => string;
  formatX?: (x: string) => string;
  className?: string;
  ariaLabel: string;
}) {
  const gid = useId().replace(/:/g, "");
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const single = series.length === 1;
  const m = { top: 12, right: 12, bottom: 26, left: 44 };
  const iw = Math.max(10, width - m.left - m.right);
  const ih = height - m.top - m.bottom;

  const { ticks, yMin, yMax } = useMemo(() => {
    const vals = data.flatMap((d) => series.map((s) => d[s.key])).filter((v): v is number => typeof v === "number");
    const lo = Math.min(0, ...vals);
    const hi = vals.length ? Math.max(...vals) : 1;
    const t = niceTicks(lo, hi, 4);
    return { ticks: t, yMin: t[0], yMax: t[t.length - 1] };
  }, [data, series]);

  const x = (i: number) => (data.length <= 1 ? iw / 2 : (i / (data.length - 1)) * iw);
  const y = (v: number) => ih - ((v - yMin) / (yMax - yMin || 1)) * ih;
  const color = (i: number) => (single ? SINGLE_SERIES_HUE : seriesColor(i));

  function pathFor(key: string): string {
    let d = "";
    let pen = false;
    data.forEach((row, i) => {
      const v = row[key];
      if (typeof v !== "number") {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  }

  function areaFor(key: string): string {
    // Area only under contiguous runs.
    const parts: string[] = [];
    let run: [number, number][] = [];
    const flush = () => {
      if (run.length > 1) {
        parts.push(
          `M${run[0][0]},${ih}` + run.map(([px, py]) => `L${px},${py}`).join("") + `L${run[run.length - 1][0]},${ih}Z`
        );
      }
      run = [];
    };
    data.forEach((row, i) => {
      const v = row[key];
      if (typeof v === "number") run.push([x(i), y(v)]);
      else flush();
    });
    flush();
    return parts.join("");
  }

  const labelEvery = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(iw / 80))));

  function onMove(e: React.MouseEvent<SVGRectElement>) {
    const rect = (e.currentTarget as SVGRectElement).getBoundingClientRect();
    const px = e.clientX - rect.left;
    const i = data.length <= 1 ? 0 : Math.round((px / iw) * (data.length - 1));
    setHover(Math.max(0, Math.min(data.length - 1, i)));
  }

  function onKey(e: React.KeyboardEvent) {
    if (!data.length) return;
    if (e.key === "ArrowRight") setHover((h) => Math.min(data.length - 1, (h ?? -1) + 1));
    else if (e.key === "ArrowLeft") setHover((h) => Math.max(0, (h ?? data.length) - 1));
    else if (e.key === "Escape") setHover(null);
    else return;
    e.preventDefault();
  }

  return (
    <div className={cn("relative", className)}>
      {!single && (
        <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1.5">
          {series.map((s, i) => (
            <span key={s.key} className="flex items-center gap-1.5 text-[12px] text-ink-muted">
              <span className="h-[2px] w-3.5 rounded-full" style={{ backgroundColor: color(i) }} aria-hidden="true" />
              {s.label}
            </span>
          ))}
        </div>
      )}
      <div ref={ref} className="relative w-full">
        <svg
          width={width}
          height={height}
          role="img"
          aria-label={ariaLabel}
          tabIndex={0}
          onKeyDown={onKey}
          onBlur={() => setHover(null)}
          className="focus-ring block overflow-visible rounded-md"
        >
          <defs>
            <linearGradient id={`area-${gid}`} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" style={{ stopColor: SINGLE_SERIES_HUE, stopOpacity: 0.22 }} />
              <stop offset="100%" style={{ stopColor: SINGLE_SERIES_HUE, stopOpacity: 0 }} />
            </linearGradient>
          </defs>
          <g transform={`translate(${m.left},${m.top})`}>
            {ticks.map((t) => (
              <g key={t}>
                <line x1={0} x2={iw} y1={y(t)} y2={y(t)} style={{ stroke: t === 0 ? AXIS : GRID }} strokeWidth={1} />
                <text x={-8} y={y(t)} dy="0.32em" textAnchor="end" className="fill-ink-faint text-[11px]" data-tabular>
                  {compactTick(t)}
                </text>
              </g>
            ))}
            {data.map((d, i) =>
              i % labelEvery === 0 || i === data.length - 1 ? (
                <text key={i} x={x(i)} y={ih + 18} textAnchor="middle" className="fill-ink-faint text-[11px]">
                  {formatX(String(d[xKey]))}
                </text>
              ) : null
            )}
            {single && <path d={areaFor(series[0].key)} style={{ fill: `url(#area-${gid})` }} />}
            {series.map((s, i) => (
              <path
                key={s.key}
                d={pathFor(s.key)}
                fill="none"
                style={{ stroke: color(i) }}
                strokeWidth={2}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            ))}
            {hover != null && (
              <g>
                <line x1={x(hover)} x2={x(hover)} y1={0} y2={ih} style={{ stroke: AXIS }} strokeDasharray="3 3" />
                {series.map((s, i) => {
                  const v = data[hover]?.[s.key];
                  return typeof v === "number" ? (
                    <circle
                      key={s.key}
                      cx={x(hover)}
                      cy={y(v)}
                      r={4.5}
                      style={{ fill: color(i), stroke: "rgb(var(--surface))" }}
                      strokeWidth={2}
                    />
                  ) : null;
                })}
              </g>
            )}
            <rect
              x={0}
              y={0}
              width={iw}
              height={ih}
              fill="transparent"
              onMouseMove={onMove}
              onMouseLeave={() => setHover(null)}
            />
          </g>
        </svg>
        {hover != null && data[hover] && (
          <ChartTooltip x={m.left + x(hover)} y={m.top} width={width}>
            <p className="mb-1 font-semibold text-ink">{formatX(String(data[hover][xKey]))}</p>
            {series.map((s, i) => {
              const v = data[hover][s.key];
              return (
                <p key={s.key} className="flex items-center justify-between gap-4 text-ink-muted">
                  <span className="flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full" style={{ backgroundColor: color(i) }} aria-hidden="true" />
                    {s.label}
                  </span>
                  <span className="font-semibold text-ink" data-tabular>
                    {typeof v === "number" ? formatY(v) : "n/a"}
                  </span>
                </p>
              );
            })}
          </ChartTooltip>
        )}
      </div>
      <table className="sr-only">
        <caption>{ariaLabel}</caption>
        <thead>
          <tr>
            <th scope="col">{xKey}</th>
            {series.map((s) => (
              <th key={s.key} scope="col">
                {s.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.map((d, i) => (
            <tr key={i}>
              <th scope="row">{String(d[xKey])}</th>
              {series.map((s) => (
                <td key={s.key}>{typeof d[s.key] === "number" ? formatY(d[s.key] as number) : "n/a"}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
