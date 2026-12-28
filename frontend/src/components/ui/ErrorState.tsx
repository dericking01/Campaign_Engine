"use client";

import { CloudOff, Lock, RefreshCw, ServerCrash } from "lucide-react";
import { ApiError } from "@/services/api";
import { cn } from "@/lib/cn";
import { Button } from "./Button";

/** Uniform error presentation. A 404 from a module endpoint means the
 * backend module isn't deployed yet; 403 means the role lacks permission. */
export function ErrorState({
  error,
  title,
  onRetry,
  className,
  compact,
  moduleName,
}: {
  error: unknown;
  title?: string;
  onRetry?: () => void;
  className?: string;
  compact?: boolean;
  /** e.g. "Template library": names the module in the 404 copy. */
  moduleName?: string;
}) {
  const status = error instanceof ApiError ? error.status : null;
  const detail = error instanceof Error ? error.message : null;
  let Icon = ServerCrash;
  let heading = title ?? "Something went wrong";
  let body: string = detail || "The request failed.";
  if (status === 404) {
    Icon = CloudOff;
    heading = title ?? `${moduleName ?? "This module"} is not available yet`;
    body = "The server does not expose this endpoint yet. Once the backend module is deployed this view will load automatically.";
  } else if (status === 403) {
    Icon = Lock;
    heading = title ?? "Access restricted";
    body = detail && detail !== "Forbidden" ? detail : "Your role does not have permission to view this.";
  } else if (status === null && error instanceof TypeError) {
    Icon = CloudOff;
    heading = title ?? "Could not reach the control-plane API";
    body = "Check your connection and try again.";
  }
  return (
    <div
      role="alert"
      className={cn("flex flex-col items-center justify-center px-6 text-center", compact ? "py-8" : "py-14", className)}
    >
      <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-2xl border border-danger/20 bg-danger-soft text-danger-ink">
        <Icon className="h-5 w-5" aria-hidden="true" />
      </div>
      <p className="text-[14.5px] font-semibold text-ink">{heading}</p>
      <p className="mt-1.5 max-w-md text-[13px] leading-relaxed text-ink-muted">{body}</p>
      {status != null && status !== 404 && status !== 403 && <p className="mt-1 text-[12px] text-ink-faint">HTTP {status}</p>}
      {onRetry && status !== 403 && (
        <Button className="mt-5" size="sm" variant="outline" icon={<RefreshCw />} onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}
