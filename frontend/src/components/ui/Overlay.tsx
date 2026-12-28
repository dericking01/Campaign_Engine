"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useFocusTrap, useScrollLock } from "@/lib/hooks";

// Stack of open overlays so Escape only closes the topmost one.
const stack: number[] = [];
let nextId = 1;

export function Portal({ children }: { children: React.ReactNode }) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return mounted ? createPortal(children, document.body) : null;
}

/** Shared overlay behaviour: portal, focus trap + restore, scroll lock,
 * Escape-to-close (topmost only). Used by Dialog, Drawer and the palette. */
export function useOverlay(open: boolean, onClose: () => void, panelRef: React.RefObject<HTMLElement>, dismissible = true) {
  const idRef = useRef(0);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useFocusTrap(panelRef, open);
  useScrollLock(open);
  useEffect(() => {
    if (!open) return;
    const id = nextId++;
    idRef.current = id;
    stack.push(id);
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape" && stack[stack.length - 1] === id && dismissible) {
        e.stopPropagation();
        onCloseRef.current();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const i = stack.indexOf(id);
      if (i >= 0) stack.splice(i, 1);
    };
  }, [open, dismissible]);
}
