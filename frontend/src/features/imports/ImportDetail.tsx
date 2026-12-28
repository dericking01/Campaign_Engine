"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, RefreshCcw, ShieldCheck, XCircle } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { ImportPreview } from "@/types";
import { BarList } from "@/components/charts/BarList";
import {
  Alert,
  Badge,
  Button,
  Drawer,
  ErrorState,
  Input,
  Section,
  Select,
  SkeletonTiles,
  StatTile,
  useConfirm,
  useToast,
} from "@/components/ui";
import { errorMessage } from "@/lib/hooks";
import { fmtNumber } from "@/lib/format";

const RETRIABLE_STATUSES = ["IMPORT_CREATED", "UPLOADED", "VALIDATING", "FAILED"];

/** Import detail drawer: live preview (polled every 3 s), samples and the
 * approve / reject / retry actions. */
export function ImportDetail({
  importId,
  bases,
  onClose,
  onChanged,
}: {
  importId: number | null;
  bases: { id: number; name: string }[];
  onClose: () => void;
  onChanged: () => void;
}) {
  const { can } = useAuth();
  const confirm = useConfirm();
  const toast = useToast();
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [newBaseName, setNewBaseName] = useState("");
  const [dndListName, setDndListName] = useState("");
  const [targetBaseId, setTargetBaseId] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    setPreview(null);
    setError(null);
    setNewBaseName("");
    setDndListName("");
    setTargetBaseId("");
    if (importId == null) return;
    let cancelled = false;
    const poll = () =>
      api
        .previewImport(importId)
        .then((p) => {
          if (!cancelled) {
            setPreview(p);
            setError(null);
          }
        })
        .catch((e) => !cancelled && setError(e));
    poll();
    const interval = setInterval(poll, 3000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [importId]);

  async function run(name: string, fn: () => Promise<unknown>, ok: string, description?: string) {
    setBusy(name);
    try {
      await fn();
      toast.success(ok, description);
      onChanged();
    } catch (err) {
      toast.error(`Could not ${name}`, errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function onApprove() {
    if (importId == null || !preview) return;
    const isDnd = preview.import_kind === "DND";
    if (isDnd && !dndListName.trim()) return;
    if (!isDnd && !targetBaseId && !newBaseName.trim()) return;
    const targetLabel = isDnd
      ? `DND list "${dndListName.trim()}"`
      : targetBaseId
        ? `a new version of "${bases.find((b) => String(b.id) === targetBaseId)?.name ?? `base #${targetBaseId}`}"`
        : `new base "${newBaseName.trim()}"`;
    const ok = await confirm({
      title: `Approve and commit import #${importId}?`,
      description: `This commits ${fmtNumber(preview.valid_rows)} valid rows to production data as ${targetLabel}. Invalid and duplicate rows are not committed.`,
      body: isDnd ? (
        <p>Customers on this list are excluded from campaigns once the list is active.</p>
      ) : (
        <p>Campaigns using this base will target the committed version from their next audience generation.</p>
      ),
      confirmLabel: "Approve & commit",
    });
    if (ok === null) return;
    await run(
      "approve",
      () =>
        api.approveImport(
          importId,
          isDnd ? { dnd_list_name: dndListName.trim() } : targetBaseId ? { base_id: Number(targetBaseId) } : { new_base_name: newBaseName.trim() }
        ),
      `Import #${importId} approved`,
      `Committing to ${targetLabel}.`
    );
  }

  async function onReject() {
    if (importId == null) return;
    const ok = await confirm({
      title: `Reject import #${importId}?`,
      description: "The staged rows are discarded and nothing is committed. Upload the file again to retry.",
      confirmLabel: "Reject import",
      tone: "danger",
    });
    if (ok === null) return;
    await run("reject", () => api.rejectImport(importId), `Import #${importId} rejected`);
  }

  const isDnd = preview?.import_kind === "DND";
  const approvable = preview?.status === "PREVIEW_READY" && can("import:approve");
  const approveDisabled = isDnd ? !dndListName.trim() : !targetBaseId && !newBaseName.trim();

  return (
    <Drawer
      open={importId != null}
      onClose={onClose}
      width="lg"
      title={`Import #${importId ?? ""}`}
      description={preview ? `${preview.import_kind} import` : undefined}
      headerAction={preview ? <Badge dot>{preview.status}</Badge> : undefined}
      footer={
        approvable ? (
          <>
            <Button variant="danger" icon={<XCircle />} loading={busy === "reject"} onClick={onReject}>
              Reject
            </Button>
            <Button icon={<ShieldCheck />} loading={busy === "approve"} disabled={approveDisabled} onClick={onApprove}>
              Approve &amp; commit
            </Button>
          </>
        ) : undefined
      }
    >
      {error != null && !preview ? (
        <ErrorState error={error} compact />
      ) : !preview ? (
        <SkeletonTiles count={4} />
      ) : (
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatTile size="sm" label="Total rows" value={fmtNumber(preview.total_rows)} />
            <StatTile size="sm" label="Valid" tone="success" value={fmtNumber(preview.valid_rows)} />
            <StatTile size="sm" label="Invalid" tone="danger" value={fmtNumber(preview.invalid_rows)} />
            <StatTile size="sm" label="Duplicates" tone="warning" value={fmtNumber(preview.duplicate_rows)} />
          </div>

          {preview.zone_distribution && Object.keys(preview.zone_distribution).length > 0 && (
            <div>
              <p className="eyebrow mb-3">Zone distribution</p>
              <BarList
                ariaLabel="Rows by zone"
                items={Object.entries(preview.zone_distribution)
                  .sort((a, b) => b[1] - a[1])
                  .map(([zone, n]) => ({ key: zone, label: zone, value: n }))}
              />
            </div>
          )}

          {preview.sample_rows && (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div>
                <p className="mb-2 flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
                  <CheckCircle2 className="h-3.5 w-3.5 text-success" aria-hidden="true" /> Sample valid rows
                </p>
                <div className="scrollbar-thin max-h-56 overflow-auto rounded-xl border border-line bg-surface-sunken p-3 font-mono text-[11.5px] leading-relaxed text-ink-muted">
                  {preview.sample_rows.valid.length === 0 ? (
                    <span className="text-ink-faint">None</span>
                  ) : (
                    preview.sample_rows.valid.slice(0, 10).map((r, idx) => (
                      <div key={idx} className="truncate">
                        {JSON.stringify(r)}
                      </div>
                    ))
                  )}
                </div>
              </div>
              {preview.sample_rows.rejected.length > 0 && (
                <div>
                  <p className="mb-2 flex items-center gap-1.5 text-[12.5px] font-semibold text-ink">
                    <AlertTriangle className="h-3.5 w-3.5 text-warning" aria-hidden="true" /> Sample rejected rows
                  </p>
                  <ul className="scrollbar-thin max-h-56 space-y-1 overflow-auto rounded-xl border border-line bg-surface-sunken p-3 text-[12px] leading-relaxed text-ink-muted">
                    {preview.sample_rows.rejected.slice(0, 10).map((r) => (
                      <li key={r.row_number} className="truncate">
                        Row {r.row_number}: <span className="font-medium text-ink">{r.validation_status}</span> ({r.rejection_reason})
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}

          {can("import:create") && RETRIABLE_STATUSES.includes(preview.status) && (
            <Alert
              tone="warning"
              title={preview.status === "VALIDATING" ? "Still staging" : "Staging hasn't started or didn't complete"}
              action={
                <Button
                  size="sm"
                  variant="outline"
                  icon={<RefreshCcw />}
                  loading={busy === "retry staging"}
                  onClick={() =>
                    run(
                      "retry staging",
                      () => api.retryStaging(importId!),
                      `Import #${importId} staging retriggered`,
                      "Partial data from the interrupted attempt is discarded and the file is re-streamed from scratch."
                    )
                  }
                >
                  Retry staging
                </Button>
              }
            >
              {preview.status === "VALIDATING"
                ? "If this seems stuck (for example the worker was interrupted), retry re-streams the file from scratch; any partial data is discarded first."
                : "Retry to stage the file again."}
            </Alert>
          )}

          {approvable && (
            <Section
              title="Approve into"
              description="Nothing reaches production data until you approve. Choose the commit target, then use Approve & commit below."
            >
              {isDnd ? (
                <Input
                  label="DND list name"
                  value={dndListName}
                  onChange={(e) => setDndListName(e.target.value)}
                  placeholder="e.g. National DND"
                  required
                />
              ) : (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Select label="Target base" value={targetBaseId} onChange={(e) => setTargetBaseId(e.target.value)}>
                    <option value="">New base…</option>
                    {bases.map((b) => (
                      <option key={b.id} value={b.id}>
                        Update existing: {b.name}
                      </option>
                    ))}
                  </Select>
                  {!targetBaseId && (
                    <Input
                      label="New base name"
                      value={newBaseName}
                      onChange={(e) => setNewBaseName(e.target.value)}
                      placeholder="e.g. National Base 2026-08"
                      required
                    />
                  )}
                </div>
              )}
            </Section>
          )}

          {can("import:approve") && ["APPROVED", "COMMITTING"].includes(preview.status) && (
            <Section
              title="Commit in progress"
              description="The commit is running or was interrupted. If it does not finish, retry the commit into the same target."
            >
              <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
                {preview.import_kind === "BASE" && (
                  <Select wrapperClassName="flex-1" label="Target base" value={targetBaseId} onChange={(e) => setTargetBaseId(e.target.value)}>
                    <option value="">Select the base it was approved into…</option>
                    {bases.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name}
                      </option>
                    ))}
                  </Select>
                )}
                {preview.import_kind === "DND" && (
                  <Input wrapperClassName="flex-1" label="DND list name" value={dndListName} onChange={(e) => setDndListName(e.target.value)} />
                )}
                <Button
                  variant="outline"
                  icon={<RefreshCcw />}
                  loading={busy === "retry commit"}
                  onClick={() =>
                    run(
                      "retry commit",
                      () =>
                        api.retryCommit(
                          importId!,
                          preview.import_kind === "DND" ? { dnd_list_name: dndListName.trim() } : { base_id: Number(targetBaseId) || undefined }
                        ),
                      `Commit of import #${importId} retried`
                    )
                  }
                >
                  Retry commit
                </Button>
              </div>
            </Section>
          )}
        </div>
      )}
    </Drawer>
  );
}
