"use client";

import { forwardRef } from "react";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/cn";

type Variant = "primary" | "secondary" | "outline" | "ghost" | "danger" | "danger-solid" | "subtle";
type Size = "xs" | "sm" | "md" | "lg" | "icon" | "icon-sm";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  loading?: boolean;
  icon?: React.ReactNode;
  iconRight?: React.ReactNode;
}

const VARIANT_CLASSES: Record<Variant, string> = {
  primary:
    "bg-accent text-accent-fg shadow-soft hover:bg-accent-hover [background-image:linear-gradient(180deg,rgb(255_255_255/0.08),transparent)]",
  secondary: "bg-lime-400 text-brand-900 shadow-soft hover:bg-lime-300",
  outline:
    "border border-line-strong bg-surface text-ink shadow-soft hover:border-accent/40 hover:bg-surface-subtle",
  ghost: "bg-transparent text-ink-muted hover:bg-surface-sunken hover:text-ink",
  subtle: "bg-accent-soft text-accent-ink hover:bg-accent-soft/70",
  danger: "border border-danger/30 bg-surface text-danger-ink hover:border-danger/50 hover:bg-danger-soft",
  "danger-solid": "bg-danger text-white shadow-soft hover:bg-danger/90 dark:text-surface",
};

const SIZE_CLASSES: Record<Size, string> = {
  xs: "h-7 px-2.5 text-[12px] gap-1 rounded-md",
  sm: "h-8 px-3 text-[13px] gap-1.5 rounded-lg",
  md: "h-10 px-4 text-[14px] gap-2 rounded-lg",
  lg: "h-12 px-6 text-[15px] gap-2 rounded-xl",
  icon: "h-10 w-10 rounded-lg",
  "icon-sm": "h-8 w-8 rounded-lg",
};

const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "primary", size = "md", loading, icon, iconRight, disabled, children, type, ...props }, ref) => (
    <button
      ref={ref}
      type={type ?? "button"}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cn(
        "focus-ring relative inline-flex shrink-0 select-none items-center justify-center whitespace-nowrap font-medium",
        "transition-[background-color,border-color,color,box-shadow,transform] duration-150 ease-out active:scale-[0.98]",
        "disabled:pointer-events-none disabled:opacity-50",
        VARIANT_CLASSES[variant],
        SIZE_CLASSES[size],
        className
      )}
      {...props}
    >
      {loading ? (
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
      ) : (
        icon && <span className="shrink-0 [&>svg]:h-4 [&>svg]:w-4" aria-hidden="true">{icon}</span>
      )}
      {children}
      {iconRight && <span className="shrink-0 [&>svg]:h-4 [&>svg]:w-4" aria-hidden="true">{iconRight}</span>}
    </button>
  )
);
Button.displayName = "Button";

export { Button };
