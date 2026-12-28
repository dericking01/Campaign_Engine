import { cn } from "@/lib/cn";

export function Card({
  className,
  children,
  padded = true,
  as: Tag = "div",
  interactive,
  ...rest
}: {
  className?: string;
  children: React.ReactNode;
  padded?: boolean;
  as?: "div" | "section" | "article";
  interactive?: boolean;
} & Omit<React.HTMLAttributes<HTMLDivElement>, "className" | "children">) {
  return (
    <Tag
      className={cn(
        "relative rounded-2xl border border-line bg-surface shadow-card",
        "dark:shadow-inner-line",
        interactive && "transition-[border-color,box-shadow] hover:border-line-strong hover:shadow-lifted",
        padded && "p-5 sm:p-6",
        className
      )}
      {...rest}
    >
      {children}
    </Tag>
  );
}

export function CardHeader({
  title,
  description,
  action,
  className,
  icon,
  eyebrow,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
  icon?: React.ReactNode;
  eyebrow?: React.ReactNode;
}) {
  return (
    <div className={cn("mb-5 flex flex-wrap items-start justify-between gap-x-4 gap-y-3", className)}>
      <div className="flex min-w-0 items-start gap-3">
        {icon && (
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-ink [&>svg]:h-4 [&>svg]:w-4">
            {icon}
          </span>
        )}
        <div className="min-w-0">
          {eyebrow && <p className="eyebrow mb-1">{eyebrow}</p>}
          <h2 className="text-[15px] font-semibold tracking-tight text-ink">{title}</h2>
          {description && <p className="mt-1 max-w-3xl text-[13px] leading-relaxed text-ink-muted">{description}</p>}
        </div>
      </div>
      {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
    </div>
  );
}

/** Small titled block inside a card. */
export function Section({
  title,
  description,
  action,
  children,
  className,
  ...rest
}: {
  title?: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
} & Omit<React.HTMLAttributes<HTMLElement>, "title" | "className" | "children">) {
  return (
    <section className={cn("rounded-xl border border-line bg-surface-subtle/60 p-4", className)} {...rest}>
      {(title || action) && (
        <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
          <div>
            {title && <h3 className="text-[13.5px] font-semibold text-ink">{title}</h3>}
            {description && <p className="mt-0.5 text-[12.5px] leading-relaxed text-ink-muted">{description}</p>}
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

/** Key/value description list. */
export function DescriptionList({ items, className }: { items: [React.ReactNode, React.ReactNode][]; className?: string }) {
  return (
    <dl className={cn("grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-4 gap-y-2 text-[13px]", className)}>
      {items.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-ink-faint">{k}</dt>
          <dd className="min-w-0 break-words text-ink">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
