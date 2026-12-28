// Chart colour roles, read from CSS variables (globals.css) so every chart
// follows the active theme. Categorical slots are assigned in fixed order
// (never cycled past 8 - fold extra series into "Other"). Status colours
// are reserved for state and always ship with a text label.

export const seriesColor = (index: number): string => `rgb(var(--chart-${(index % 8) + 1}))`;

export const SINGLE_SERIES_HUE = "rgb(var(--chart-single))";
export const GRID = "rgb(var(--chart-grid))";
export const AXIS = "rgb(var(--chart-axis))";

const GOOD = "rgb(var(--chart-good))";
const WARN = "rgb(var(--chart-warning))";
const CRIT = "rgb(var(--chart-critical))";
const NEUTRAL = "rgb(var(--chart-neutral))";

export const STATUS_COLORS: Record<string, string> = {
  SENT: GOOD,
  ACCEPTED: GOOD,
  QUEUED: NEUTRAL,
  CREATED: NEUTRAL,
  SUBMITTING: NEUTRAL,
  PENDING: NEUTRAL,
  RETRYING: WARN,
  SUPPRESSED: WARN,
  DEAD: CRIT,
  FAILED_UNCONFIRMED: CRIT,
  FAILED: CRIT,
  CANCELLED: NEUTRAL,
};

export function statusColor(status: string): string {
  return STATUS_COLORS[status.toUpperCase()] ?? NEUTRAL;
}
