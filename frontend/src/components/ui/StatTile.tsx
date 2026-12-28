import { Ban } from "lucide-react";
import { cn } from "@/lib/cn";
import { Tooltip } from "./Tooltip";

type Tone = "default" | "success" | "warning" | "danger" | "accent";

const TONE_RING: Record<Tone, string> = {
  default: "",
  accent: "before:bg-accent",
  success: "before:bg-success",
  warning: "before:bg-warning",
  danger: "before:bg-danger",
};

/** One headline number. Pass `unavailable` (with the reason) when the
 * backend says the value cannot be computed: the tile then shows an
 * explicit "Not available" state instead of a number. */
export function StatTile({
  label,
  value,
  hint,
  icon,
  tone = "default",
  unavailable,
  definition,
  className,
  valueTestId,
  "data-testid": testId,
  size = "md",
}: {
  label: React.ReactNode;
  value: React.ReactNode;
  hint?: React.ReactNode;
  icon?: React.ReactNode;
  tone?: Tone;
  unavailable?: string | null | false;
  definition?: string;
  className?: string;
  valueTestId?: string;
  "data-testid"?: string;
  size?: "sm" | "md";
}) {
  return (
    <div
      data-testid={testId}
      className={cn(
        "relative overflow-hidden rounded-2xl border border-line bg-surface px-4 py-3.5 shadow-soft",
        tone !== "default" &&
          "before:absolute before:inset-y-3 before:left-0 before:w-[3px] before:rounded-r-full before:content-['']",
        TONE_RING[tone],
        className
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="text-[12px] font-medium leading-snug text-ink-muted">
          {definition ? (
            <Tooltip content={definition}>
              <span className="cursor-help underline decoration-line-strong decoration-dotted underline-offset-[3px]">{label}</span>
            </Tooltip>
          ) : (
            label
          )}
        </p>
        {icon && <span className="text-ink-faint [&>svg]:h-4 [&>svg]:w-4" aria-hidden="true">{icon}</span>}
      </div>
      {unavailable ? (
        <div className="mt-2">
          <p className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-muted" data-testid={valueTestId}>
            <Ban className="h-3.5 w-3.5" aria-hidden="true" /> Not available
          </p>
          <p className="mt-1 text-[11.5px] leading-snug text-ink-faint">{unavailable}</p>
        </div>
      ) : (
        <>
          <p
            data-testid={valueTestId}
            className={cn(
              "mt-1.5 font-semibold leading-none tracking-tight text-ink",
              size === "sm" ? "text-[18px]" : "text-[24px]"
            )}
          >
            {value}
          </p>
          {hint && <p className="mt-1.5 text-[11.5px] leading-snug text-ink-faint">{hint}</p>}
        </>
      )}
    </div>
  );
}
