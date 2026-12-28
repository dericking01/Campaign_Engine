import { forwardRef, useId } from "react";
import { Check } from "lucide-react";
import { cn } from "@/lib/cn";

interface CheckboxProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "type"> {
  label?: React.ReactNode;
  description?: React.ReactNode;
}

const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(({ label, description, id, className, disabled, ...props }, ref) => {
  const autoId = useId();
  const checkboxId = id ?? autoId;
  return (
    <label
      htmlFor={checkboxId}
      className={cn("inline-flex select-none items-start gap-2.5", disabled ? "cursor-not-allowed opacity-60" : "cursor-pointer")}
    >
      <span className="relative mt-[1px] inline-flex h-[18px] w-[18px] shrink-0 items-center justify-center">
        <input
          ref={ref}
          id={checkboxId}
          type="checkbox"
          disabled={disabled}
          className={cn(
            "peer h-[18px] w-[18px] cursor-pointer appearance-none rounded-[5px] border border-line-strong bg-surface transition-colors",
            "checked:border-accent checked:bg-accent disabled:cursor-not-allowed",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-2 focus-visible:ring-offset-surface",
            className
          )}
          {...props}
        />
        <Check
          className="pointer-events-none absolute h-3 w-3 text-accent-fg opacity-0 transition-opacity peer-checked:opacity-100"
          strokeWidth={3}
          aria-hidden="true"
        />
      </span>
      {(label || description) && (
        <span className="min-w-0">
          {label && <span className="block text-[13.5px] leading-[20px] text-ink">{label}</span>}
          {description && <span className="mt-0.5 block text-[12.5px] text-ink-faint">{description}</span>}
        </span>
      )}
    </label>
  );
});
Checkbox.displayName = "Checkbox";

export { Checkbox };
