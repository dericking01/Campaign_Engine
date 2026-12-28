import { forwardRef, useId } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/cn";
import { Field, controlBase, controlBorder } from "./Field";

export interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, "size"> {
  label?: React.ReactNode;
  hint?: React.ReactNode;
  error?: string;
  size?: "sm" | "md";
  wrapperClassName?: string;
}

const Select = forwardRef<HTMLSelectElement, SelectProps>(
  ({ className, label, hint, error, id, children, size = "md", wrapperClassName, required, ...props }, ref) => {
    const autoId = useId();
    const selectId = id ?? autoId;
    return (
      <Field id={selectId} label={label} hint={hint} error={error} required={required} className={wrapperClassName}>
        <div className="relative">
          <select
            ref={ref}
            id={selectId}
            required={required}
            aria-invalid={!!error || undefined}
            aria-describedby={error ? `${selectId}-error` : hint ? `${selectId}-hint` : undefined}
            className={cn(
              controlBase,
              controlBorder(error),
              "appearance-none pr-9",
              size === "sm" ? "h-9 px-3 text-[13.5px]" : "h-11 px-3.5 text-[14.5px]",
              className
            )}
            {...props}
          >
            {children}
          </select>
          <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" aria-hidden="true" />
        </div>
      </Field>
    );
  }
);
Select.displayName = "Select";

export { Select };
