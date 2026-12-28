"use client";

import { useEffect, useRef, useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ChevronsLeft, ChevronsRight, LogOut, Menu as MenuIcon, Search, UserRound, X } from "lucide-react";
import { useAuth } from "@/features/auth/AuthProvider";
import { cn } from "@/lib/cn";
import { usePersistentState } from "@/lib/hooks";
import { ConfirmProvider, Kbd, Menu } from "@/components/ui";
import { Portal, useOverlay } from "@/components/ui/Overlay";
import { NAV_GROUPS, isActive } from "@/components/shell/nav";
import { BreadcrumbProvider, Breadcrumbs } from "@/components/shell/Breadcrumbs";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { ThemeMenu } from "@/components/shell/ThemeMenu";

function initialsOf(name: string | null | undefined, email: string): string {
  if (name?.trim()) {
    const parts = name.trim().split(/\s+/);
    return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || email.slice(0, 2).toUpperCase();
  }
  return email.split("@")[0].slice(0, 2).toUpperCase();
}

function LogoMark({ collapsed }: { collapsed?: boolean }) {
  return (
    <Link href="/" className="focus-ring flex min-w-0 items-center gap-2.5 rounded-lg" aria-label="AfyaCall Campaign Engine home">
      <span className="flex h-9 shrink-0 items-center rounded-lg bg-white px-2 shadow-soft ring-1 ring-black/5">
        <Image src="/afyacall-logo.png" alt="" width={96} height={36} className={cn("h-5 w-auto", collapsed && "max-w-[22px] object-cover object-left")} priority />
      </span>
      {!collapsed && (
        <span className="min-w-0 leading-tight">
          <span className="block truncate text-[13px] font-semibold text-ink">Campaign Engine</span>
          <span className="block text-[11px] text-ink-faint">Control plane</span>
        </span>
      )}
    </Link>
  );
}

