"use client";

import { useState } from "react";
import { History } from "lucide-react";
import { api } from "@/services/api";
import { errorMessage } from "@/lib/hooks";
import { fmtDate, fmtDateTime, fmtNumber, fmtPct, relativeTime } from "@/lib/format";
import { Alert, Badge, Button, Progress, type BadgeTone } from "@/components/ui";
import type { BaseCooldown, BaseRotation, BaseRotationDetail, BaseRotationStatus } from "@/types";

export const STATUS: Record<BaseRotationStatus, { label: string; tone: BadgeTone; help: string }> = {
  FRESH: { label: "Fresh", tone: "success", help: "Never used for a campaign through this base." },
  PARTIAL: { label: "Partial", tone: "info", help: "Part of the way through a rotation." },
  NEARLY_EXHAUSTED: { label: "Nearly exhausted", tone: "warning", help: "At least 90% through the current rotation." },
  ROTATION_COMPLETE: { label: "Rotation complete", tone: "neutral", help: "A rotation just finished; the next one starts with the next run." },
  IN_USE: { label: "In use", tone: "brand", help: "A run is holding customers from this base right now." },
  NO_MEMBERS: { label: "No members", tone: "neutral", help: "No current version, or no member has a zone." },
};

function ordinal(n: number): string {
  const s = ["th", "st", "nd", "rd"];
  const v = n % 100;
  return `${n}${s[(v - 20) % 10] ?? s[v] ?? s[0]}`;
}

/** Compact cell for the bases table: rotations so far and progress through the current one. */
export function RotationCell({ r }: { r?: BaseRotation }) {
  if (!r) return <span className="text-ink-faint">—</span>;
  if (r.status === "NO_MEMBERS") return <span className="text-ink-faint">—</span>;
  return (
    <div className="min-w-[180px]" data-testid={`rotation-${r.base_id}`}>
      <div className="flex items-baseline gap-2">
        <span className="text-[15px] font-semibold text-ink" data-tabular>
          {r.rotations.toFixed(2)}
        </span>
        <span className="text-[12px] text-ink-muted">
          {r.completed_rotations} complete · {ordinal(r.completed_rotations + 1)} {fmtPct(r.cycle_progress, 0)}
        </span>
      </div>
      <Progress
        className="mt-1.5"
        value={r.cycle_progress * 100}
        tone={r.status === "NEARLY_EXHAUSTED" ? "warning" : "accent"}
        label={`${fmtPct(r.cycle_progress, 0)} through the ${ordinal(r.completed_rotations + 1)} rotation`}
      />
    </div>
  );
}

export function RotationStatus({ r }: { r?: BaseRotation }) {
  if (!r) return null;
  const s = STATUS[r.status];
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <Badge tone={s.tone} dot title={s.help}>
        {s.label}
      </Badge>
      {r.suggested_next && (
        <Badge tone="accent" title="Fewest rotations and longest unused. Check its overlap and cooldown before choosing it.">
          Least rotated
        </Badge>
      )}
    </div>
  );
}

