"use client";

import { useState } from "react";
import Link from "next/link";
import { Lock, Search, UserSearch } from "lucide-react";
import { api, ApiError } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { fmtDateTime, relativeTime } from "@/lib/format";
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Input, StatTile, Table, TBody, TD, TH, THead, TR } from "@/components/ui";
import type { FrequencyCustomer } from "@/types";

const STATE_TONE = { CONTACTED: "info", AMBIGUOUS: "warning", RESERVED: "neutral", LEGACY: "neutral" } as const;
const MSISDN_RE = /^255[0-9]{9}$/;

/** Per-customer contact history inside the rolling window. Needs customer:pii_view. */
export function CustomerLookup() {
  const { can } = useAuth();
  const [msisdn, setMsisdn] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<FrequencyCustomer | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [formError, setFormError] = useState<string | undefined>();

  if (!can("customer:pii_view")) {
    return (
      <Card>
        <CardHeader icon={<UserSearch />} title="Customer lookup" />
        <EmptyState
          compact
          icon={<Lock />}
          title="Requires PII permission"
          description="Looking up a single customer reveals their phone number and contact history, so it needs the “customer:pii_view” permission. Ask an administrator if you need it."
        />
      </Card>
    );
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    const v = msisdn.replace(/\s+/g, "");
    if (!MSISDN_RE.test(v)) {
      setFormError("Enter a full MSISDN in 255XXXXXXXXX format.");
      return;
    }
    setFormError(undefined);
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await api.frequencyCustomer(v));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader icon={<UserSearch />} title="Customer lookup" description="Campaign contacts counted against the cap for one MSISDN. Lookups may be audited." />
      <form onSubmit={onSubmit} className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <Input
          label="MSISDN"
          inputMode="numeric"
          autoComplete="off"
          placeholder="255XXXXXXXXX"
          value={msisdn}
          error={formError}
          onChange={(e) => setMsisdn(e.target.value)}
          wrapperClassName="sm:max-w-xs"
        />
        <Button type="submit" icon={<Search />} loading={busy} className="sm:mt-[26px]">
          Look up
        </Button>
      </form>

      {error != null &&
        (error instanceof ApiError && error.status === 404 && error.message && error.message !== "Not Found" ? (
          // A 404 with a specific detail means "no such customer", not a missing endpoint.
          <EmptyState compact icon={<UserSearch />} title="No record for this MSISDN" description={error.message} />
        ) : (
          <ErrorState compact error={error} moduleName="Frequency customer lookup" />
        ))}

      {result && (
        <div className="mt-6 space-y-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <StatTile size="sm" label="MSISDN" value={<span className="font-mono text-[16px]">{result.msisdn}</span>} />
            <StatTile size="sm" label={`Active contacts (${result.window_hours} h)`} value={`${result.active_contacts} / ${result.cap}`} tone={result.remaining === 0 ? "warning" : "default"} />
            <StatTile size="sm" label="Remaining" value={result.remaining} tone={result.remaining === 0 ? "danger" : "success"} />
            <StatTile
              size="sm"
              label="Next eligible"
              value={result.next_eligible_at ? fmtDateTime(result.next_eligible_at) : result.remaining > 0 ? "Now" : "—"}
              hint={result.next_eligible_at ? relativeTime(result.next_eligible_at) : undefined}
            />
          </div>
          {result.contacts.length === 0 ? (
            <p className="rounded-xl border border-line bg-surface-subtle px-4 py-3 text-[13px] text-ink-muted">No campaign contacts in the current window.</p>
          ) : (
            <div className="rounded-xl border border-line">
              <Table>
                <THead>
                  <TR>
                    <TH>When (EAT)</TH>
                    <TH>Campaign</TH>
                    <TH>Run</TH>
                    <TH>Channel</TH>
                    <TH>State</TH>
                    <TH>Source</TH>
                  </TR>
                </THead>
                <TBody>
                  {result.contacts.map((c, i) => (
                    <TR key={i}>
                      <TD className="whitespace-nowrap">{fmtDateTime(c.at)}</TD>
                      <TD>{c.campaign_name ?? (c.campaign_id ? `#${c.campaign_id}` : "—")}</TD>
                      <TD>
                        {c.run_id ? (
                          <Link href={`/runs?run=${c.run_id}`} className="focus-ring rounded text-accent-ink hover:underline">
                            #{c.run_id}
                          </Link>
                        ) : (
                          "—"
                        )}
                      </TD>
                      <TD>{c.channel}</TD>
                      <TD>
                        <Badge tone={STATE_TONE[c.state] ?? "neutral"}>{c.state}</Badge>
                      </TD>
                      <TD className="text-ink-muted">{c.source}</TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
