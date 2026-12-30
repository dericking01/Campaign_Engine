"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Check } from "lucide-react";
import { cn } from "@/lib/cn";

export type MenuEntry =
  | {
      type?: "item";
      label: React.ReactNode;
      icon?: React.ReactNode;
      onSelect: () => void;
      danger?: boolean;
      disabled?: boolean;
      hint?: React.ReactNode;
    }
  | { type: "checkbox"; label: React.ReactNode; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; keepOpen?: boolean }
  | { type: "radio"; label: React.ReactNode; icon?: React.ReactNode; checked: boolean; onSelect: () => void }
  | { type: "separator" }
  | { type: "label"; label: React.ReactNode };

/** Accessible dropdown menu: Arrow/Home/End move, Enter/Space select,
 * Escape or Tab closes, focus returns to the trigger. */
export function Menu({
  trigger,
  items,
  align = "end",
  className,
  label,
}: {
  /** Render prop for the trigger button; spread `props` onto a <button>. */
  trigger: (props: {
    ref: React.Ref<HTMLButtonElement>;
    onClick: () => void;
    onKeyDown: (e: React.KeyboardEvent) => void;
    "aria-haspopup": "menu";
    "aria-expanded": boolean;
    "aria-controls": string;
  }) => React.ReactNode;
  items: MenuEntry[];
  align?: "start" | "end";
  className?: string;
  label?: string;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  // Fixed to the viewport so a parent with overflow-hidden (a Card around a
  // short table) cannot clip it; height is capped to the space below.
  const [pos, setPos] = useState<React.CSSProperties>({});
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const focusable = () => itemRefs.current.filter((el): el is HTMLButtonElement => !!el && !el.disabled);

  useEffect(() => {
    if (!open) return;
    const raf = requestAnimationFrame(() => focusable()[0]?.focus());
    function place() {
      const t = triggerRef.current?.getBoundingClientRect();
      if (!t) return;
      const top = t.bottom + 8;
      const maxHeight = Math.max(160, window.innerHeight - top - 16);
      setPos(align === "end" ? { top, right: window.innerWidth - t.right, maxHeight } : { top, left: t.left, maxHeight });
    }
    place();
    function onDoc(e: MouseEvent) {
      if (!menuRef.current?.contains(e.target as Node) && !triggerRef.current?.contains(e.target as Node)) setOpen(false);
    }
    function onScroll(e: Event) {
      if (!menuRef.current?.contains(e.target as Node)) place();
    }
    document.addEventListener("mousedown", onDoc);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener("mousedown", onDoc);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, align]);

  function close(refocus = true) {
    setOpen(false);
    if (refocus) triggerRef.current?.focus();
  }

  function onMenuKey(e: React.KeyboardEvent) {
    const els = focusable();
    const idx = els.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "ArrowDown") {
      e.preventDefault();
      els[(idx + 1) % els.length]?.focus();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      els[(idx - 1 + els.length) % els.length]?.focus();
    } else if (e.key === "Home") {
      e.preventDefault();
      els[0]?.focus();
    } else if (e.key === "End") {
      e.preventDefault();
      els[els.length - 1]?.focus();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === "Tab") {
      close(false);
    }
  }

  let refIndex = 0;
  return (
    <div className={cn("relative inline-flex", className)}>
      {trigger({
        ref: triggerRef,
        onClick: () => setOpen((v) => !v),
        onKeyDown: (e) => {
          if (e.key === "ArrowDown" && !open) {
            e.preventDefault();
            setOpen(true);
          }
        },
        "aria-haspopup": "menu",
        "aria-expanded": open,
        "aria-controls": `${id}-menu`,
      })}
      {open && (
        <div
          ref={menuRef}
          id={`${id}-menu`}
          role="menu"
          aria-label={label}
          onKeyDown={onMenuKey}
          style={pos}
          className={cn(
            "fixed z-[60] min-w-[200px] animate-scale-in overflow-y-auto overscroll-contain rounded-xl border border-line bg-surface-raised p-1.5 shadow-lifted",
            align === "end" ? "origin-top-right" : "origin-top-left"
          )}
        >
          {items.map((it, i) => {
            if (it.type === "separator") return <div key={i} role="separator" className="my-1 h-px bg-line" />;
            if (it.type === "label")
              return (
                <div key={i} className="px-2.5 pb-1 pt-1.5 text-[11px] font-semibold uppercase tracking-wider text-ink-faint">
                  {it.label}
                </div>
              );
            const r = refIndex++;
            const setRef = (el: HTMLButtonElement | null) => {
              itemRefs.current[r] = el;
            };
            const base =
              "flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[13px] outline-none transition-colors focus-visible:bg-surface-sunken hover:bg-surface-sunken disabled:opacity-40";
            if (it.type === "checkbox")
              return (
                <button
                  key={i}
                  ref={setRef}
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={it.checked}
                  disabled={it.disabled}
                  tabIndex={-1}
                  className={cn(base, "text-ink")}
                  onClick={() => {
                    it.onChange(!it.checked);
                    if (!it.keepOpen) close();
                  }}
                >
                  <span
                    className={cn(
                      "flex h-4 w-4 items-center justify-center rounded border",
                      it.checked ? "border-accent bg-accent text-accent-fg" : "border-line-strong"
                    )}
                    aria-hidden="true"
                  >
                    {it.checked && <Check className="h-3 w-3" strokeWidth={3} />}
                  </span>
                  {it.label}
                </button>
              );
            if (it.type === "radio")
              return (
                <button
                  key={i}
                  ref={setRef}
                  type="button"
                  role="menuitemradio"
                  aria-checked={it.checked}
                  tabIndex={-1}
                  className={cn(base, "text-ink")}
                  onClick={() => {
                    it.onSelect();
                    close();
                  }}
                >
                  {it.icon && <span className="text-ink-faint [&>svg]:h-4 [&>svg]:w-4" aria-hidden="true">{it.icon}</span>}
                  <span className="flex-1">{it.label}</span>
                  {it.checked && <Check className="h-4 w-4 text-accent-ink" aria-hidden="true" />}
                </button>
              );
            return (
              <button
                key={i}
                ref={setRef}
                type="button"
                role="menuitem"
                disabled={it.disabled}
                tabIndex={-1}
                className={cn(base, it.danger ? "text-danger-ink hover:bg-danger-soft" : "text-ink")}
                onClick={() => {
                  close();
                  it.onSelect();
                }}
              >
                {it.icon && <span className="text-ink-faint [&>svg]:h-4 [&>svg]:w-4" aria-hidden="true">{it.icon}</span>}
                <span className="flex-1">{it.label}</span>
                {it.hint && <span className="text-[11.5px] text-ink-faint">{it.hint}</span>}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
