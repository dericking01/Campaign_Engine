"use client";

import { createContext, useCallback, useContext, useId, useRef, useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { Button } from "./Button";
import { Portal, useOverlay } from "./Overlay";

const SIZES = { sm: "max-w-md", md: "max-w-lg", lg: "max-w-2xl", xl: "max-w-4xl" } as const;

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: React.ReactNode;
  description?: React.ReactNode;
  children?: React.ReactNode;
  footer?: React.ReactNode;
  size?: keyof typeof SIZES;
  /** alertdialog for confirmations that interrupt the user. */
  role?: "dialog" | "alertdialog";
  dismissible?: boolean;
  icon?: React.ReactNode;
  className?: string;
}

export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = "md",
  role = "dialog",
  dismissible = true,
  icon,
  className,
}: DialogProps) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useOverlay(open, onClose, ref, dismissible);
  if (!open) return null;
  return (
    <Portal>
      <div className="fixed inset-0 z-[80] flex items-end justify-center p-0 sm:items-center sm:p-4">
        <div
          className="absolute inset-0 animate-fade-in bg-brand-950/45 backdrop-blur-[3px] dark:bg-black/60"
          onClick={dismissible ? onClose : undefined}
          aria-hidden="true"
        />
        <div
          ref={ref}
          role={role}
          aria-modal="true"
          aria-labelledby={`${id}-title`}
          aria-describedby={description ? `${id}-desc` : undefined}
          tabIndex={-1}
          className={cn(
            "relative flex max-h-[92vh] w-full flex-col overflow-hidden rounded-t-2xl border border-line bg-surface-raised shadow-lifted outline-none",
            "animate-sheet-up sm:animate-scale-in sm:rounded-2xl",
            SIZES[size],
            className
          )}
        >
          <div className="flex items-start gap-3 px-6 pb-2 pt-5">
            {icon && <div className="mt-0.5 shrink-0">{icon}</div>}
            <div className="min-w-0 flex-1">
              <h2 id={`${id}-title`} className="text-[16px] font-semibold tracking-tight text-ink">
                {title}
              </h2>
              {description && (
                <div id={`${id}-desc`} className="mt-1 text-[13.5px] leading-relaxed text-ink-muted">
                  {description}
                </div>
              )}
            </div>
            {dismissible && (
              <Button variant="ghost" size="icon-sm" aria-label="Close dialog" onClick={onClose} className="-mr-2 -mt-1">
                <X className="h-4 w-4" />
              </Button>
            )}
          </div>
          {children && <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-6 py-3">{children}</div>}
          {footer && (
            <div className="flex flex-col-reverse gap-2 border-t border-line bg-surface-subtle/70 px-6 py-3.5 sm:flex-row sm:justify-end">
              {footer}
            </div>
          )}
        </div>
      </div>
    </Portal>
  );
}

export interface ConfirmOptions {
  title: React.ReactNode;
  description?: React.ReactNode;
  /** Extra content (e.g. a bullet list of consequences). */
  body?: React.ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "default" | "danger";
  /** User must type this exact text to enable the confirm button. */
  typeToConfirm?: string;
  /** Optional free-text reason collected before confirming. */
  reason?: { label: string; required?: boolean; placeholder?: string };
}

/** Confirmation for destructive or irreversible actions. Resolves to the
 * entered reason (or "") on confirm, null on cancel. */
export function ConfirmDialog({
  open,
  options,
  onResolve,
}: {
  open: boolean;
  options: ConfirmOptions | null;
  onResolve: (value: string | null) => void;
}) {
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");
  const close = () => {
    setTyped("");
    setReason("");
    onResolve(null);
  };
  if (!options) return null;
  const danger = options.tone === "danger";
  const blocked =
    (options.typeToConfirm != null && typed.trim() !== options.typeToConfirm) ||
    (options.reason?.required && !reason.trim());
  return (
    <Dialog
      open={open}
      onClose={close}
      role="alertdialog"
      size="sm"
      title={options.title}
      description={options.description}
      icon={
        <span
          className={cn(
            "flex h-9 w-9 items-center justify-center rounded-full",
            danger ? "bg-danger-soft text-danger-ink" : "bg-warning-soft text-warning-ink"
          )}
        >
          <AlertTriangle className="h-[18px] w-[18px]" aria-hidden="true" />
        </span>
      }
      footer={
        <>
          <Button variant="outline" onClick={close}>
            {options.cancelLabel ?? "Go back"}
          </Button>
          <Button
            variant={danger ? "danger-solid" : "primary"}
            disabled={!!blocked}
            onClick={() => {
              const r = reason;
              setTyped("");
              setReason("");
              onResolve(r);
            }}
          >
            {options.confirmLabel ?? "Confirm"}
          </Button>
        </>
      }
    >
      {(options.body || options.typeToConfirm || options.reason) && (
        <div className="space-y-3 pb-2 text-[13.5px] text-ink-muted">
          {options.body}
          {options.reason && (
            <label className="block">
              <span className="mb-1.5 block text-[13px] font-medium text-ink-muted">
                {options.reason.label}
                {options.reason.required && <span className="ml-0.5 text-danger">*</span>}
              </span>
              <textarea
                data-autofocus
                rows={2}
                value={reason}
                placeholder={options.reason.placeholder}
                onChange={(e) => setReason(e.target.value)}
                className="w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-[13.5px] text-ink focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20"
              />
            </label>
          )}
          {options.typeToConfirm && (
            <label className="block">
              <span className="mb-1.5 block text-[13px] text-ink-muted">
                Type <b className="font-mono text-ink">{options.typeToConfirm}</b> to confirm
              </span>
              <input
                data-autofocus={options.reason ? undefined : true}
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                className="h-10 w-full rounded-lg border border-line-strong bg-surface px-3 font-mono text-[13.5px] text-ink focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20"
              />
            </label>
          )}
        </div>
      )}
    </Dialog>
  );
}

type ConfirmFn = (o: ConfirmOptions) => Promise<string | null>;
const ConfirmContext = createContext<ConfirmFn | null>(null);

/** Hosts one ConfirmDialog and exposes `useConfirm()`. */
export function ConfirmProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ options: ConfirmOptions; resolve: (v: string | null) => void } | null>(null);
  const confirm = useCallback<ConfirmFn>(
    (options) => new Promise<string | null>((resolve) => setState({ options, resolve })),
    []
  );
  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      <ConfirmDialog
        open={!!state}
        options={state?.options ?? null}
        onResolve={(v) => {
          state?.resolve(v);
          setState(null);
        }}
      />
    </ConfirmContext.Provider>
  );
}

/** `const confirm = useConfirm(); if ((await confirm({...})) === null) return;` */
export function useConfirm(): ConfirmFn {
  const ctx = useContext(ConfirmContext);
  if (!ctx) throw new Error("useConfirm must be used within ConfirmProvider");
  return ctx;
}
