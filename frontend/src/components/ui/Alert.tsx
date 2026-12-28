import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";
import { cn } from "@/lib/cn";

type Tone = "info" | "success" | "warning" | "error";

const TONE_CONFIG: Record<Tone, { classes: string; icon: React.ElementType; iconClass: string }> = {
  info: { classes: "bg-info-soft border-info/25 text-info-ink", icon: Info, iconClass: "text-info" },
  success: { classes: "bg-success-soft border-success/25 text-success-ink", icon: CheckCircle2, iconClass: "text-success" },
  warning: { classes: "bg-warning-soft border-warning/30 text-warning-ink", icon: AlertTriangle, iconClass: "text-warning" },
  error: { classes: "bg-danger-soft border-danger/25 text-danger-ink", icon: XCircle, iconClass: "text-danger" },
};

export function Alert({
  tone = "info",
  title,
  children,
  className,
  action,
}: {
  tone?: Tone;
  title?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
  action?: React.ReactNode;
}) {
  const { classes, icon: Icon, iconClass } = TONE_CONFIG[tone];
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn("flex items-start gap-3 rounded-xl border px-4 py-3 text-[13.5px] leading-relaxed", classes, className)}
    >
      <Icon className={cn("mt-0.5 h-[18px] w-[18px] shrink-0", iconClass)} aria-hidden="true" />
      <div className="min-w-0 flex-1">
        {title && <p className="font-semibold">{title}</p>}
        {children}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}
