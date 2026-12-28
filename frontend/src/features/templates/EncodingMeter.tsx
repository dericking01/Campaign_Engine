"use client";

import { AlertTriangle, Cpu, Server } from "lucide-react";
import type { TemplateAnalysis } from "@/types";
import { Badge, Progress, Spinner } from "@/components/ui";
import { cn } from "@/lib/cn";
import { estimateSms } from "@/lib/sms";

function Cell({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[11px] text-ink-faint">{label}</dt>
      <dd className="mt-0.5 text-[15px] font-semibold text-ink" data-tabular>
        {value}
      </dd>
    </div>
  );
}

/** Client estimate (instant, on the text rendered with fallbacks) next to
 * the server's authoritative /templates/analyze result for the raw body. */
export function EncodingMeter({
  rendered,
  server,
  serverLoading,
  serverError,
  channel,
}: {
  rendered: string;
  server: TemplateAnalysis | null;
  serverLoading: boolean;
  serverError: unknown;
  channel: string;
}) {
  const est = estimateSms(rendered);
  const used = est.segments === 0 ? 0 : est.perSegmentLimit - est.remainingInSegment;
  const mismatch = server && (server.encoding !== est.encoding || server.segments !== est.segments);

  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2" aria-live="polite">
      <div className="rounded-xl border border-line bg-surface-subtle/60 p-4">
        <div className="mb-3 flex items-center justify-between gap-2">
          <p className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
            <Cpu className="h-3.5 w-3.5 text-ink-faint" aria-hidden="true" /> Live estimate
          </p>
          <Badge tone={est.encoding === "UCS2" ? "warning" : "neutral"}>{est.encoding === "UCS2" ? "UCS-2" : "GSM-7"}</Badge>
        </div>
        <dl className="grid grid-cols-3 gap-3">
          <Cell label="Characters" value={est.characters.toLocaleString()} />
          <Cell label="Segments" value={est.segments} />
          <Cell label="Per segment" value={est.perSegmentLimit} />
        </dl>
        <Progress
          className="mt-3"
          value={used}
          max={est.perSegmentLimit}
          tone={est.segments > 1 ? "warning" : "accent"}
          label="Space used in the current segment"
        />
        <p className="mt-2 text-[11.5px] leading-snug text-ink-faint">
          Client-side estimate of the text rendered with fallback values
          {est.segments > 0 && <> · {est.remainingInSegment} units left in this segment</>}.
          {channel !== "SMS" && " Segments apply to SMS delivery."}
        </p>
      </div>

      <div className="rounded-xl border border-line bg-surface p-4">
        <div className="mb-3 flex items-center justify-between gap-2">
          <p className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
            <Server className="h-3.5 w-3.5 text-ink-faint" aria-hidden="true" /> Server analysis
          </p>
          {serverLoading ? (
            <Spinner />
          ) : server ? (
            <Badge tone={server.encoding === "UCS2" ? "warning" : "neutral"}>{server.encoding === "UCS2" ? "UCS-2" : "GSM-7"}</Badge>
          ) : null}
        </div>
        {server ? (
          <>
            <dl className="grid grid-cols-3 gap-3">
              <Cell label="Characters" value={server.characters.toLocaleString()} />
              <Cell label="Segments" value={server.segments} />
              <Cell label="Per segment" value={server.per_segment_limit} />
            </dl>
            <p className="mt-3 text-[11.5px] leading-snug text-ink-faint">
              Authoritative result for the raw body{server.single_segment ? " · fits in one segment" : ""}.
              {server.variables.length > 0 && <> Variables: {server.variables.map((v) => `{{${v}}}`).join(", ")}.</>}
            </p>
            {mismatch && (
              <p className="mt-1.5 text-[11.5px] text-warning-ink">
                Differs from the estimate because placeholders are counted before substitution.
              </p>
            )}
          </>
        ) : serverError ? (
          <p className="flex items-start gap-1.5 text-[12.5px] text-ink-muted">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" aria-hidden="true" />
            Server analysis unavailable right now; the live estimate still applies.
          </p>
        ) : (
          <p className="text-[12.5px] text-ink-faint">Start typing to analyse the message.</p>
        )}
      </div>

      {(est.nonGsmChars.length > 0 || (server?.non_gsm_chars.length ?? 0) > 0) && (
        <div className={cn("rounded-xl border border-warning/30 bg-warning-soft px-4 py-3 text-[12.5px] text-warning-ink md:col-span-2")}>
          Non-GSM characters force UCS-2 (70 characters per segment, 67 when split):{" "}
          <span className="font-mono">
            {Array.from(new Set([...est.nonGsmChars, ...(server?.non_gsm_chars ?? [])]))
              .map((c) => (c === " " ? "␠" : c))
              .join(" ")}
          </span>
        </div>
      )}
    </div>
  );
}
