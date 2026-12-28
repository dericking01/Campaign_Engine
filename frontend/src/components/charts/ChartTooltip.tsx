/** Floating tooltip box positioned in chart-local pixels. */
export function ChartTooltip({
  x,
  y,
  width,
  children,
}: {
  x: number;
  y: number;
  /** Chart width, so the box flips to stay inside. */
  width: number;
  children: React.ReactNode;
}) {
  const flip = x > width * 0.6;
  return (
    <div
      className="pointer-events-none absolute z-10 min-w-[140px] rounded-lg border border-line bg-surface-raised px-3 py-2 text-[12px] text-ink shadow-lifted"
      style={{ left: flip ? undefined : x + 12, right: flip ? width - x + 12 : undefined, top: Math.max(0, y - 10) }}
      role="presentation"
    >
      {children}
    </div>
  );
}
