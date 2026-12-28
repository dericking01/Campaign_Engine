"use client";

import { useId } from "react";
import { cn } from "@/lib/cn";

/** Accessible toggle (role="switch"). Space/Enter toggle via native button. */
export function Switch({
  checked,
  onChange,
  disabled,
  label,
  description,
  id,
  size = "md",
  className,
  "data-testid": testId,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  label?: React.ReactNode;
  description?: React.ReactNode;
  id?: string;
  size?: "sm" | "md";
  className?: string;
  "data-testid"?: string;
}) {
  const autoId = useId();
  const sid = id ?? autoId;
  const track = size === "sm" ? "h-5 w-9" : "h-6 w-11";
  const knob = size === "sm" ? "h-4 w-4" : "h-5 w-5";
  const shift = size === "sm" ? "translate-x-4" : "translate-x-5";
  return (
    <div className={cn("flex items-start gap-3", className)}>
      <button
        id={sid}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={label ? `${sid}-label` : undefined}
        aria-describedby={description ? `${sid}-desc` : undefined}
        disabled={disabled}
        data-testid={testId}
        onClick={() => onChange(!checked)}
        className={cn(
          "focus-ring relative inline-flex shrink-0 items-center rounded-full p-0.5 transition-colors duration-150",
          track,
          checked ? "bg-accent" : "bg-line-strong",
          disabled && "cursor-not-allowed opacity-50"
        )}
      >
        <span
          aria-hidden="true"
          className={cn(
            "inline-block transform rounded-full bg-white shadow-soft transition-transform duration-150 dark:bg-surface-raised",
            knob,
            checked ? shift : "translate-x-0",
            checked && "dark:bg-accent-fg"
          )}
        />
      </button>
      {(label || description) && (
        <div className="min-w-0">
          {label && (
            <label id={`${sid}-label`} htmlFor={sid} className="block cursor-pointer text-[13.5px] font-medium text-ink">
              {label}
            </label>
          )}
          {description && (
            <p id={`${sid}-desc`} className="mt-0.5 text-[12.5px] text-ink-faint">
              {description}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
