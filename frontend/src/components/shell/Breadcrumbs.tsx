"use client";

import { createContext, useContext, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight } from "lucide-react";
import { locate } from "./nav";

type Crumb = { label: string; href?: string };

const BreadcrumbContext = createContext<{ extra: Crumb[]; setExtra: (c: Crumb[]) => void } | null>(null);

export function BreadcrumbProvider({ children }: { children: React.ReactNode }) {
  const [extra, setExtra] = useState<Crumb[]>([]);
  const pathname = usePathname();
  useEffect(() => setExtra([]), [pathname]);
  return <BreadcrumbContext.Provider value={{ extra, setExtra }}>{children}</BreadcrumbContext.Provider>;
}

/** Lets a page append contextual crumbs (e.g. the open campaign or run).
 * Pass a stable key string to avoid re-render loops. */
export function useBreadcrumbs(crumbs: Crumb[]) {
  const ctx = useContext(BreadcrumbContext);
  const key = JSON.stringify(crumbs);
  useEffect(() => {
    ctx?.setExtra(JSON.parse(key) as Crumb[]);
    return () => ctx?.setExtra([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
}

export function Breadcrumbs() {
  const pathname = usePathname();
  const ctx = useContext(BreadcrumbContext);
  const { group, item } = locate(pathname);
  const crumbs: Crumb[] = [];
  if (group) crumbs.push({ label: group });
  if (item) crumbs.push({ label: item.label, href: ctx?.extra.length ? item.href : undefined });
  crumbs.push(...(ctx?.extra ?? []));
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex min-w-0 items-center gap-1 text-[13px]">
        {crumbs.map((c, i) => {
          const last = i === crumbs.length - 1;
          return (
            <li key={i} className={last ? "flex min-w-0 items-center gap-1" : "hidden items-center gap-1 sm:flex"}>
              {i > 0 && <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-faint" aria-hidden="true" />}
              {c.href && !last ? (
                <Link href={c.href} className="focus-ring truncate rounded text-ink-muted hover:text-ink">
                  {c.label}
                </Link>
              ) : (
                <span className={last ? "truncate font-medium text-ink" : "truncate text-ink-faint"} aria-current={last ? "page" : undefined}>
                  {c.label}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
