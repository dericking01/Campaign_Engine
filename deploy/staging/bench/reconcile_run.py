"""Reconcile one staging run's messages against everything the mock gateway
received, independent of timing windows (works across pauses/resumes and
worker restarts).

Usage: python3 reconcile_run.py <run_id> [<run_id> ...]

Both sides are reduced to sha256(msisdn)[:16] inside their own container, so
no MSISDN reaches this process or its output. For each run, per channel tag:

  - every SENT message has exactly one accepted mock submission,
  - no recipient of the run was accepted more than once,
  - no accepted submission belongs to a message that is not SENT
    (FAILED_UNCONFIRMED is reported separately: the gateway may have it).

Rotation/cooldown keep runs' recipients disjoint, so matching on recipient
hash is unambiguous; the script verifies that assumption (overlap with any
other run's recipients is reported).
"""

from __future__ import annotations

import collections
import json
import subprocess
import sys

import stg

_MOCK = r"""
import hashlib, json, sys
wanted = set(sys.stdin.read().split())
for line in open("/data/submissions.jsonl"):
    try:
        m = json.loads(line)
    except ValueError:
        continue
    h = hashlib.sha256(m["to"].encode()).hexdigest()[:16]
    if h in wanted:
        print(json.dumps({"to": h, "accepted": bool(m.get("accepted")), "text": (m.get("text") or "")[:40]}))
"""


# Staff copies go to the same roster every run, so they are excluded here
# (same rule as migration 0014).
NOT_STAFF = ("not exists (select 1 from campaign.staff_contacts sc "
             "where sc.msisdn = m.customer_msisdn)")


def run_messages(rid: int) -> list[tuple[str, str, str]]:
    rows = stg.psql(
        "select encode(sha256(convert_to(customer_msisdn,'UTF8')),'hex'), channel, status "
        f"from campaign.messages m where campaign_run_id={rid} and {NOT_STAFF}")
    return [(h[:16], ch, st) for h, ch, st in rows]


def mock_hits(hashes: set[str]) -> list[dict]:
    out = subprocess.run(["docker", "exec", "-i", f"{stg.PROJECT}-mock-kannel-1", "python3", "-c", _MOCK],
                         input="\n".join(hashes), capture_output=True, text=True, timeout=3600, check=True)
    return [json.loads(ln) for ln in out.stdout.splitlines() if ln]


def reconcile(rid: int) -> dict:
    msgs = run_messages(rid)
    by_status = collections.Counter(st for _, _, st in msgs)
    sent = collections.Counter(h for h, _, st in msgs if st == "SENT")
    unconfirmed = {h for h, _, st in msgs if st == "FAILED_UNCONFIRMED"}
    hits = mock_hits({h for h, _, _ in msgs})
    accepted = collections.Counter(m["to"] for m in hits if m["accepted"])
    sent_missing = sum(1 for h in sent if accepted[h] < sent[h])
    accepted_not_sent = sum(n for h, n in accepted.items() if h not in sent and h not in unconfirmed)
    unconfirmed_at_gateway = sum(1 for h in unconfirmed if accepted[h])
    dup = sum(1 for h, n in accepted.items() if n > max(1, sent[h]))
    other = int(stg.psql(
        "select count(*) from campaign.messages a join campaign.messages b "
        "on a.customer_msisdn=b.customer_msisdn and a.campaign_run_id<>b.campaign_run_id "
        f"where a.campaign_run_id={rid} and b.status='SENT' and a.status='SENT' "
        f"and {NOT_STAFF.replace('m.', 'a.')}")[0][0])
    res = {
        "run_id": rid, "messages": len(msgs), "db_by_status": dict(by_status),
        "mock_accepted_for_run_recipients": sum(accepted.values()),
        "sent_without_gateway_record": sent_missing,
        "accepted_but_not_sent_or_unconfirmed": accepted_not_sent,
        "failed_unconfirmed_seen_by_gateway": unconfirmed_at_gateway,
        "recipients_accepted_more_than_once": dup,
        "recipients_also_sent_by_another_run": other,
    }
    res["RECONCILED"] = (sent_missing == 0 and accepted_not_sent == 0 and dup == 0
                         and sum(accepted.values()) - sum(accepted[h] for h in unconfirmed) == sum(sent.values()))
    return res


if __name__ == "__main__":
    for a in sys.argv[1:]:
        print(json.dumps(reconcile(int(a))), flush=True)
