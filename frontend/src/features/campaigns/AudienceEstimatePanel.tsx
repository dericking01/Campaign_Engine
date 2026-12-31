"use client";

import { useMemo, useState } from "react";
import { Users } from "lucide-react";
import { api } from "@/services/api";
import { errorMessage } from "@/lib/hooks";
import { fmtDateTime, fmtNumber } from "@/lib/format";
import { Alert, Button } from "@/components/ui";
import type { AudienceEstimate, AudienceEstimateRequest, ZoneEstimate } from "@/types";

type Settings = Omit<AudienceEstimateRequest, "base_id">;
type Row = ZoneEstimate & { base_id: number; key: string };

const REASONS: { key: keyof ZoneEstimate; label: string; why: string }[] = [
  { key: "dnd", label: "DND", why: "on an active DND list" },
  { key: "already_subscribed", label: "Subscribed", why: "already subscribed to an excluded product" },
  { key: "not_subscribed", label: "Not subscribed", why: "not subscribed to the targeted product" },
  { key: "lifecycle_not_matched", label: "Other segment", why: "outside the chosen lifecycle segment" },
  { key: "cooldown", label: "Cooldown", why: "still in cooldown from an earlier campaign" },
  { key: "frequency_cap", label: "Frequency cap", why: "already at 2 campaign SMS in the last 7 days" },
  { key: "rotation_consumed", label: "Used this rotation", why: "already selected earlier in this rotation cycle" },
  {
    key: "upcoming_claims",
    label: "Taken by upcoming",
    why: "expected to go to another campaign on this base that is scheduled or still preparing",
  },
];

const CLAIM_STATE: Record<string, string> = {
  PREPARING_NOW: "preparing now",
  PREPARING: "preparing now",
  WAITING: "scheduled",
  NEEDS_APPROVAL: "scheduled, awaiting approval",
  DEFERRED: "scheduled, deferred",
};

/** "How many customers could a run reach right now?" for the bases and
 *  settings in the campaign form. Runs the audience job's own breakdown per
 *  base, read-only, on request (10 to 20 seconds on a large base). */
