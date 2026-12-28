"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/services/api";

const FOCUSABLE =
  'a[href], area[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), [contenteditable="true"]';

export function focusableIn(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (el) => !el.hasAttribute("inert") && el.getClientRects().length > 0
  );
}

// Active traps, innermost last: only the topmost overlay handles Tab, so a
// confirm dialog opened from a drawer keeps focus.
const trapStack: number[] = [];
let trapSeq = 0;

/** Keeps Tab / Shift+Tab inside `ref` while active, moves focus in on open
 * (first [data-autofocus] element, else the first focusable, else the
 * container) and restores it to the previously focused element on close. */
export function useFocusTrap(ref: React.RefObject<HTMLElement>, active: boolean) {
  useEffect(() => {
    if (!active) return;
    // Overlays render through a Portal that mounts its children one render
    // after opening, so the panel may not exist yet: attach once it does.
    let detach: (() => void) | undefined;
    let wait = 0;
    let tries = 0;
    const attach = () => {
      if (ref.current) detach = install(ref.current);
      else if (tries++ < 60) wait = requestAnimationFrame(attach);
    };
    attach();
    return () => {
      cancelAnimationFrame(wait);
      detach?.();
    };
  }, [active, ref]);
}

function install(root: HTMLElement): () => void {
  const previouslyFocused = document.activeElement as HTMLElement | null;
  const initial =
    root.querySelector<HTMLElement>("[data-autofocus]") ?? focusableIn(root)[0] ?? root;
  // Defer so the element is laid out (animations, portals).
  const raf = requestAnimationFrame(() => initial.focus({ preventScroll: true }));
  const trapId = ++trapSeq;
  trapStack.push(trapId);

  function onKeyDown(e: KeyboardEvent) {
    if (e.key !== "Tab" || trapStack[trapStack.length - 1] !== trapId) return;
    const items = focusableIn(root);
    if (items.length === 0) {
      e.preventDefault();
      root.focus();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const current = document.activeElement;
    if (e.shiftKey && (current === first || !root.contains(current))) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && (current === last || !root.contains(current))) {
      e.preventDefault();
      first.focus();
    }
  }
  document.addEventListener("keydown", onKeyDown);
  return () => {
    cancelAnimationFrame(raf);
    document.removeEventListener("keydown", onKeyDown);
    const i = trapStack.indexOf(trapId);
    if (i >= 0) trapStack.splice(i, 1);
    if (previouslyFocused && document.contains(previouslyFocused)) previouslyFocused.focus({ preventScroll: true });
  };
}

/** Locks page scroll while an overlay is open (stacked overlays share one lock). */
let scrollLocks = 0;
export function useScrollLock(active: boolean) {
  useEffect(() => {
    if (!active) return;
    scrollLocks += 1;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      scrollLocks -= 1;
      if (scrollLocks === 0) document.body.style.overflow = prev;
    };
  }, [active]);
}

/** JSON value persisted in localStorage. Reads after mount (SSR-safe). */
export function usePersistentState<T>(key: string, initial: T): [T, (v: T | ((prev: T) => T)) => void] {
  const [value, setValue] = useState<T>(initial);
  const loaded = useRef(false);
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(key);
      if (raw != null) setValue(JSON.parse(raw) as T);
    } catch {
      /* ignore corrupt or blocked storage */
    }
    loaded.current = true;
  }, [key]);
  const set = useCallback(
    (v: T | ((prev: T) => T)) => {
      setValue((prev) => {
        const next = typeof v === "function" ? (v as (p: T) => T)(prev) : v;
        try {
          window.localStorage.setItem(key, JSON.stringify(next));
        } catch {
          /* ignore */
        }
        return next;
      });
    },
    [key]
  );
  return [value, set];
}

export interface Resource<T> {
  data: T | null;
  error: ApiError | Error | null;
  loading: boolean;
  /** Refetch; keeps the current data visible while loading. */
  reload: () => void;
  setData: (d: T | null) => void;
}

/** Fetches with `fn` whenever `deps` change; optional polling. A failed
 * poll keeps the last good data and exposes the error. */
export function useResource<T>(
  fn: (() => Promise<T>) | null,
  deps: React.DependencyList,
  opts: { intervalMs?: number } = {}
): Resource<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [loading, setLoading] = useState<boolean>(!!fn);
  const [tick, setTick] = useState(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;

  useEffect(() => {
    const f = fnRef.current;
    if (!f) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    f()
      .then((d) => {
        if (cancelled) return;
        setData(d);
        setError(null);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  useEffect(() => {
    if (!opts.intervalMs || !fnRef.current) return;
    const t = setInterval(() => {
      const f = fnRef.current;
      if (!f || document.visibilityState === "hidden") return;
      f()
        .then((d) => {
          setData(d);
          setError(null);
        })
        .catch((e: unknown) => setError(e instanceof Error ? e : new Error(String(e))));
    }, opts.intervalMs);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opts.intervalMs, ...deps]);

  const reload = useCallback(() => setTick((n) => n + 1), []);
  return { data, error, loading, reload, setData };
}

/** Debounced copy of a value. */
export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Message text for an unknown error (ApiError carries the server detail). */
export function errorMessage(err: unknown, fallback = "Request failed"): string {
  if (err instanceof ApiError) return err.message || fallback;
  if (err instanceof Error) return err.message || fallback;
  return fallback;
}
