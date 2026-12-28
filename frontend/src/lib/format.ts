// Display formatting shared by every page. Business dates and times are
// Africa/Dar_es_Salaam (EAT); a missing value renders as an em dash, never 0.

export const EAT = "Africa/Dar_es_Salaam";
export const DASH = "—";

export function fmtNumber(n: number | null | undefined, digits = 0): string {
  if (n == null || Number.isNaN(n)) return DASH;
  return n.toLocaleString("en-GB", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

export function fmtCompact(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return DASH;
  return new Intl.NumberFormat("en-GB", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

/** `ratio` is a fraction (0.123 -> "12.3%"). */
export function fmtPct(ratio: number | null | undefined, digits = 1): string {
  if (ratio == null || Number.isNaN(ratio)) return DASH;
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function fmtTzs(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return DASH;
  return `TZS ${n.toLocaleString("en-GB", { maximumFractionDigits: 0 })}`;
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return DASH;
  if (seconds < 90) return `${Math.round(seconds)}s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

export function fmtDateTime(iso: string | null | undefined, opts?: { seconds?: boolean }): string {
  if (!iso) return DASH;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-GB", {
    timeZone: EAT,
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: opts?.seconds ? "2-digit" : undefined,
  });
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return DASH;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString("en-GB", { timeZone: EAT, hour: "2-digit", minute: "2-digit" });
}

/** A YYYY-MM-DD business date as "Mon 28 Dec 2026". */
export function fmtDate(ymd: string | null | undefined, opts?: { weekday?: boolean }): string {
  if (!ymd) return DASH;
  const d = new Date(`${ymd.slice(0, 10)}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return ymd;
  return d.toLocaleDateString("en-GB", {
    timeZone: "UTC",
    weekday: opts?.weekday ? "short" : undefined,
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

export function relativeTime(iso: string | null | undefined): string {
  if (!iso) return DASH;
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (Number.isNaN(diff)) return iso;
  const abs = Math.abs(diff);
  const suffix = diff >= 0 ? "ago" : "from now";
  if (abs < 60) return diff >= 0 ? "just now" : "in under a minute";
  if (abs < 3600) return `${Math.round(abs / 60)} min ${suffix}`;
  if (abs < 86400) return `${Math.round(abs / 3600)} h ${suffix}`;
  return `${Math.round(abs / 86400)} d ${suffix}`;
}

/** Today's business date (EAT) as YYYY-MM-DD. */
export function todayEAT(): string {
  return new Date(Date.now() + 3 * 3600_000).toISOString().slice(0, 10);
}

export function addDays(ymd: string, days: number): string {
  const d = new Date(`${ymd}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export function humanize(code: string | null | undefined): string {
  if (!code) return DASH;
  return code
    .toLowerCase()
    .split("_")
    .map((w, i) => (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(" ");
}

export type MetricUnit = "count" | "pct" | "tzs" | "tps" | "seconds" | "minutes";

/** Formats an analytics metric value by unit. `pct` values are fractions. */
export function fmtMetric(value: number | null | undefined, unit: MetricUnit): string {
  switch (unit) {
    case "pct":
      return fmtPct(value);
    case "tzs":
      return fmtTzs(value);
    case "tps":
      return value == null ? DASH : `${fmtNumber(value, 1)} TPS`;
    case "seconds":
      return fmtDuration(value);
    case "minutes":
      return value == null ? DASH : `${fmtNumber(value, 1)} min`;
    default:
      return fmtNumber(value);
  }
}