export function AudienceEstimatePanel({
  baseIds,
  settings,
  requested,
  zoneLabel,
  baseName,
}: {
  baseIds: number[];
  settings: Settings;
  /** Customers the zone quotas ask for, per `${baseId}:${zone}`. */
  requested: Record<string, number>;
  zoneLabel: (code: string) => string;
  baseName: (id: number) => string;
}) {
  const [result, setResult] = useState<{ key: string; data: AudienceEstimate[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = baseIds.length ? JSON.stringify([baseIds, settings]) : "";
  const stale = !!result && result.key !== key;
  const ests = result?.data;
  const multi = (ests?.length ?? 0) > 1;
  const rows: Row[] = useMemo(
    () => (ests ?? []).flatMap((e) => e.zones.map((z) => ({ ...z, base_id: e.base_id, key: `${e.base_id}:${z.zone}` }))),
    [ests]
  );
  const est = ests?.[0];
  const label = (r: Row) => (multi ? `${zoneLabel(r.zone)} · ${baseName(r.base_id)}` : zoneLabel(r.zone));

  async function run() {
    if (!baseIds.length) return;
    setLoading(true);
    setError(null);
    try {
      const data = await Promise.all(baseIds.map((id) => api.audienceEstimate({ base_id: id, ...settings })));
      setResult({ key, data });
    } catch (e) {
      setError(errorMessage(e, "Could not estimate the audience"));
    } finally {
      setLoading(false);
    }
  }

  const reasons = useMemo(() => REASONS.filter((r) => rows.some((z) => (z[r.key] as number) > 0)), [rows]);
  const shortfalls = rows.filter((z) => (requested[z.key] ?? 0) > z.available);
  const unzoned = (ests ?? []).reduce((n, e) => n + e.unzoned_members, 0);
  const totalAvailable = rows.reduce((n, z) => n + z.available, 0);
  const totalRequested = rows.reduce((n, z) => n + (requested[z.key] ?? 0), 0);
  const approximate = rows.some((z) => z.claims_approximate);
  const upcoming = (ests ?? []).flatMap((e) => (e.upcoming_campaigns ?? []).map((u) => ({ ...u, base_id: e.base_id })));

  return (
    <div className="space-y-3" data-testid="audience-estimate">
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="secondary" size="sm" icon={<Users />} loading={loading} disabled={!baseIds.length} onClick={run} data-testid="audience-estimate-run">
          {est ? "Check again" : "Check eligible customers"}
        </Button>
        <span className="text-[12.5px] text-ink-faint">
          {!baseIds.length
            ? "Select a base first."
            : loading
              ? "Counting the base the same way the audience job does. Large bases take 10 to 20 seconds."
              : est
                ? `${stale ? "Settings changed since this check. " : ""}Checked ${fmtDateTime(new Date(est.computed_at * 1000).toISOString(), { seconds: true })}${ests?.every((e) => e.cached) ? " (cached)" : ""}.`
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
                {rows.map((z) => {
                  const want = requested[z.key] ?? 0;
                  const short = want > z.available;
                  return (
                    <tr key={z.key} className="border-t border-line" data-testid={`estimate-${z.zone}`}>
                      <td className="px-3 py-2 font-medium text-ink">{label(z)}</td>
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
              {multi && (
                <tfoot>
                  <tr className="border-t border-line font-semibold">
                    <td className="px-3 py-2 text-ink" colSpan={2 + reasons.length}>
                      Total (before removing customers found in several bases)
                    </td>
                    <td className="px-3 py-2 text-right text-ink">{fmtNumber(totalAvailable)}</td>
                    <td className="px-3 py-2 text-right text-ink-muted">{totalRequested ? fmtNumber(totalRequested) : "—"}</td>
                  </tr>
                </tfoot>
              )}
            </table>
          </div>

          <div className="mt-3 space-y-2">
            {shortfalls.map((z) => {
              const top = REASONS.filter((r) => r.key !== "rotation_consumed")
                .map((r) => ({ ...r, n: z[r.key] as number }))
                .sort((a, b) => b.n - a.n)[0];
              const reusable = z.reusable_after_rotation;
              return (
                <Alert key={z.key} tone={z.available === 0 ? "error" : "warning"} title={`${label(z)}: ${fmtNumber(requested[z.key])} requested, ${fmtNumber(z.available)} eligible now`}>
                  {top && top.n > 0 && (
                    <>
                      Most of the zone is skipped because {fmtNumber(top.n)} customers are {top.why}
                      {top.key === "cooldown" ? ` (category ${est?.cooldown_category})` : ""}.{" "}
                    </>
                  )}
                  {reusable > 0
                    ? `When the fresh customers run out, the run starts a new rotation cycle, which can add up to ${fmtNumber(reusable)} customers used earlier in this cycle. `
                    : ""}
                  A run would select {fmtNumber(Math.min(requested[z.key], z.available + reusable))} at most if nothing changes before it starts.
                </Alert>
              );
            })}
            {upcoming.length > 0 && (
              <Alert tone="warning" title={`${fmtNumber(upcoming.reduce((n, u) => n + u.customers, 0))} eligible customers are already set aside for other campaigns`}>
                These campaigns use the same base and have not selected their audience yet, so they hold nobody today. They are expected to
                take these customers first, and the counts above leave them out:
                <ul className="mt-1.5 list-disc pl-5">
                  {upcoming.map((u) => (
                    <li key={`${u.base_id}:${u.campaign_id}`}>
                      <span className="font-medium">{u.campaign_name}</span>
                      {multi ? ` (${baseName(u.base_id)})` : ""}: {fmtNumber(u.customers)} customers, {CLAIM_STATE[u.state] ?? u.state.toLowerCase()} for{" "}
                      {u.date}
                    </li>
                  ))}
                </ul>
                <span className="mt-1.5 block">
                  If this campaign runs before one of them, it gets those customers instead and that campaign gets fewer.
                  {approximate ? " Some zones were too large to count exactly in time, so their numbers are an upper estimate." : ""}
                </span>
              </Alert>
            )}
            {unzoned > 0 && <Alert tone="info">{fmtNumber(unzoned)} base members have no zone, so no zone quota can reach them.</Alert>}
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
