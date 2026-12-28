import { cn } from "@/lib/cn";

/** Low-level table primitives (DataTable builds on the same styles). */
export function Table({ children, className, wrapperClassName }: { children: React.ReactNode; className?: string; wrapperClassName?: string }) {
  return (
    <div className={cn("scrollbar-thin overflow-x-auto", wrapperClassName)}>
      <table className={cn("w-full border-collapse text-left text-[13.5px]", className)} data-tabular>
        {children}
      </table>
    </div>
  );
}

export function THead({ children, className }: { children: React.ReactNode; className?: string }) {
  return <thead className={cn("border-b border-line bg-surface-subtle/80", className)}>{children}</thead>;
}

export function TBody({ children }: { children: React.ReactNode }) {
  return <tbody className="divide-y divide-line">{children}</tbody>;
}

export function TR({ children, className, ...props }: React.HTMLAttributes<HTMLTableRowElement>) {
  return (
    <tr className={cn("transition-colors hover:bg-surface-subtle", className)} {...props}>
      {children}
    </tr>
  );
}

export function TH({
  children,
  className,
  ...props
}: { children?: React.ReactNode; className?: string } & Omit<React.ThHTMLAttributes<HTMLTableCellElement>, "className" | "children">) {
  return (
    <th
      scope="col"
      className={cn("whitespace-nowrap px-4 py-2.5 text-[11.5px] font-semibold uppercase tracking-wide text-ink-faint", className)}
      {...props}
    >
      {children}
    </th>
  );
}

export function TD({
  children,
  className,
  colSpan,
  ...props
}: {
  children?: React.ReactNode;
  className?: string;
  colSpan?: number;
} & Omit<React.TdHTMLAttributes<HTMLTableCellElement>, "className" | "children" | "colSpan">) {
  return (
    <td colSpan={colSpan} className={cn("px-4 py-3 align-middle text-ink", className)} {...props}>
      {children}
    </td>
  );
}
