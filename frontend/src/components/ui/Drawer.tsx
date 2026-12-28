"use client";

import { useId, useRef } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/cn";
import { Button } from "./Button";
import { Portal, useOverlay } from "./Overlay";

const WIDTHS = { sm: "sm:max-w-md", md: "sm:max-w-xl", lg: "sm:max-w-3xl", xl: "sm:max-w-5xl" } as const;

/** Side panel on tablet/desktop, bottom sheet on phones. Focus-trapped,
 * Escape closes, focus returns to the trigger. */
export function Drawer({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  width = "md",
  side = "right",
  headerAction,
  "data-testid": testId,
}: {
  open: boolean;
  onClose: () => void;
  title: React.ReactNode;
  description?: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
  width?: keyof typeof WIDTHS;
  side?: "right" | "left";
  headerAction?: React.ReactNode;
  "data-testid"?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useOverlay(open, onClose, ref);
  if (!open) return null;
  return (
    <Portal>
      <div className="fixed inset-0 z-[75]">
        <div
          className="absolute inset-0 animate-fade-in bg-brand-950/40 backdrop-blur-[2px] dark:bg-black/55"
          onClick={onClose}
          aria-hidden="true"
        />
        <div
          ref={ref}
          role="dialog"
          aria-modal="true"
          aria-labelledby={`${id}-title`}
          tabIndex={-1}
          data-testid={testId}
          className={cn(
            "absolute flex flex-col border-line bg-surface-raised shadow-lifted outline-none",
            // phone: bottom sheet
            "inset-x-0 bottom-0 max-h-[92vh] animate-sheet-up rounded-t-2xl border-t",
            // tablet+: full-height side panel
            "sm:inset-y-0 sm:bottom-auto sm:h-full sm:max-h-none sm:w-full sm:rounded-none sm:border-t-0",
            side === "right"
              ? "sm:left-auto sm:right-0 sm:animate-slide-in-right sm:border-l"
              : "sm:left-0 sm:right-auto sm:animate-slide-in-left sm:border-r",
            WIDTHS[width]
          )}
        >
          <div className="mx-auto mt-2 h-1 w-10 rounded-full bg-line-strong sm:hidden" aria-hidden="true" />
          <div className="flex items-start gap-3 border-b border-line px-5 py-4 sm:px-6">
            <div className="min-w-0 flex-1">
              <h2 id={`${id}-title`} className="truncate text-[16px] font-semibold tracking-tight text-ink">
                {title}
              </h2>
              {description && <div className="mt-0.5 text-[13px] text-ink-muted">{description}</div>}
            </div>
            {headerAction}
            <Button variant="ghost" size="icon-sm" aria-label="Close panel" onClick={onClose} className="-mr-2">
              <X className="h-4 w-4" />
            </Button>
          </div>
          <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-6">{children}</div>
          {footer && (
            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line bg-surface-subtle/70 px-5 py-3.5 sm:px-6">
              {footer}
            </div>
          )}
        </div>
      </div>
    </Portal>
  );
}
