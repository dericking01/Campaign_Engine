"use client";

import { useMemo, useState } from "react";
import { Users } from "lucide-react";
import { api } from "@/services/api";
import { errorMessage } from "@/lib/hooks";
import { fmtDateTime, fmtNumber } from "@/lib/format";
import { Alert, Button } from "@/components/ui";
import type { AudienceEstimate, AudienceEstimateRequest, ZoneEstimate } from "@/types";

const REASONS: { key: keyof ZoneEstimate; label: string; why: string }[] = [
  { key: "dnd", label: "DND", why: "on an active DND list" },
  { key: "already_subscribed", label: "Subscribed", why: "already subscribed to an excluded product" },
  { key: "not_subscribed", label: "Not subscribed", why: "not subscribed to the targeted product" },
  { key: "lifecycle_not_matched", label: "Other segment", why: "outside the chosen lifecycle segment" },
  { key: "cooldown", label: "Cooldown", why: "still in cooldown from an earlier campaign" },
  { key: "frequency_cap", label: "Frequency cap", why: "already at 2 campaign SMS in the last 7 days" },
  { key: "rotation_consumed", label: "Used this rotation", why: "already selected earlier in this rotation cycle" },
];

/** "How many customers could a run reach right now?" for the base and
 *  settings in the campaign form. Runs the audience job's own breakdown,
 *  read-only, on request (it takes 10 to 20 seconds on a large base). */
export function AudienceEstimatePanel({
  request,
  requested,
  zoneLabel,
}: {
  request: AudienceEstimateRequest | null;
  /** Customers the zone quotas ask for, per zone. */
  requested: Record<string, number>;
  zoneLabel: (code: string) => string;
}) {
  const [result, setResult] = useState<{ key: string; data: AudienceEstimate } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = request ? JSON.stringify(request) : "";
  const stale = !!result && result.key !== key;
  const est = result?.data;

  async function run() {
    if (!request) return;
    setLoading(true);
    setError(null);
    try {
      setResult({ key, data: await api.audienceEstimate(request) });
    } catch (e) {
      setError(errorMessage(e, "Could not estimate the audience"));
    } finally {
      setLoading(false);
    }
  }

  const reasons = useMemo(() => REASONS.filter((r) => est?.zones.some((z) => (z[r.key] as number) > 0)), [est]);
  const shortfalls = (est?.zones ?? []).filter((z) => (requested[z.zone] ?? 0) > z.available);

  return (
    <div className="space-y-3" data-testid="audience-estimate">
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="secondary" size="sm" icon={<Users />} loading={loading} disabled={!request} onClick={run} data-testid="audience-estimate-run">
          {est ? "Check again" : "Check eligible customers"}
        </Button>
        <span className="text-[12.5px] text-ink-faint">
          {!request
            ? "Select a base first."
            : loading
              ? "Counting the base the same way the audience job does. Large bases take 10 to 20 seconds."
              : est
                ? `${stale ? "Settings changed since this check. " : ""}Checked ${fmtDateTime(new Date(est.computed_at * 1000).toISOString(), { seconds: true })}${est.cached ? " (cached)" : ""}.`
                : "Shows how many customers a run could select now, after DND, subscriptions, cooldown and the frequency cap."}
        </span>
      </div>

      {error && <Alert tone="error">{error}</Alert>}

      {est && (
        <div className={stale ? "opacity-60" : undefined}>
          <div className="scrollbar-thin overflow-x-auto rounded-lg border border-line">
            <table className="w-full text-[13px]" data-tabular>
              <thead className="bg-surface-sunken text-left text-[12px] text-ink-muted">
                <tr>
                  <th className="px-3 py-2 font-medium">Zone</th>
                  <th className="px-3 py-2 text-right font-medium">Members</th>
                  {reasons.map((r) => (
                    <th key={r.key} className="px-3 py-2 text-right font-medium" title={r.why}>
                      {r.label}
                    </th>
                  ))}
                  <th className="px-3 py-2 text-right font-medium text-ink">Eligible now</th>
                  <th className="px-3 py-2 text-right font-medium">Requested</th>
                </tr>
              </thead>
              <tbody>
                {est.zones.map((z) => {
                  const want = requested[z.zone] ?? 0;
                  const short = want > z.available;
                  return (
                    <tr key={z.zone} className="border-t border-line" data-testid={`estimate-${z.zone}`}>
                      <td className="px-3 py-2 font-medium text-ink">{zoneLabel(z.zone)}</td>
                      <td className="px-3 py-2 text-right text-ink-muted">{fmtNumber(z.base_members)}</td>
                      {reasons.map((r) => (
                        <td key={r.key} className="px-3 py-2 text-right text-ink-muted">
                          {fmtNumber(z[r.key] as number)}
                        </td>
                      ))}
                      <td className={short ? "px-3 py-2 text-right font-semibold text-danger-ink" : "px-3 py-2 text-right font-semibold text-success-ink"}>
                        {fmtNumber(z.available)}
                      </td>
                      <td className="px-3 py-2 text-right text-ink-muted">{want ? fmtNumber(want) : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="mt-3 space-y-2">
            {shortfalls.map((z) => {
              const top = REASONS.filter((r) => r.key !== "rotation_consumed")
                .map((r) => ({ ...r, n: z[r.key] as number }))
                .sort((a, b) => b.n - a.n)[0];
              const reusable = z.reusable_after_rotation;
              return (
                <Alert key={z.zone} tone={z.available === 0 ? "error" : "warning"} title={`${zoneLabel(z.zone)}: ${fmtNumber(requested[z.zone])} requested, ${fmtNumber(z.available)} eligible now`}>
                  {top && top.n > 0 && (
                    <>
                      Most of the zone is skipped because {fmtNumber(top.n)} customers are {top.why}
                      {top.key === "cooldown" ? ` (category ${est.cooldown_category})` : ""}.{" "}
                    </>
                  )}
                  {reusable > 0
                    ? `When the fresh customers run out, the run starts a new rotation cycle, which can add up to ${fmtNumber(reusable)} customers used earlier in this cycle. `
                    : ""}
                  A run would select {fmtNumber(Math.min(requested[z.zone], z.available + reusable))} at most if nothing changes before it starts.
                </Alert>
              );
            })}
            {est.unzoned_members > 0 && (
              <Alert tone="info">{fmtNumber(est.unzoned_members)} members of this base have no zone, so no zone quota can reach them.</Alert>
            )}
            <p className="text-[12px] text-ink-faint">
              An estimate, not a reservation: the audience job counts again when the run starts, and every message is checked again just before it is
              sent.
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
