"use client";

import { forwardRef, useId } from "react";
import { cn } from "@/lib/cn";
import { Field, controlBase, controlBorder } from "./Field";

export interface TextareaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: React.ReactNode;
  error?: string;
  hint?: React.ReactNode;
  labelAction?: React.ReactNode;
  wrapperClassName?: string;
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(
  ({ className, label, error, hint, id, labelAction, wrapperClassName, required, rows = 3, ...props }, ref) => {
    const autoId = useId();
    const tid = id ?? autoId;
    return (
      <Field id={tid} label={label} hint={hint} error={error} required={required} labelAction={labelAction} className={wrapperClassName}>
        <textarea
          ref={ref}
          id={tid}
          rows={rows}
          required={required}
          aria-invalid={!!error || undefined}
          aria-describedby={error ? `${tid}-error` : hint ? `${tid}-hint` : undefined}
          className={cn(controlBase, controlBorder(error), "px-3.5 py-2.5 text-[14px] leading-relaxed", className)}
          {...props}
        />
      </Field>
    );
  }
);
Textarea.displayName = "Textarea";
