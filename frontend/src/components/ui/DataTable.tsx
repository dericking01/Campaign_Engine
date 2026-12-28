"use client";

import { Fragment, useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, Columns3, Search, X } from "lucide-react";
import { cn } from "@/lib/cn";
import { usePersistentState } from "@/lib/hooks";
import { Menu } from "./Menu";
import { SkeletonRows } from "./Spinner";

export interface Column<T> {
  id: string;
  header: React.ReactNode;
  /** Plain value used for sorting, searching and filters. */
  accessor?: (row: T) => string | number | boolean | null | undefined;
  /** Rendered cell; defaults to the accessor value. */
  cell?: (row: T) => React.ReactNode;
  sortable?: boolean;
  /** Included in the global search (default: true when accessor is set). */
  searchable?: boolean;
  align?: "left" | "right" | "center";
  /** Can be hidden from the column menu (default true). */
  hideable?: boolean;
  defaultHidden?: boolean;
  className?: string;
  headerClassName?: string;
  /** Label for the column menu when `header` isn't plain text. */
  menuLabel?: string;
}

export interface TableFilter<T> {
  id: string;
  label: string;
  options: { value: string; label: string }[];
  /** Defaults to String(column accessor) === value for a column with this id. */
  predicate?: (row: T, value: string) => boolean;
}

interface Prefs {
  hidden?: string[];
  pageSize?: number;
  sort?: { id: string; desc: boolean } | null;
}

export interface DataTableProps<T> {
  /** Stable id: column visibility, page size and sort persist under it. */
  id: string;
  data: T[] | null | undefined;
  columns: Column<T>[];
  rowKey: (row: T) => string | number;
  loading?: boolean;
  searchable?: boolean;
  searchPlaceholder?: string;
  filters?: TableFilter<T>[];
  /** Extra controls rendered in the toolbar (right side). */
  toolbar?: React.ReactNode;
  /** Controls rendered before the search box. */
  toolbarStart?: React.ReactNode;
  initialSort?: { id: string; desc: boolean };
  pageSize?: number;
  pageSizeOptions?: number[];
  empty?: React.ReactNode;
  rowClassName?: (row: T) => string | undefined;
  onRowClick?: (row: T) => void;
  renderExpanded?: (row: T) => React.ReactNode | null;
  dense?: boolean;
  caption?: string;
  className?: string;
  "data-testid"?: string;
}

function compare(a: unknown, b: unknown): number {
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  if (typeof a === "boolean" && typeof b === "boolean") return Number(a) - Number(b);
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
}

