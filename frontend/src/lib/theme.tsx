"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";

export type ThemeMode = "light" | "dark" | "system";
export const THEME_STORAGE_KEY = "lumen-theme";

/** Light is the default when nothing is stored. Runs inline in <head> before first paint (see app/layout.tsx), so the
 * right theme class is on <html> before any pixels render - no flash. Kept
 * dependency-free and tolerant of blocked storage. */
export const THEME_INIT_SCRIPT = `(function(){try{var m=localStorage.getItem("${THEME_STORAGE_KEY}");if(m!=="dark"&&m!=="system")m="light";var d=m==="dark"||(m==="system"&&window.matchMedia("(prefers-color-scheme: dark)").matches);var r=document.documentElement;r.classList.toggle("dark",d);r.dataset.theme=m;}catch(e){}})();`;

interface ThemeState {
  mode: ThemeMode;
  resolved: "light" | "dark";
  setMode: (m: ThemeMode) => void;
  toggle: () => void;
}

const ThemeContext = createContext<ThemeState | null>(null);

function systemPrefersDark(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function readStoredMode(): ThemeMode {
  if (typeof window === "undefined") return "system";
  try {
    const m = window.localStorage.getItem(THEME_STORAGE_KEY);
    return m === "dark" || m === "system" ? m : "light";
  } catch {
    return "light";
  }
}

function apply(mode: ThemeMode): "light" | "dark" {
  const dark = mode === "dark" || (mode === "system" && systemPrefersDark());
  const root = document.documentElement;
  root.classList.toggle("dark", dark);
  root.dataset.theme = mode;
  return dark ? "dark" : "light";
}

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [mode, setModeState] = useState<ThemeMode>("light");
  const [resolved, setResolved] = useState<"light" | "dark">("light");

  useEffect(() => {
    const m = readStoredMode();
    setModeState(m);
    setResolved(apply(m));
  }, []);

  // Follow the OS while in System mode.
  useEffect(() => {
    if (mode !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => setResolved(apply("system"));
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [mode]);

  const setMode = useCallback((m: ThemeMode) => {
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, m);
    } catch {
      /* storage blocked: the choice still applies for this page view */
    }
    setModeState(m);
    setResolved(apply(m));
  }, []);

  const toggle = useCallback(() => {
    setMode(document.documentElement.classList.contains("dark") ? "light" : "dark");
  }, [setMode]);

  return <ThemeContext.Provider value={{ mode, resolved, setMode, toggle }}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeState {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used within ThemeProvider");
  return ctx;
}
