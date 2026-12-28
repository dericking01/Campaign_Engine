"use client";

import { useId, useState } from "react";
import { cn } from "@/lib/cn";

/** Lightweight tooltip shown on hover and keyboard focus; Escape hides it.
 * The trigger gets aria-describedby so screen readers announce it. */
export function Tooltip({
  content,
  children,
  side = "top",
  className,
}: {
  content: React.ReactNode;
  children: React.ReactElement | React.ReactNode;
  side?: "top" | "bottom" | "right";
  className?: string;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  if (!content) return <>{children}</>;
  return (
    <span
      className="relative inline-flex"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
      onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
      aria-describedby={open ? id : undefined}
    >
      {children}
      <span
        role="tooltip"
        id={id}
        className={cn(
          "pointer-events-none absolute z-[70] w-max max-w-[260px] rounded-lg border border-line bg-surface-raised px-2.5 py-1.5",
          "text-left text-[12px] font-normal normal-case leading-snug tracking-normal text-ink shadow-lifted",
          "transition-opacity duration-100",
          open ? "opacity-100" : "opacity-0",
          side === "top" && "bottom-full left-1/2 mb-2 -translate-x-1/2",
          side === "bottom" && "left-1/2 top-full mt-2 -translate-x-1/2",
          side === "right" && "left-full top-1/2 ml-2 -translate-y-1/2",
          className
        )}
      >
        {open ? content : null}
      </span>
    </span>
  );
}
