"use client";

import { useState } from "react";
import { FileText, FolderSearch, Save, UploadCloud } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import { ImportDetail } from "@/features/imports/ImportDetail";
import type { DropFile, ImportProfile, ImportSummary } from "@/types";
import { PageHeader } from "@/components/PageHeader";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DataTable,
  EmptyState,
  ErrorState,
  Input,
  Segmented,
  Select,
  useToast,
  type Column,
} from "@/components/ui";
import { cn } from "@/lib/cn";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtDateTime, fmtNumber } from "@/lib/format";

export default function ImportsPage() {
  const { can } = useAuth();
  const toast = useToast();
  const imports = useResource(() => api.imports() as Promise<ImportSummary[]>, []);
  const profiles = useResource(() => api.importProfiles(), []);
  const bases = useResource(() => api.bases() as Promise<{ id: number; name: string }[]>, []);
  const [dropFiles, setDropFiles] = useState<DropFile[] | null>(null);
  const [scanning, setScanning] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [uploadKind, setUploadKind] = useState<"BASE" | "DND">("BASE");
  const [profileId, setProfileId] = useState("");
  const [pf, setPf] = useState({ name: "", delimiter: ",", msisdn: "", territory: "" });
  const [savingProfile, setSavingProfile] = useState(false);
  const [creatingFrom, setCreatingFrom] = useState<string | null>(null);

  async function onSaveProfile() {
    setSavingProfile(true);
    try {
      const body: Omit<ImportProfile, "id"> = {
        name: pf.name,
        delimiter: pf.delimiter,
        encoding: "utf-8",
        by_header: { msisdn: pf.msisdn, ...(pf.territory ? { territory: pf.territory } : {}) },
        by_position: {},
      };
      await api.saveImportProfile(body);
      toast.success(`Import profile "${pf.name}" saved`);
      setPf({ name: "", delimiter: ",", msisdn: "", territory: "" });
      profiles.reload();
    } catch (err) {
      toast.error("Could not save profile", errorMessage(err));
    } finally {
      setSavingProfile(false);
    }
  }

  async function upload(file: File) {
    setUploading(true);
    try {
      const result = await api.uploadImport(file, uploadKind, profileId ? Number(profileId) : undefined);
      toast.success(`Upload accepted as import #${result.id}`, `${uploadKind} import — staging in progress.`);
      imports.reload();
      setSelectedId(result.id);
    } catch (err) {
      toast.error("Upload failed", errorMessage(err));
    } finally {
      setUploading(false);
    }
  }

  async function onScanDropPath() {
    setScanning(true);
    try {
      setDropFiles(await api.scanDropPath());
    } catch (err) {
      toast.error("Could not scan the drop path", errorMessage(err));
    } finally {
      setScanning(false);
    }
  }

  async function onCreateFromDrop(filename: string) {
    setCreatingFrom(filename);
    try {
      const result = await api.createFromDrop(filename, uploadKind, profileId ? Number(profileId) : undefined);
      toast.success(`Import #${result.id} created from ${filename}`, `${uploadKind} import — staging in progress.`);
      imports.reload();
      setSelectedId(result.id);
    } catch (err) {
      toast.error("Could not create import", errorMessage(err));
    } finally {
      setCreatingFrom(null);
    }
  }

  const columns: Column<ImportSummary>[] = [
    {
      id: "file",
      header: "File",
      accessor: (i) => i.original_filename ?? "",
      cell: (i) => <span className="font-medium text-ink">{i.original_filename ?? "—"}</span>,
      hideable: false,
    },
    { id: "kind", header: "Kind", accessor: (i) => i.import_kind, cell: (i) => <Badge tone="neutral">{i.import_kind}</Badge> },
    { id: "source", header: "Source", accessor: (i) => i.source_type, cell: (i) => <span className="text-ink-muted">{i.source_type.replace("_", " ").toLowerCase()}</span> },
    { id: "status", header: "Status", accessor: (i) => i.status, cell: (i) => <Badge dot>{i.status}</Badge> },
    { id: "valid", header: "Valid", accessor: (i) => i.valid_rows, align: "right", cell: (i) => fmtNumber(i.valid_rows) },
    { id: "invalid", header: "Invalid", accessor: (i) => i.invalid_rows, align: "right", cell: (i) => fmtNumber(i.invalid_rows) },
    { id: "dup", header: "Duplicates", accessor: (i) => i.duplicate_rows, align: "right", cell: (i) => fmtNumber(i.duplicate_rows) },
    { id: "created", header: "Created", accessor: (i) => i.created_at, searchable: false, cell: (i) => <span className="whitespace-nowrap text-ink-muted">{fmtDateTime(i.created_at)}</span> },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      menuLabel: "Actions",
      hideable: false,
      align: "right",
      cell: (i) => (
        <Button size="sm" variant="ghost" onClick={() => setSelectedId(i.id)}>
          Open
        </Button>
      ),
    },
  ];

  const statusOptions = Array.from(new Set((imports.data ?? []).map((i) => i.status)))
    .sort()
    .map((s) => ({ value: s, label: s.replace(/_/g, " ") }));

  return (
    <>
      <PageHeader
        title="Data Imports"
        description="Upload a TXT/CSV base or DND file, or trigger a controlled server-drop import. Nothing commits to production data until you explicitly approve it."
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
        <Card className="lg:col-span-3">
          <CardHeader
            title="Import settings"
            description="Apply to both upload and server drop. DND imports use the same staging pipeline; only the commit target differs."
          />
          <div className="space-y-4">
            <div>
              <p className="mb-1.5 text-[13px] font-medium text-ink-muted" id="import-kind-label">
                Import kind
              </p>
              <Segmented
                aria-label="Import kind"
                value={uploadKind}
                onChange={setUploadKind}
                options={[
                  { value: "BASE", label: "Base" },
                  { value: "DND", label: "DND" },
                ]}
              />
            </div>
            <Select label="Column mapping" value={profileId} onChange={(e) => setProfileId(e.target.value)}>
              <option value="">Auto-detect from header (MSISDN, TERRITORY, …)</option>
              {(profiles.data ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  Profile: {p.name} (msisdn = {p.by_header.msisdn ?? `col ${p.by_position.msisdn}`})
                </option>
              ))}
            </Select>
            {can("import:approve") && (
              <details className="group rounded-xl border border-line bg-surface-subtle/60 p-4">
                <summary className="focus-ring cursor-pointer list-none rounded text-[13px] font-medium text-ink">
                  <span className="mr-1 inline-block transition-transform group-open:rotate-90" aria-hidden="true">
                    ›
                  </span>
                  New import profile (recurring file format)
                </summary>
                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Input size="sm" label="Name" value={pf.name} onChange={(e) => setPf({ ...pf, name: e.target.value })} />
                  <Input size="sm" label="Delimiter" value={pf.delimiter} maxLength={1} onChange={(e) => setPf({ ...pf, delimiter: e.target.value })} />
                  <Input size="sm" label="MSISDN column header" value={pf.msisdn} onChange={(e) => setPf({ ...pf, msisdn: e.target.value })} />
                  <Input
                    size="sm"
                    label="Zone/territory column (optional)"
                    value={pf.territory}
                    onChange={(e) => setPf({ ...pf, territory: e.target.value })}
                  />
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  className="mt-3"
                  icon={<Save />}
                  loading={savingProfile}
                  onClick={onSaveProfile}
                  disabled={!pf.name || !pf.msisdn}
                >
                  Save profile
                </Button>
              </details>
            )}
          </div>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader title="Upload a file" description="CSV or TXT, streamed directly to staging." />
          {can("import:create") ? (
            <label
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                const f = e.dataTransfer.files?.[0];
                if (f && !uploading) void upload(f);
              }}
              className={cn(
                "relative flex cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-colors",
                "focus-within:border-focus focus-within:ring-[3px] focus-within:ring-focus/20",
                uploading
                  ? "cursor-wait border-line bg-surface-sunken"
                  : dragging
                    ? "border-accent bg-accent-soft"
                    : "border-line-strong hover:border-accent/50 hover:bg-surface-subtle"
              )}
            >
              <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-accent-soft text-accent-ink">
                <UploadCloud className="h-5 w-5" aria-hidden="true" />
              </span>
              <span className="text-[14px] font-medium text-ink">{uploading ? "Uploading…" : "Choose a file or drop it here"}</span>
              <span className="text-[12px] text-ink-faint">
                .csv or .txt · imported as {uploadKind === "BASE" ? "a base" : "a DND list"}
              </span>
              <input
                type="file"
                accept=".csv,.txt"
                disabled={uploading}
                aria-label="Choose an import file"
                className="sr-only"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) void upload(f);
                }}
              />
            </label>
          ) : (
            <EmptyState compact icon={<UploadCloud />} title="Restricted" description="Your role cannot create imports." />
          )}
        </Card>
      </div>

      <Card className="mt-6" padded={false}>
        <div className="p-5 pb-0 sm:p-6 sm:pb-0">
          <CardHeader
            title="Server drop path"
            description="Files placed in the controlled incoming directory. Nothing is processed automatically."
            action={
              can("import:create") ? (
                <Button variant="outline" size="sm" icon={<FolderSearch />} loading={scanning} onClick={onScanDropPath}>
                  Scan incoming files
                </Button>
              ) : undefined
            }
          />
        </div>
        {dropFiles == null ? (
          <p className="px-6 pb-6 text-[13px] text-ink-muted">Scan to list files waiting in the drop directory.</p>
        ) : dropFiles.length === 0 ? (
          <EmptyState compact icon={<FolderSearch />} title="No files found in the drop directory" />
        ) : (
          <ul className="divide-y divide-line border-t border-line">
            {dropFiles.map((f) => (
              <li key={f.filename} className="flex flex-wrap items-center gap-3 px-6 py-3">
                <FileText className="h-4 w-4 text-ink-faint" aria-hidden="true" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13.5px] font-medium text-ink">{f.filename}</span>
                  <span className="block text-[12px] text-ink-faint" data-tabular>
                    {(f.size_bytes / (1024 * 1024)).toFixed(1)} MB · {f.detected_format} · modified {fmtDateTime(f.modified_at)}
                  </span>
                </span>
                {can("import:create") && (
                  <Button size="sm" variant="outline" loading={creatingFrom === f.filename} onClick={() => onCreateFromDrop(f.filename)}>
                    Create import
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card className="mt-6" padded={false}>
        <div className="p-5 pb-0 sm:p-6 sm:pb-0">
          <CardHeader title="Import history" />
        </div>
        {imports.error && !imports.data ? (
          <ErrorState error={imports.error} onRetry={imports.reload} />
        ) : (
          <DataTable
            id="imports"
            data={imports.data}
            loading={imports.loading}
            columns={columns}
            rowKey={(i) => i.id}
            searchPlaceholder="Search imports…"
            initialSort={{ id: "created", desc: true }}
            filters={[
              {
                id: "kind",
                label: "Kind",
                options: [
                  { value: "BASE", label: "Base" },
                  { value: "DND", label: "DND" },
                ],
              },
              { id: "status", label: "Status", options: statusOptions },
            ]}
            rowClassName={(i) => (selectedId === i.id ? "bg-accent-soft/40" : undefined)}
            onRowClick={(i) => setSelectedId(i.id)}
            empty={<EmptyState icon={<FileText />} title="No imports yet" description="Upload a file or scan the drop path to start." />}
          />
        )}
      </Card>

      <ImportDetail
        importId={selectedId}
        bases={bases.data ?? []}
        onClose={() => setSelectedId(null)}
        onChanged={imports.reload}
      />
    </>
  );
}
