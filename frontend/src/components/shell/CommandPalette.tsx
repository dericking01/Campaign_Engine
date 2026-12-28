"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { CalendarPlus, CornerDownLeft, FilePlus2, LogOut, Monitor, Moon, Plus, Radar, Search, SunMedium, SunMoon } from "lucide-react";
import { useAuth } from "@/features/auth/AuthProvider";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/cn";
import { Kbd } from "@/components/ui";
import { Portal, useOverlay } from "@/components/ui/Overlay";
import { NAV_GROUPS, PROFILE_ITEM } from "./nav";

interface Command {
  id: string;
  group: "Actions" | "Go to" | "Preferences";
  label: string;
  hint?: string;
  icon: React.ElementType;
  keywords?: string;
  run: () => void;
}

/** Global search / command palette (Ctrl/⌘+K). Every navigation target
 * is a real page; actions open real forms via query params the pages
 * handle (?new=1). Combobox + listbox semantics, arrow keys to move. */
export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const { can, logout } = useAuth();
  const { setMode, toggle } = useTheme();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const panelRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const id = useId();
  useOverlay(open, onClose, panelRef);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActive(0);
    }
  }, [open]);

  const commands = useMemo<Command[]>(() => {
    const go = (href: string) => () => router.push(href);
    const list: Command[] = [];
    if (can("campaign:create")) list.push({ id: "new-campaign", group: "Actions", label: "New campaign", icon: Plus, keywords: "create", run: go("/campaigns?new=1") });
    list.push({ id: "new-template", group: "Actions", label: "New message template", icon: FilePlus2, keywords: "create sms content", run: go("/templates?new=1") });
    list.push({ id: "new-plan", group: "Actions", label: "New campaign plan", icon: CalendarPlus, keywords: "create planner calendar", run: go("/planner?new=1") });
    list.push({ id: "run-monitor", group: "Actions", label: "Open the run monitor", icon: Radar, keywords: "execution live runs", run: go("/runs") });
    for (const g of NAV_GROUPS)
      for (const item of g.items) {
        if (item.permission && !can(item.permission)) continue;
        list.push({ id: `nav-${item.href}`, group: "Go to", label: item.label, hint: g.label, icon: item.icon, keywords: item.keywords, run: go(item.href) });
      }
    list.push({ id: "nav-profile", group: "Go to", label: PROFILE_ITEM.label, hint: "Account", icon: PROFILE_ITEM.icon, keywords: PROFILE_ITEM.keywords, run: go("/profile") });
    list.push({ id: "theme-toggle", group: "Preferences", label: "Toggle light / dark theme", icon: SunMoon, keywords: "dark mode appearance", run: toggle });
    list.push({ id: "theme-light", group: "Preferences", label: "Use light theme", icon: SunMedium, keywords: "appearance", run: () => setMode("light") });
    list.push({ id: "theme-dark", group: "Preferences", label: "Use dark theme", icon: Moon, keywords: "appearance", run: () => setMode("dark") });
    list.push({ id: "theme-system", group: "Preferences", label: "Match system theme", icon: Monitor, keywords: "appearance auto", run: () => setMode("system") });
    list.push({ id: "sign-out", group: "Preferences", label: "Sign out", icon: LogOut, keywords: "logout", run: logout });
    return list;
  }, [can, router, toggle, setMode, logout]);

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    const terms = q.split(/\s+/);
    return commands.filter((c) => {
      const hay = `${c.label} ${c.hint ?? ""} ${c.keywords ?? ""} ${c.group}`.toLowerCase();
      return terms.every((t) => hay.includes(t));
    });
  }, [commands, query]);

  useEffect(() => setActive(0), [query]);
  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function runAt(i: number) {
    const c = results[i];
    if (!c) return;
    onClose();
    c.run();
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => (results.length ? (a + 1) % results.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => (results.length ? (a - 1 + results.length) % results.length : 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      runAt(active);
    } else if (e.key === "Home" && e.ctrlKey) {
      setActive(0);
    }
  }

  if (!open) return null;
  let lastGroup = "";
  return (
    <Portal>
      <div className="fixed inset-0 z-[85] flex items-start justify-center p-3 pt-[12vh] sm:p-4 sm:pt-[14vh]">
        <div className="absolute inset-0 animate-fade-in bg-brand-950/40 backdrop-blur-[3px] dark:bg-black/60" onClick={onClose} aria-hidden="true" />
        <div
          ref={panelRef}
          role="dialog"
          aria-modal="true"
          aria-label="Command palette"
          className="glass relative w-full max-w-xl animate-scale-in overflow-hidden rounded-2xl border border-line shadow-lifted"
        >
          <div className="flex items-center gap-3 border-b border-line px-4">
            <Search className="h-[18px] w-[18px] shrink-0 text-ink-faint" aria-hidden="true" />
            <input
              data-autofocus
              role="combobox"
              aria-expanded="true"
              aria-controls={`${id}-list`}
              aria-activedescendant={results[active] ? `${id}-opt-${results[active].id}` : undefined}
              aria-autocomplete="list"
              aria-label="Search pages and actions"
              placeholder="Search pages and actions…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onKeyDown}
              className="h-14 w-full bg-transparent text-[15px] text-ink placeholder:text-ink-faint focus:outline-none"
            />
            <Kbd>Esc</Kbd>
          </div>
          <ul ref={listRef} id={`${id}-list`} role="listbox" aria-label="Results" className="scrollbar-thin max-h-[min(420px,60vh)] overflow-y-auto p-2">
            {results.length === 0 && <li className="px-3 py-8 text-center text-[13.5px] text-ink-muted">No matches for “{query}”.</li>}
            {results.map((c, i) => {
              const header = c.group !== lastGroup ? c.group : null;
              lastGroup = c.group;
              const Icon = c.icon;
              return (
                <li key={c.id} role="presentation">
                  {header && <p className="px-3 pb-1 pt-2.5 text-[11px] font-semibold uppercase tracking-wider text-ink-faint">{header}</p>}
                  <div
                    id={`${id}-opt-${c.id}`}
                    role="option"
                    aria-selected={i === active}
                    data-index={i}
                    onMouseMove={() => setActive(i)}
                    onClick={() => runAt(i)}
                    className={cn(
                      "flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2.5 text-[13.5px]",
                      i === active ? "bg-accent-soft text-accent-ink" : "text-ink"
                    )}
                  >
                    <Icon className={cn("h-4 w-4 shrink-0", i === active ? "text-accent-ink" : "text-ink-faint")} aria-hidden="true" />
                    <span className="flex-1 truncate">{c.label}</span>
                    {c.hint && <span className="text-[12px] text-ink-faint">{c.hint}</span>}
                    {i === active && <CornerDownLeft className="h-3.5 w-3.5 opacity-70" aria-hidden="true" />}
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="flex items-center gap-4 border-t border-line px-4 py-2 text-[11.5px] text-ink-faint">
            <span className="flex items-center gap-1"><Kbd>↑</Kbd><Kbd>↓</Kbd> navigate</span>
            <span className="flex items-center gap-1"><Kbd>↵</Kbd> open</span>
          </div>
        </div>
      </div>
    </Portal>
  );
}
