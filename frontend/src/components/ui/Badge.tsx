import { cn } from "@/lib/cn";

export type BadgeTone = "neutral" | "success" | "warning" | "danger" | "brand" | "info" | "accent";

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: "bg-surface-sunken text-ink-muted ring-line-strong/60",
  success: "bg-success-soft text-success-ink ring-success/25",
  warning: "bg-warning-soft text-warning-ink ring-warning/25",
  danger: "bg-danger-soft text-danger-ink ring-danger/25",
  brand: "bg-accent-soft text-accent-ink ring-accent/20",
  accent: "bg-accent-soft text-accent-ink ring-accent/20",
  info: "bg-info-soft text-info-ink ring-info/25",
};

const DOT_CLASSES: Record<BadgeTone, string> = {
  neutral: "bg-ink-faint",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
  brand: "bg-accent",
  accent: "bg-accent",
  info: "bg-info",
};

/** Maps common backend status strings to a tone; pass `tone` to override. */
export function toneForStatus(status: string): BadgeTone {
  const s = status.toUpperCase();
  if (["READY", "OK", "ACTIVE", "COMPLETED", "SENT", "APPROVED", "ENABLED", "OPEN_NOW", "SIGNIFICANT", "HEALTHY", "COMMITTED"].includes(s))
    return "success";
  if (["REJECTED", "FAILED", "DEAD", "ERROR", "CRITICAL", "BLOCKED", "INVALIDATED", "DISABLED", "FAILED_UNCONFIRMED"].includes(s))
    return "danger";
  if (
    ["PENDING", "PENDING_APPROVAL", "VALIDATING", "COMMITTING", "QUEUED", "RETRYING", "WARNING", "PAUSED", "DRAFT", "AMBIGUOUS", "PREVIEW_READY", "AUDIENCE_GENERATING"].includes(s)
  )
    return "warning";
  if (["RUNNING", "SCHEDULED", "PLANNED", "SUBMITTING", "RESERVED"].includes(s)) return "info";
  return "neutral";
}

export function Badge({
  children,
  tone,
  className,
  dot,
  title,
}: {
  children: React.ReactNode;
  tone?: BadgeTone;
  className?: string;
  /** Leading status dot (identity is still carried by the label). */
  dot?: boolean;
  title?: string;
}) {
  const resolvedTone = tone ?? (typeof children === "string" ? toneForStatus(children) : "neutral");
  return (
    <span
      title={title}
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-[3px] text-[11.5px] font-medium leading-none ring-1 ring-inset",
        TONE_CLASSES[resolvedTone],
        className
      )}
    >
      {dot && <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", DOT_CLASSES[resolvedTone])} aria-hidden="true" />}
      {typeof children === "string" ? children.replace(/_/g, " ") : children}
    </span>
  );
}