function SidebarNav({ collapsed, onNavigate }: { collapsed: boolean; onNavigate?: () => void }) {
  const pathname = usePathname();
  const { can } = useAuth();
  return (
    <nav aria-label="Main" className="scrollbar-thin flex-1 overflow-y-auto overflow-x-hidden px-3 py-3">
      {NAV_GROUPS.map((g) => {
        const items = g.items.filter((i) => !i.permission || can(i.permission));
        if (!items.length) return null;
        return (
          <div key={g.label} className="mb-4 last:mb-0">
            {collapsed ? (
              <div className="mx-auto mb-2 h-px w-6 bg-line" aria-hidden="true" />
            ) : (
              <p className="mb-1.5 px-3 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-ink-faint">{g.label}</p>
            )}
            <ul className="space-y-0.5">
              {items.map((item) => {
                const active = isActive(pathname, item.href);
                const Icon = item.icon;
                return (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      onClick={onNavigate}
                      aria-current={active ? "page" : undefined}
                      title={collapsed ? item.label : undefined}
                      className={cn(
                        "focus-ring group relative flex items-center gap-3 rounded-lg text-[13.5px] font-medium transition-colors",
                        collapsed ? "mx-auto h-10 w-10 justify-center" : "px-3 py-2",
                        active
                          ? "bg-accent-soft text-accent-ink"
                          : "text-ink-muted hover:bg-surface-sunken hover:text-ink"
                      )}
                    >
                      {active && (
                        <span className="absolute -left-3 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-r-full bg-highlight" aria-hidden="true" />
                      )}
                      <Icon
                        className={cn("h-[18px] w-[18px] shrink-0", active ? "text-accent-ink" : "text-ink-faint group-hover:text-ink-muted")}
                        aria-hidden="true"
                      />
                      {collapsed ? <span className="sr-only">{item.label}</span> : <span className="truncate">{item.label}</span>}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </nav>
  );
}

function UserMenu() {
  const { user, logout } = useAuth();
  const router = useRouter();
  if (!user) return null;
  return (
    <Menu
      label="Account"
      items={[
        {
          type: "label",
          label: (
            <span className="block normal-case tracking-normal">
              <span className="block truncate text-[13px] font-semibold text-ink">{user.full_name || user.email}</span>
              <span className="block truncate text-[12px] font-normal text-ink-faint">{user.role.replace(/_/g, " ")}</span>
            </span>
          ),
        },
        { type: "separator" },
        { label: "My profile", icon: <UserRound />, onSelect: () => router.push("/profile") },
        { label: "Sign out", icon: <LogOut />, danger: true, onSelect: logout },
      ]}
      trigger={(p) => (
        <button
          {...p}
          type="button"
          aria-label="Account menu"
          className="focus-ring flex items-center gap-2 rounded-full p-0.5 pr-0.5 transition-colors hover:bg-surface-sunken sm:pr-2.5"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-brand-500 to-brand-800 text-[12px] font-semibold text-white ring-2 ring-surface">
            {initialsOf(user.full_name, user.email)}
          </span>
          <span className="hidden max-w-[140px] truncate text-[13px] font-medium text-ink md:block">{user.full_name || user.email}</span>
        </button>
      )}
    />
  );
}

function MobileDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useOverlay(open, onClose, ref);
  if (!open) return null;
  return (
    <Portal>
      <div className="fixed inset-0 z-[70] lg:hidden">
        <div className="absolute inset-0 animate-fade-in bg-brand-950/40 backdrop-blur-[2px] dark:bg-black/60" onClick={onClose} aria-hidden="true" />
        <div
          ref={ref}
          role="dialog"
          aria-modal="true"
          aria-label="Navigation"
          className="absolute inset-y-0 left-0 flex w-72 max-w-[85vw] animate-slide-in-left flex-col border-r border-line bg-surface shadow-lifted"
        >
          <div className="flex h-16 shrink-0 items-center justify-between px-4">
            <LogoMark />
            <button
              type="button"
              onClick={onClose}
              aria-label="Close menu"
              className="focus-ring flex h-9 w-9 items-center justify-center rounded-lg text-ink-muted hover:bg-surface-sunken"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
          <SidebarNav collapsed={false} onNavigate={onClose} />
        </div>
      </div>
    </Portal>
  );
}

export default function NavShell({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = usePersistentState<boolean>("lumen-sidebar-collapsed", false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const pathname = usePathname();

  useEffect(() => setMobileOpen(false), [pathname]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <ConfirmProvider>
      <BreadcrumbProvider>
        <a
          href="#main"
          className="focus-ring sr-only z-[100] rounded-lg bg-surface px-3 py-2 text-[13px] font-medium text-ink shadow-lifted focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
        >
          Skip to content
        </a>
        <div className="min-h-screen lg:flex">
          {/* Desktop sidebar */}
          <aside
            className={cn(
              "sticky top-0 hidden h-screen shrink-0 flex-col border-r border-line bg-surface/80 backdrop-blur-sm transition-[width] duration-200 ease-out lg:flex",
              collapsed ? "w-[76px]" : "w-64"
            )}
          >
            <div className={cn("flex h-16 shrink-0 items-center", collapsed ? "justify-center px-2" : "px-4")}>
              <LogoMark collapsed={collapsed} />
            </div>
            <SidebarNav collapsed={collapsed} />
            <div className={cn("shrink-0 border-t border-line p-3", collapsed && "flex justify-center")}>
              <button
                type="button"
                onClick={() => setCollapsed((c) => !c)}
                aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
                aria-expanded={!collapsed}
                className={cn(
                  "focus-ring flex items-center gap-2 rounded-lg text-[12.5px] font-medium text-ink-muted transition-colors hover:bg-surface-sunken hover:text-ink",
                  collapsed ? "h-10 w-10 justify-center" : "w-full px-3 py-2"
                )}
              >
                {collapsed ? <ChevronsRight className="h-4 w-4" /> : <ChevronsLeft className="h-4 w-4" />}
                {!collapsed && "Collapse"}
              </button>
            </div>
          </aside>

          <div className="flex min-w-0 flex-1 flex-col">
            <header className="glass sticky top-0 z-30 border-b border-line">
              <div className="mx-auto flex h-16 max-w-[1480px] items-center gap-3 px-4 sm:px-6 lg:px-8">
                <button
                  type="button"
                  onClick={() => setMobileOpen(true)}
                  aria-label="Open menu"
                  className="focus-ring flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-line-strong text-ink-muted hover:bg-surface-sunken lg:hidden"
                >
                  <MenuIcon className="h-5 w-5" />
                </button>
                <div className="min-w-0 flex-1">
                  <Breadcrumbs />
                </div>
                <button
                  type="button"
                  onClick={() => setPaletteOpen(true)}
                  aria-label="Search or jump to (Ctrl+K)"
                  aria-keyshortcuts="Control+K Meta+K"
                  className="focus-ring flex h-9 items-center gap-2 rounded-lg border border-line-strong bg-surface/70 px-2.5 text-[13px] text-ink-faint transition-colors hover:border-ink-faint/50 hover:text-ink-muted sm:w-64"
                >
                  <Search className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span className="hidden flex-1 text-left sm:block">Search or jump to…</span>
                  <span className="hidden items-center gap-0.5 sm:flex" aria-hidden="true">
                    <Kbd>Ctrl</Kbd>
                    <Kbd>K</Kbd>
                  </span>
                </button>
                <ThemeMenu />
                <UserMenu />
              </div>
            </header>

            <main id="main" tabIndex={-1} className="min-w-0 flex-1 outline-none">
              <div className="mx-auto max-w-[1480px] px-4 py-7 sm:px-6 lg:px-8 lg:py-9">{children}</div>
            </main>
          </div>
        </div>
        <MobileDrawer open={mobileOpen} onClose={() => setMobileOpen(false)} />
        <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      </BreadcrumbProvider>
    </ConfirmProvider>
  );
}
