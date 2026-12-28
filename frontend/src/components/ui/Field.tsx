import { cn } from "@/lib/cn";

/** Label + control + hint/error wrapper shared by every form control. */
export function Field({
  id,
  label,
  hint,
  error,
  required,
  children,
  className,
  labelAction,
}: {
  id: string;
  label?: React.ReactNode;
  hint?: React.ReactNode;
  error?: React.ReactNode;
  required?: boolean;
  children: React.ReactNode;
  className?: string;
  labelAction?: React.ReactNode;
}) {
  return (
    <div className={cn("w-full", className)}>
      {(label || labelAction) && (
        <div className="mb-1.5 flex items-baseline justify-between gap-2">
          {label && (
            <label htmlFor={id} className="block text-[13px] font-medium text-ink-muted">
              {label}
              {required && <span className="ml-0.5 text-danger" aria-hidden="true">*</span>}
            </label>
          )}
          {labelAction}
        </div>
      )}
      {children}
      {error ? (
        <p id={`${id}-error`} className="mt-1.5 text-[12.5px] text-danger-ink">
          {error}
        </p>
      ) : hint ? (
        <p id={`${id}-hint`} className="mt-1.5 text-[12.5px] text-ink-faint">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

export const controlBase =
  "w-full rounded-lg border bg-surface text-ink placeholder:text-ink-faint shadow-[inset_0_1px_1px_rgb(var(--shadow)/0.04)] " +
  "transition-[border-color,box-shadow] duration-150 ease-out " +
  "focus:outline-none focus:border-focus focus:ring-[3px] focus:ring-focus/20 " +
  "disabled:cursor-not-allowed disabled:bg-surface-sunken disabled:text-ink-faint";

export function controlBorder(error?: unknown) {
  return error ? "border-danger/60 focus:border-danger focus:ring-danger/20" : "border-line-strong hover:border-ink-faint/60";
}
