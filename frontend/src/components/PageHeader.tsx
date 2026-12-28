import { cn } from "@/lib/cn";

/** Page title block. `meta` renders small context under the description
 * (refresh time, counts); `action` sits on the right on wide screens. */
export function PageHeader({
  title,
  description,
  action,
  eyebrow,
  meta,
  className,
}: {
  title: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
  eyebrow?: React.ReactNode;
  meta?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("mb-7 flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between", className)}>
      <div className="min-w-0">
        {eyebrow && <p className="eyebrow mb-2">{eyebrow}</p>}
        <h1 className="text-[26px] font-semibold leading-tight tracking-[-0.02em] text-ink sm:text-[28px]">{title}</h1>
        {description && <p className="mt-2 max-w-3xl text-[14px] leading-relaxed text-ink-muted">{description}</p>}
        {meta && <div className="mt-3 flex flex-wrap items-center gap-2 text-[12.5px] text-ink-faint">{meta}</div>}
      </div>
      {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
    </div>
  );
}
