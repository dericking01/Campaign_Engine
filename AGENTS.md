# AfyaCall Campaign Engine: rules for agents and contributors

Permanent business rules. Details and history are in `docs/decisions.md`.

## DND, blacklist and churn are distinct (owner decision, 2026-12-29)

- **DND:** only from the authoritative DND tables and approved DND lists
  (`campaign.dnd_lists` / `dnd_records`, managed at `/dnd`).
- **Blacklist:** only from its own authoritative blacklist sources.
- **Churn:** product opt-outs are normal subscription churn. They are never
  DND and never blacklist entries. Churn belongs in lifecycle analytics,
  campaign performance and retention reporting.
- Never convert churn, former subscription status or unrelated customer
  flags (for example `customer.customers.dnd_enabled`) into DND or
  blacklist entries. Do not import the 1,092 `dnd_enabled` numbers as a
  DND list.
- Keep genuine, verified no-contact preferences and existing exclusions.
- Do not reopen this decision.

## Cooldowns start with the engine (owner decision, 2026-12-30)

- The engine is independent of the legacy PHP runner. Campaign cooldowns
  (`campaign.cooldown_state`) come only from the engine's own runs.
- Legacy contact history is never imported, neither as cooldowns nor
  into the frequency ledger. The legacy importer was removed; its 9.16M
  cooldown rows and the 8.44M legacy frequency rows were deleted. The
  2-per-7-days cap counts the engine's own sends.
- Do not reopen this decision.

## Dispatch safeguards (never weaken)

- At most 2 campaign messages per MSISDN in any rolling 7 days.
- Campaign hours are 08:00 to 18:30 EAT.
- DND and blacklist enforcement, subscription freshness and eligibility
  rules apply to every send.
- Keep duplicate-send prevention, durable claims and recovery, and
  ambiguous-submission protection.
- Keep approval and content integrity, and the kill switches.
- Effective throughput ceiling is 195 TPS (200 permitted, 2.5 % margin). It
  is shared by all channels and enforced in Redis, fail-closed.
- DLRs are disabled at the SMSC. SENT means accepted by the gateway, not
  delivered to the handset.

## Working rules

- No schema changes outside the `campaign` schema. Queries against external
  schemas are bounded and read-only.
- Never commit customer data, credentials or generated benchmark files.
