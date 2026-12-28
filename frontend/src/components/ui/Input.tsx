"use client";

import { forwardRef, useId, useState } from "react";
import { Eye, EyeOff } from "lucide-react";
import { cn } from "@/lib/cn";
import { Field, controlBase, controlBorder } from "./Field";

export interface InputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "size"> {
  label?: React.ReactNode;
  error?: string;
  hint?: React.ReactNode;
  icon?: React.ReactNode;
  /** Element rendered inside the right edge (unit, button). */
  trailing?: React.ReactNode;
  size?: "sm" | "md";
  wrapperClassName?: string;
}

const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ className, label, error, hint, icon, trailing, id, size = "md", wrapperClassName, required, ...props }, ref) => {
    const autoId = useId();
    const inputId = id ?? autoId;
    return (
      <Field id={inputId} label={label} hint={hint} error={error} required={required} className={wrapperClassName}>
        <div className="relative">
          {icon && (
            <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-faint [&>svg]:h-[17px] [&>svg]:w-[17px]">
              {icon}
            </span>
          )}
          <input
            ref={ref}
            id={inputId}
            required={required}
            aria-invalid={!!error || undefined}
            aria-describedby={error ? `${inputId}-error` : hint ? `${inputId}-hint` : undefined}
            className={cn(
              controlBase,
              controlBorder(error),
              size === "sm" ? "h-9 px-3 text-[13.5px]" : "h-11 px-3.5 text-[14.5px]",
              icon ? "pl-10" : undefined,
              trailing ? "pr-12" : undefined,
              className
            )}
            {...props}
          />
          {trailing && <span className="absolute right-2 top-1/2 flex -translate-y-1/2 items-center">{trailing}</span>}
        </div>
      </Field>
    );
  }
);
Input.displayName = "Input";

const PasswordInput = forwardRef<HTMLInputElement, InputProps>((props, ref) => {
  const [visible, setVisible] = useState(false);
  return (
    <Input
      ref={ref}
      {...props}
      type={visible ? "text" : "password"}
      trailing={
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          aria-label={visible ? "Hide password" : "Show password"}
          aria-pressed={visible}
          className="focus-ring flex h-8 w-8 items-center justify-center rounded-md text-ink-faint transition-colors hover:text-ink"
        >
          {visible ? <EyeOff className="h-[17px] w-[17px]" /> : <Eye className="h-[17px] w-[17px]" />}
        </button>
      }
    />
  );
});
PasswordInput.displayName = "PasswordInput";

export { Input, PasswordInput };
