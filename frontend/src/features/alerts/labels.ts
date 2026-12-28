// Human labels for alert keys. Unknown keys fall back to a humanised form.
export const ALERT_LABELS: Record<string, { label: string; description?: string }> = {
  frequency_cap_violation: {
    label: "Frequency cap violation",
    description: "A customer received more campaign contacts than the 2 per rolling 168 h protection allows.",
  },
  scheduled_execution_missed: {
    label: "Scheduled execution missed",
    description: "A planned or scheduled run did not start inside its window.",
  },
  variant_assignment_mismatch: {
    label: "Variant assignment mismatch",
    description: "Messages were sent with a variant that does not match the audience assignment.",
  },
  analytics_refresh_failing: {
    label: "Analytics refresh failing",
    description: "Campaign Intelligence aggregates are not refreshing; figures may be stale.",
  },
  attribution_inconsistency: {
    label: "Attribution inconsistency",
    description: "Attributed outcomes do not reconcile with the underlying source data.",
  },
};

export function alertLabel(key: string): string {
  return ALERT_LABELS[key]?.label ?? key.replace(/[_.]+/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}
