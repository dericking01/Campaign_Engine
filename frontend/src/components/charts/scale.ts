/** "Nice" axis ticks covering [min, max]. */
export function niceTicks(min: number, max: number, count = 4): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  if (min === max) {
    max = min === 0 ? 1 : min * 1.2;
    min = Math.min(0, min);
  }
  const span = max - min;
  const raw = span / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm >= 5 ? 10 : norm >= 2 ? 5 : norm >= 1 ? 2 : 1) * mag;
  const start = Math.floor(min / step) * step;
  const ticks: number[] = [];
  for (let v = start; v <= max + step * 0.5; v += step) ticks.push(Number(v.toFixed(10)));
  return ticks;
}

export function compactTick(v: number): string {
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(a % 1e9 ? 1 : 0)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(a % 1e6 ? 1 : 0)}M`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(a % 1e3 ? 1 : 0)}k`;
  return Number.isInteger(v) ? String(v) : v.toFixed(2);
}