/** Expanded-row detail: per-zone rotation and the cross-base contact check. */
export function RotationPanel({ r }: { r?: BaseRotation }) {
  const [detail, setDetail] = useState<BaseRotationDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!r || r.status === "NO_MEMBERS") return null;

  async function check() {
    if (!r) return;
    setLoading(true);
    setError(null);
    try {
      setDetail(await api.baseRotationDetail(r.base_id));
    } catch (e) {
      setError(errorMessage(e, "Could not check the base"));
    } finally {
      setLoading(false);
    }
  }

  const share = (n: number) => (detail && detail.members ? fmtPct(n / detail.members, 0) : "");

  return (
    <div className="space-y-3" data-testid="rotation-panel">
      <p className="eyebrow">Rotation</p>
      <div className="overflow-x-auto rounded-xl border border-line bg-surface">
        <table className="w-full text-left text-[13px]" data-tabular>
          <thead className="border-b border-line bg-surface-subtle text-[11px] font-semibold uppercase tracking-wide text-ink-faint">
            <tr>
              <th className="px-4 py-2">Zone</th>
              <th className="px-4 py-2 text-right">Members</th>
              <th className="px-4 py-2 text-right">Rotations</th>
              <th className="px-4 py-2">Current rotation</th>
              <th className="px-4 py-2 text-right">Used in it</th>
              <th className="px-4 py-2 text-right">Eligible at its start</th>
              <th className="px-4 py-2 text-right">Held by a run</th>
              <th className="px-4 py-2">Last used</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {r.zones.map((z) => (
              <tr key={z.zone}>
                <td className="px-4 py-2.5 font-medium text-ink">{z.zone}</td>
                <td className="px-4 py-2.5 text-right">{fmtNumber(z.members)}</td>
                <td className="px-4 py-2.5 text-right font-semibold">{z.rotations.toFixed(2)}</td>
                <td className="px-4 py-2.5 text-ink-muted">
                  {ordinal(z.cycle_number)}, {fmtPct(z.cycle_progress, 0)} through
                  {z.cycle_started_at ? `, started ${fmtDate(z.cycle_started_at.slice(0, 10))}` : ""}
                </td>
                <td className="px-4 py-2.5 text-right">
                  {fmtNumber(z.used_this_cycle)} <span className="text-ink-faint">({fmtPct(z.members_used_share, 0)} of members)</span>
                </td>
                <td className="px-4 py-2.5 text-right">{z.eligible_at_cycle_start != null ? fmtNumber(z.eligible_at_cycle_start) : "—"}</td>
                <td className="px-4 py-2.5 text-right">{fmtNumber(z.reserved_now)}</td>
                <td className="px-4 py-2.5 text-ink-muted">{z.last_used_at ? `${fmtDateTime(z.last_used_at)} (${relativeTime(z.last_used_at)})` : "Never"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[12px] text-ink-faint">
        A rotation is complete when every customer who was eligible at its start has been used once (contacted, or failed permanently); the next run then
        starts a new one. Customers who are never eligible (DND, subscribed) are not waited for, so a rotation can complete before every member was
        contacted. {r.runs > 0 && `${fmtNumber(r.runs)} run(s) used this base.`}
      </p>

      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" variant="secondary" icon={<History />} loading={loading} onClick={check} data-testid="rotation-detail-run">
          {detail ? "Check again" : "Check overlap and cooldown"}
        </Button>
        <span className="text-[12.5px] text-ink-faint">
          {loading
            ? "Counting this base against every base's contacts and the cooldown list. Takes 5 to 15 seconds."
            : "Rotation is counted per base, but bases can share customers. This counts contacts through any base and current cooldowns."}
        </span>
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {detail && (
        <div className="grid grid-cols-1 gap-2 text-[13px] sm:grid-cols-3" data-testid="rotation-detail">
          <div className="rounded-lg border border-line p-3">
            <p className="text-[12px] text-ink-muted">Contacted through any base</p>
            <p className="text-[16px] font-semibold text-ink" data-tabular>
              {fmtNumber(detail.contacted_any_base)} <span className="text-[12px] font-normal text-ink-faint">{share(detail.contacted_any_base)}</span>
            </p>
            {detail.contacted_via_other_bases > 0 && (
              <p className="text-[12px] text-warning-ink">{fmtNumber(detail.contacted_via_other_bases)} only through other bases</p>
            )}
          </div>
          <div className="rounded-lg border border-line p-3">
            <p className="text-[12px] text-ink-muted">In cooldown now ({detail.cooldown_category})</p>
            <p className="text-[16px] font-semibold text-ink" data-tabular>
              {fmtNumber(detail.in_cooldown)} <span className="text-[12px] font-normal text-ink-faint">{share(detail.in_cooldown)}</span>
            </p>
            {detail.in_cooldown > 0 && (
              <p className="text-[12px] text-ink-muted">
                {fmtNumber(detail.cooldown_ending_7d)} clear within 7 days{detail.cooldown_clears_by ? `; all by ${fmtDateTime(detail.cooldown_clears_by)}` : ""}
              </p>
            )}
          </div>
          <div className="rounded-lg border border-line p-3">
            <p className="text-[12px] text-ink-muted">Not contacted and not in cooldown</p>
            <p className="text-[16px] font-semibold text-success-ink" data-tabular>
              {fmtNumber(detail.untouched)} <span className="text-[12px] font-normal text-ink-faint">{share(detail.untouched)}</span>
            </p>
            <p className="text-[12px] text-ink-muted">Before DND and subscriber exclusions; the campaign form&apos;s eligibility check counts those.</p>
          </div>
        </div>
      )}
    </div>
  );
}

/** Bases table cell: members in cooldown now and when the last of them clears. */
export function CooldownCell({ c, members, loading, failed }: { c?: BaseCooldown; members?: number; loading: boolean; failed?: boolean }) {
  if (!c) {
    if (failed) return <span className="text-ink-faint">—</span>;
    if (loading) return <span className="text-ink-faint">…</span>;
    return <span className="text-success-ink">None</span>;
  }
  const share = members ? c.in_cooldown / members : 0;
  return (
    <div className="min-w-[170px]" data-testid="cooldown-cell">
      <div className="flex items-baseline gap-2">
        <span className="font-medium text-ink" data-tabular>
          {fmtNumber(c.in_cooldown)}
        </span>
        {members ? <span className="text-[12px] text-ink-faint">{fmtPct(share, 0)}</span> : null}
      </div>
      {c.all_clear_at && (
        <p className="text-[12px] text-ink-muted" title={c.first_clears_at ? `First clear ${fmtDateTime(c.first_clears_at)}` : undefined}>
          until {fmtDateTime(c.all_clear_at)}
          {c.clears_within_24h > 0 && c.clears_within_24h < c.in_cooldown && ` · ${fmtNumber(c.clears_within_24h)} within 24 h`}
        </p>
      )}
    </div>
  );
}