export function DataTable<T>({
  id,
  data,
  columns,
  rowKey,
  loading,
  searchable = true,
  searchPlaceholder = "Search…",
  filters = [],
  toolbar,
  toolbarStart,
  initialSort,
  pageSize: defaultPageSize = 25,
  pageSizeOptions = [10, 25, 50, 100],
  empty,
  rowClassName,
  onRowClick,
  renderExpanded,
  dense,
  caption,
  className,
  "data-testid": testId,
}: DataTableProps<T>) {
  const [prefs, setPrefs] = usePersistentState<Prefs>(`lumen-table:${id}`, {});
  const [query, setQuery] = useState("");
  const [filterValues, setFilterValues] = useState<Record<string, string>>({});
  const [page, setPage] = useState(0);

  const hidden = useMemo(
    () => new Set(prefs.hidden ?? columns.filter((c) => c.defaultHidden).map((c) => c.id)),
    [prefs.hidden, columns]
  );
  const sort = prefs.sort === undefined ? initialSort ?? null : prefs.sort;
  const pageSize = prefs.pageSize ?? defaultPageSize;
  const visibleColumns = columns.filter((c) => !hidden.has(c.id) || c.hideable === false);

  const processed = useMemo(() => {
    let rows = data ?? [];
    const q = query.trim().toLowerCase();
    if (q) {
      const searchCols = columns.filter((c) => c.accessor && c.searchable !== false);
      rows = rows.filter((r) => searchCols.some((c) => String(c.accessor!(r) ?? "").toLowerCase().includes(q)));
    }
    for (const f of filters) {
      const v = filterValues[f.id];
      if (!v) continue;
      const col = columns.find((c) => c.id === f.id);
      rows = rows.filter((r) => (f.predicate ? f.predicate(r, v) : String(col?.accessor?.(r) ?? "") === v));
    }
    if (sort) {
      const col = columns.find((c) => c.id === sort.id);
      if (col?.accessor) {
        const acc = col.accessor;
        rows = [...rows].sort((a, b) => (sort.desc ? -1 : 1) * compare(acc(a), acc(b)));
      }
    }
    return rows;
  }, [data, query, filters, filterValues, sort, columns]);

  const pageCount = Math.max(1, Math.ceil(processed.length / pageSize));
  useEffect(() => {
    if (page > pageCount - 1) setPage(pageCount - 1);
  }, [page, pageCount]);
  useEffect(() => setPage(0), [query, filterValues]);
  const pageRows = processed.slice(page * pageSize, page * pageSize + pageSize);

  function toggleSort(c: Column<T>) {
    if (!c.accessor || c.sortable === false) return;
    const next = !sort || sort.id !== c.id ? { id: c.id, desc: false } : !sort.desc ? { id: c.id, desc: true } : null;
    setPrefs((p) => ({ ...p, sort: next }));
  }

  function toggleColumn(colId: string, visible: boolean) {
    const next = new Set(hidden);
    if (visible) next.delete(colId);
    else next.add(colId);
    setPrefs((p) => ({ ...p, hidden: Array.from(next) }));
  }

  const hideableCols = columns.filter((c) => c.hideable !== false);
  const pad = dense ? "px-3 py-2" : "px-4 py-3";
  const total = data?.length ?? 0;
  const filtered = processed.length !== total;

  return (
    <div className={cn("min-w-0", className)} data-testid={testId}>
      {(searchable || filters.length > 0 || toolbar || toolbarStart || hideableCols.length > 1) && (
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
          {toolbarStart}
          {searchable && (
            <div className="relative min-w-[180px] flex-1 sm:max-w-xs">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" aria-hidden="true" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={searchPlaceholder}
                aria-label={searchPlaceholder.replace(/…$/, "")}
                data-testid="table-search"
                className="h-9 w-full rounded-lg border border-line-strong bg-surface pl-9 pr-8 text-[13px] text-ink placeholder:text-ink-faint focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20"
              />
              {query && (
                <button
                  type="button"
                  aria-label="Clear search"
                  onClick={() => setQuery("")}
                  className="focus-ring absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-ink-faint hover:text-ink"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          )}
          {filters.map((f) => (
            <label key={f.id} className="inline-flex items-center">
              <span className="sr-only">{f.label}</span>
              <select
                value={filterValues[f.id] ?? ""}
                onChange={(e) => setFilterValues((v) => ({ ...v, [f.id]: e.target.value }))}
                className={cn(
                  "h-9 rounded-lg border bg-surface px-2.5 text-[13px] focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20",
                  filterValues[f.id] ? "border-accent/50 text-ink" : "border-line-strong text-ink-muted"
                )}
              >
                <option value="">{f.label}: all</option>
                {f.options.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {toolbar}
            {hideableCols.length > 1 && (
              <Menu
                label="Visible columns"
                items={[
                  { type: "label", label: "Columns" },
                  ...hideableCols.map((c) => ({
                    type: "checkbox" as const,
                    label: c.menuLabel ?? (typeof c.header === "string" ? c.header : c.id),
                    checked: !hidden.has(c.id),
                    keepOpen: true,
                    onChange: (v: boolean) => toggleColumn(c.id, v),
                  })),
                ]}
                trigger={(p) => (
                  <button
                    {...p}
                    type="button"
                    aria-label="Choose columns"
                    className="focus-ring inline-flex h-9 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 text-[13px] text-ink-muted hover:text-ink"
                  >
                    <Columns3 className="h-4 w-4" aria-hidden="true" />
                    <span className="hidden sm:inline">Columns</span>
                  </button>
                )}
              />
            )}
          </div>
        </div>
      )}

      {loading && !data ? (
        <SkeletonRows rows={6} />
      ) : (data ?? []).length === 0 ? (
        empty ?? <p className="px-5 py-10 text-center text-[13.5px] text-ink-muted">Nothing to show.</p>
      ) : processed.length === 0 ? (
        <p className="px-5 py-10 text-center text-[13.5px] text-ink-muted">No rows match the current search or filters.</p>
      ) : (
        <div className="scrollbar-thin overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13.5px]" data-tabular>
            {caption && <caption className="sr-only">{caption}</caption>}
            <thead className="border-b border-line bg-surface-subtle/80">
              <tr>
                {visibleColumns.map((c) => {
                  const sortable = !!c.accessor && c.sortable !== false;
                  const active = sort?.id === c.id;
                  return (
                    <th
                      key={c.id}
                      scope="col"
                      aria-sort={active ? (sort!.desc ? "descending" : "ascending") : sortable ? "none" : undefined}
                      className={cn(
                        "whitespace-nowrap text-[11.5px] font-semibold uppercase tracking-wide text-ink-faint",
                        dense ? "px-3 py-2" : "px-4 py-2.5",
                        c.align === "right" && "text-right",
                        c.align === "center" && "text-center",
                        c.headerClassName
                      )}
                    >
                      {sortable ? (
                        <button
                          type="button"
                          onClick={() => toggleSort(c)}
                          className={cn(
                            "focus-ring -mx-1 inline-flex items-center gap-1 rounded px-1 uppercase tracking-wide transition-colors hover:text-ink",
                            active && "text-ink"
                          )}
                        >
                          {c.header}
                          {active ? (
                            sort!.desc ? (
                              <ArrowDown className="h-3 w-3" aria-hidden="true" />
                            ) : (
                              <ArrowUp className="h-3 w-3" aria-hidden="true" />
                            )
                          ) : (
                            <ArrowUpDown className="h-3 w-3 opacity-40" aria-hidden="true" />
                          )}
                        </button>
                      ) : (
                        c.header
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {pageRows.map((r) => {
                const expanded = renderExpanded?.(r);
                return (
                  <Fragment key={rowKey(r)}>
                    <tr
                      className={cn(
                        "transition-colors hover:bg-surface-subtle",
                        onRowClick && "cursor-pointer",
                        rowClassName?.(r)
                      )}
                      onClick={
                        onRowClick
                          ? (e) => {
                              if ((e.target as HTMLElement).closest("button,a,input,select,label,textarea")) return;
                              onRowClick(r);
                            }
                          : undefined
                      }
                    >
                      {visibleColumns.map((c) => (
                        <td
                          key={c.id}
                          className={cn(
                            pad,
                            "align-middle text-ink",
                            c.align === "right" && "text-right",
                            c.align === "center" && "text-center",
                            c.className
                          )}
                        >
                          {c.cell ? c.cell(r) : String(c.accessor?.(r) ?? "—")}
                        </td>
                      ))}
                    </tr>
                    {expanded && (
                      <tr className="bg-surface-subtle/60">
                        <td colSpan={visibleColumns.length} className="p-4">
                          {expanded}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {processed.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5 text-[12.5px] text-ink-muted">
          <span data-tabular>
            {processed.length > pageSize
              ? `${page * pageSize + 1}–${Math.min(processed.length, (page + 1) * pageSize)} of ${processed.length.toLocaleString()}`
              : `${processed.length.toLocaleString()} ${processed.length === 1 ? "row" : "rows"}`}
            {filtered && ` (filtered from ${total.toLocaleString()})`}
          </span>
          <div className="flex items-center gap-3">
            <label className="flex items-center gap-1.5">
              <span>Rows</span>
              <select
                value={pageSize}
                onChange={(e) => {
                  setPrefs((p) => ({ ...p, pageSize: Number(e.target.value) }));
                  setPage(0);
                }}
                className="h-7 rounded-md border border-line-strong bg-surface px-1.5 text-[12.5px] text-ink focus:border-focus focus:outline-none"
              >
                {Array.from(new Set([...pageSizeOptions, defaultPageSize]))
                  .sort((a, b) => a - b)
                  .map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
              </select>
            </label>
            {pageCount > 1 && (
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  aria-label="Previous page"
                  disabled={page === 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  className="focus-ring flex h-7 w-7 items-center justify-center rounded-md border border-line-strong bg-surface disabled:opacity-40"
                >
                  <ChevronLeft className="h-4 w-4" />
                </button>
                <span className="px-1" data-tabular>
                  {page + 1} / {pageCount}
                </span>
                <button
                  type="button"
                  aria-label="Next page"
                  disabled={page >= pageCount - 1}
                  onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}
                  className="focus-ring flex h-7 w-7 items-center justify-center rounded-md border border-line-strong bg-surface disabled:opacity-40"
                >
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
