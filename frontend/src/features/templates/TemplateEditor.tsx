"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Archive, CheckCircle2, Copy, Eye, History, Info, Plus, RotateCcw, Save, Server, Variable } from "lucide-react";
import { api } from "@/services/api";
import { useAuth } from "@/features/auth/AuthProvider";
import type { CampaignType, Channel, MessageTemplate, TemplateLanguage, TemplatePreview, TemplateVersion } from "@/types";
import { CAMPAIGN_TYPES } from "@/types";
import {
  Alert,
  Badge,
  Button,
  DataTable,
  Drawer,
  EmptyState,
  ErrorState,
  Input,
  Select,
  SkeletonRows,
  StatTile,
  TabPanel,
  Tabs,
  Textarea,
  useConfirm,
  useToast,
} from "@/components/ui";
import { useBreadcrumbs } from "@/components/shell/Breadcrumbs";
import { errorMessage, useDebounced, useResource } from "@/lib/hooks";
import { fmtDateTime, fmtNumber, humanize } from "@/lib/format";
import { extractVariables, renderTemplate } from "@/lib/sms";
import { EncodingMeter } from "./EncodingMeter";
import { CHANNELS, LANGUAGE_LABEL } from "./constants";

type Tab = "content" | "preview" | "versions" | "usage";

interface FormState {
  name: string;
  channel: Channel;
  language: TemplateLanguage;
  category: string;
  product_code: string;
  campaign_type: CampaignType | "";
  body: string;
  variables: Record<string, string>;
}

const EMPTY: FormState = {
  name: "",
  channel: "SMS",
  language: "sw",
  category: "",
  product_code: "",
  campaign_type: "",
  body: "",
  variables: {},
};

function fromTemplate(t: MessageTemplate): FormState {
  return {
    name: t.name,
    channel: t.channel,
    language: t.language,
    category: t.category ?? "",
    product_code: t.product_code ?? "",
    campaign_type: t.campaign_type ?? "",
    body: t.current_version.body,
    variables: { ...t.current_version.variables },
  };
}

function sameVars(a: Record<string, string>, b: Record<string, string>) {
  const ka = Object.keys(a).filter((k) => a[k] !== "");
  const kb = Object.keys(b).filter((k) => b[k] !== "");
  return ka.length === kb.length && ka.every((k) => a[k] === b[k]);
}

/** Create / edit a message template: content with live encoding, variable
 * fallbacks, preview, version history, usage and lifecycle actions. */
export function TemplateEditor({
  open,
  templateId,
  onClose,
  onChanged,
}: {
  open: boolean;
  /** null = create a new template */
  templateId: number | null;
  onClose: () => void;
  onChanged: (t?: MessageTemplate) => void;
}) {
  const { can } = useAuth();
  const toast = useToast();
  const confirm = useConfirm();
  const [currentId, setCurrentId] = useState<number | null>(templateId);
  const [tab, setTab] = useState<Tab>("content");
  const [form, setForm] = useState<FormState>(EMPTY);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [serverPreview, setServerPreview] = useState<TemplatePreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const bodyRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    setCurrentId(templateId);
    setTab("content");
    setServerPreview(null);
    setPreviewError(null);
    if (templateId == null) setForm(EMPTY);
  }, [templateId, open]);

  const tpl = useResource(open && currentId != null ? () => api.template(currentId) : null, [currentId, open]);
  const t = tpl.data && tpl.data.id === currentId ? tpl.data : null;
  useEffect(() => {
    if (t) setForm(fromTemplate(t));
  }, [t]);

  const defs = useResource(open ? () => api.templateVariables() : null, [open]);
  const versions = useResource(open && currentId != null && tab === "versions" ? () => api.templateVersions(currentId) : null, [currentId, tab, open]);
  const usage = useResource(open && currentId != null && tab === "usage" ? () => api.templateUsage(currentId) : null, [currentId, tab, open]);

  const debouncedBody = useDebounced(form.body, 400);
  const analysis = useResource(
    open && debouncedBody.trim() ? () => api.analyzeTemplate(debouncedBody) : null,
    [debouncedBody, open]
  );

  useBreadcrumbs(open ? [{ label: t ? t.name : currentId == null ? "New template" : "Template" }] : []);

  const isNew = currentId == null;
  const archived = t?.status === "ARCHIVED";
  const canEdit = isNew ? can("campaign:create") : can("campaign:configure") && !archived;
  const usedVars = useMemo(() => extractVariables(form.body), [form.body]);
  const known = defs.data ? new Set(defs.data.map((d) => d.name)) : null;
  const unknownVars = known ? usedVars.filter((v) => !known.has(v)) : [];
  const exampleFor = (name: string) => defs.data?.find((d) => d.name === name)?.example;
  const sampleValues = Object.fromEntries(usedVars.map((v) => [v, form.variables[v] || exampleFor(v) || ""]));
  const rendered = renderTemplate(form.body, sampleValues);

  const contentChanged = !!t && (form.body !== t.current_version.body || !sameVars(pick(form.variables, usedVars), t.current_version.variables));
  const metaChanged =
    !!t &&
    (form.name !== t.name ||
      form.language !== t.language ||
      form.category !== (t.category ?? "") ||
      form.product_code !== (t.product_code ?? "") ||
      form.campaign_type !== (t.campaign_type ?? ""));
  const dirty = isNew ? form.name.trim() !== "" || form.body.trim() !== "" : contentChanged || metaChanged;

  function set<K extends keyof FormState>(k: K, v: FormState[K]) {
    setForm((f) => ({ ...f, [k]: v }));
  }

  function insertVariable(name: string) {
    const el = bodyRef.current;
    const token = `{{${name}}}`;
    if (!el) return set("body", form.body + token);
    const start = el.selectionStart ?? form.body.length;
    const end = el.selectionEnd ?? start;
    const next = form.body.slice(0, start) + token + form.body.slice(end);
    set("body", next);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + token.length, start + token.length);
    });
  }

  async function save() {
    if (!form.name.trim()) return toast.error("Name is required");
    if (!form.body.trim()) return toast.error("Message body is required");
    setSaving(true);
    const variables = pick(form.variables, usedVars);
    try {
      let saved: MessageTemplate;
      if (isNew) {
        saved = await api.createTemplate({
          name: form.name.trim(),
          channel: form.channel,
          language: form.language,
          category: form.category.trim() || null,
          product_code: form.product_code.trim() || null,
          campaign_type: form.campaign_type || null,
          body: form.body,
          variables,
        });
        toast.success("Template created", "Saved as a draft (version 1). It needs approval before campaigns can use it.");
      } else {
        saved = await api.updateTemplate(currentId!, {
          name: form.name.trim(),
          language: form.language,
          category: form.category.trim() || null,
          product_code: form.product_code.trim() || null,
          campaign_type: form.campaign_type || null,
          ...(contentChanged ? { body: form.body, variables } : {}),
        });
        toast.success(
          contentChanged ? `Saved as version ${saved.current_version.version}` : "Template details saved",
          contentChanged ? "The template is back in Draft and needs approval again." : undefined
        );
      }
      setCurrentId(saved.id);
      tpl.setData(saved);
      setForm(fromTemplate(saved));
      onChanged(saved);
    } catch (err) {
      toast.error("Could not save template", errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function lifecycle(kind: "approve" | "archive" | "duplicate") {
    if (!t) return;
    let name: string | null = "";
    if (kind === "approve") {
      if (
        (await confirm({
          title: `Approve “${t.name}” v${t.current_version.version}?`,
          description:
            "Approval applies to the current version only. Campaigns can then use it; any later edit to the body or variables creates a new draft version that needs approval again.",
          confirmLabel: "Approve version",
        })) === null
      )
        return;
    } else if (kind === "archive") {
      if (
        (await confirm({
          title: `Archive “${t.name}”?`,
          description: `Archived templates can no longer be chosen for new campaigns or variants.${
            t.usage_count ? ` It is currently used by ${t.usage_count} campaign variant(s); existing references keep their bound version.` : ""
          }`,
          confirmLabel: "Archive template",
          tone: "danger",
        })) === null
      )
        return;
    } else {
      name = await confirm({
        title: `Duplicate “${t.name}”`,
        description: "Creates a new draft with the current version's body and variables.",
        confirmLabel: "Duplicate",
        reason: { label: "Name for the copy (optional)", placeholder: `${t.name} (copy)` },
      });
      if (name === null) return;
    }
    setBusy(kind);
    try {
      const r =
        kind === "approve"
          ? await api.approveTemplate(t.id)
          : kind === "archive"
            ? await api.archiveTemplate(t.id)
            : await api.duplicateTemplate(t.id, name.trim() || undefined);
      if (kind === "duplicate") {
        toast.success("Template duplicated", `“${r.name}” was created as a draft.`);
        setCurrentId(r.id);
        setTab("content");
      } else {
        toast.success(kind === "approve" ? `Version ${r.current_version.version} approved` : "Template archived");
      }
      tpl.setData(r);
      onChanged(r);
    } catch (err) {
      toast.error(`Could not ${kind} template`, errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function renderOnServer() {
    if (!t) return;
    setPreviewError(null);
    try {
      setServerPreview(await api.previewTemplate(t.id, sampleValues));
    } catch (err) {
      setServerPreview(null);
      setPreviewError(errorMessage(err, "Server preview failed"));
    }
  }

  function restore(v: TemplateVersion) {
    setForm((f) => ({ ...f, body: v.body, variables: { ...v.variables } }));
    setTab("content");
    toast.info(`Version ${v.version} loaded into the editor`, "Save to make it the new current version.");
  }

  async function requestClose() {
    if (dirty && canEdit) {
      const ok = await confirm({
        title: "Discard unsaved changes?",
        description: "Your edits to this template have not been saved.",
        confirmLabel: "Discard",
        tone: "danger",
      });
      if (ok === null) return;
    }
    onClose();
  }

  const loadingExisting = !isNew && !t && tpl.loading;
  const loadError = !isNew && !t && tpl.error;

  return (
    <Drawer
      open={open}
      onClose={requestClose}
      width="xl"
      data-testid="template-editor"
      title={isNew ? "New message template" : t?.name ?? "Template"}
      description={
        t ? (
          <span className="flex flex-wrap items-center gap-2">
            <Badge dot>{t.status}</Badge>
            <span>
              v{t.current_version.version} · {t.channel} · {LANGUAGE_LABEL[t.language]} · updated {fmtDateTime(t.updated_at)}
            </span>
          </span>
        ) : isNew ? (
          "Drafts need approval before campaigns can use them."
        ) : undefined
      }
      footer={
        loadError ? undefined : (
          <>
            {t && can("campaign:configure") && (
              <Button variant="ghost" icon={<Copy />} loading={busy === "duplicate"} onClick={() => lifecycle("duplicate")}>
                Duplicate
              </Button>
            )}
            {t && can("campaign:configure") && !archived && (
              <Button variant="danger" icon={<Archive />} loading={busy === "archive"} onClick={() => lifecycle("archive")}>
                Archive
              </Button>
            )}
            <span className="hidden flex-1 sm:block" />
            {t && can("campaign:approve") && t.status === "DRAFT" && (
              <Button
                variant="outline"
                icon={<CheckCircle2 />}
                loading={busy === "approve"}
                disabled={dirty}
                title={dirty ? "Save your changes before approving" : undefined}
                onClick={() => lifecycle("approve")}
              >
                Approve v{t.current_version.version}
              </Button>
            )}
            {canEdit && (
              <Button icon={isNew ? <Plus /> : <Save />} loading={saving} disabled={!dirty} onClick={save}>
                {isNew ? "Create draft" : contentChanged ? "Save as new version" : "Save details"}
              </Button>
            )}
          </>
        )
      }
    >
      {loadError ? (
        <ErrorState error={tpl.error} moduleName="Template library" onRetry={tpl.reload} />
      ) : loadingExisting ? (
        <SkeletonRows rows={8} />
      ) : (
        <>
          {!isNew && (
            <Tabs
              idBase="tpl"
              className="mb-5"
              aria-label="Template sections"
              value={tab}
              onChange={setTab}
              items={[
                { key: "content", label: "Content", icon: <Variable /> },
                { key: "preview", label: "Preview", icon: <Eye /> },
                { key: "versions", label: "Versions", icon: <History /> },
                { key: "usage", label: "Usage", count: t?.usage_count ?? null },
              ]}
            />
          )}

          {(isNew || tab === "content") && (
            <TabPanel idBase="tpl" tabKey="content" className="space-y-5">
              {archived && <Alert tone="warning">This template is archived and read-only. Duplicate it to make changes.</Alert>}
              {contentChanged && t?.status === "APPROVED" && (
                <Alert tone="info">
                  Saving a body or variable change creates version {t.current_version.version + 1} and returns the template to
                  Draft; it needs approval again before campaigns use it.
                </Alert>
              )}
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Input label="Name" required value={form.name} disabled={!canEdit} onChange={(e) => set("name", e.target.value)} placeholder="e.g. Reactivation – Swahili short" />
                <div className="grid grid-cols-2 gap-4">
                  <Select
                    label="Channel"
                    value={form.channel}
                    disabled={!isNew}
                    hint={!isNew ? "Fixed after creation" : undefined}
                    onChange={(e) => set("channel", e.target.value as Channel)}
                  >
                    {CHANNELS.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </Select>
                  <Select label="Language" value={form.language} disabled={!canEdit} onChange={(e) => set("language", e.target.value as TemplateLanguage)}>
                    <option value="sw">Swahili</option>
                    <option value="en">English</option>
                  </Select>
                </div>
                <Input label="Category (optional)" value={form.category} disabled={!canEdit} onChange={(e) => set("category", e.target.value)} placeholder="e.g. reminder" />
                <div className="grid grid-cols-2 gap-4">
                  <Input label="Product code (optional)" value={form.product_code} disabled={!canEdit} onChange={(e) => set("product_code", e.target.value)} />
                  <Select label="Campaign type" value={form.campaign_type} disabled={!canEdit} onChange={(e) => set("campaign_type", e.target.value as CampaignType | "")}>
                    <option value="">Any</option>
                    {CAMPAIGN_TYPES.map((c) => (
                      <option key={c} value={c}>
                        {humanize(c)}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>

              <Textarea
                ref={bodyRef}
                label="Message body"
                required
                rows={6}
                value={form.body}
                disabled={!canEdit}
                onChange={(e) => set("body", e.target.value)}
                placeholder="Habari {{first_name}}! …"
                hint="Use {{variable}} placeholders; each needs a fallback for customers without that value."
                data-testid="template-body"
                labelAction={
                  canEdit && defs.data && defs.data.length > 0 ? (
                    <label className="inline-flex items-center gap-1.5 text-[12.5px] text-ink-muted">
                      <span className="sr-only">Insert variable</span>
                      <select
                        value=""
                        onChange={(e) => e.target.value && insertVariable(e.target.value)}
                        className="h-7 rounded-md border border-line-strong bg-surface px-2 text-[12.5px] text-ink focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20"
                      >
                        <option value="">+ Insert variable</option>
                        {defs.data.map((d) => (
                          <option key={d.name} value={d.name}>
                            {d.name} — {d.description}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : null
                }
              />

              <EncodingMeter
                rendered={rendered}
                channel={form.channel}
                server={form.body.trim() ? analysis.data : null}
                serverLoading={analysis.loading && !!form.body.trim()}
                serverError={analysis.error}
              />

              <section aria-labelledby="tpl-vars" className="rounded-xl border border-line p-4">
                <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
                  <h3 id="tpl-vars" className="text-[13.5px] font-semibold text-ink">
                    Variables &amp; fallbacks
                  </h3>
                  {defs.error ? (
                    <span className="text-[12px] text-ink-faint">Allowed variable list unavailable</span>
                  ) : null}
                </div>
                {usedVars.length === 0 ? (
                  <p className="text-[12.5px] text-ink-faint">No variables in this message.</p>
                ) : (
                  <div className="space-y-3">
                    {usedVars.map((v) => {
                      const def = defs.data?.find((d) => d.name === v);
                      const unknown = unknownVars.includes(v);
                      return (
                        <div key={v} className="grid grid-cols-1 gap-2 sm:grid-cols-[180px_minmax(0,1fr)] sm:items-start">
                          <div className="pt-2">
                            <code className="rounded bg-surface-sunken px-1.5 py-0.5 font-mono text-[12.5px] text-ink">{`{{${v}}}`}</code>
                            {def && <p className="mt-1 text-[11.5px] text-ink-faint">{def.description}</p>}
                            {unknown && <p className="mt-1 text-[11.5px] text-danger-ink">Not an allowed variable</p>}
                          </div>
                          <Input
                            size="sm"
                            aria-label={`Fallback for ${v}`}
                            value={form.variables[v] ?? ""}
                            disabled={!canEdit}
                            onChange={(e) => set("variables", { ...form.variables, [v]: e.target.value })}
                            placeholder={def?.example ? `Fallback, e.g. ${def.example}` : "Fallback text"}
                          />
                        </div>
                      );
                    })}
                  </div>
                )}
                {unknownVars.length > 0 && (
                  <Alert tone="warning" className="mt-3">
                    Unknown variable{unknownVars.length > 1 ? "s" : ""}: {unknownVars.map((v) => `{{${v}}}`).join(", ")}. The server only
                    substitutes the allowed names.
                  </Alert>
                )}
              </section>

              <div className="rounded-xl border border-line bg-surface-subtle/60 p-4">
                <p className="eyebrow mb-2">Live preview</p>
                <p className="whitespace-pre-wrap break-words text-[14px] leading-relaxed text-ink">{rendered || <span className="text-ink-faint">Nothing to preview yet.</span>}</p>
                <p className="mt-2 text-[11.5px] text-ink-faint">Rendered in the browser with fallbacks, or the variable examples where no fallback is set.</p>
              </div>
            </TabPanel>
          )}

          {!isNew && tab === "preview" && t && (
            <TabPanel idBase="tpl" tabKey="preview" className="space-y-4">
              <p className="text-[13px] text-ink-muted">
                Render the saved current version (v{t.current_version.version}) on the server with the fallback/example values below.
              </p>
              <div className="flex flex-wrap gap-2">
                {usedVars.map((v) => (
                  <Badge key={v} tone="neutral">
                    {v} = {sampleValues[v] || "∅"}
                  </Badge>
                ))}
              </div>
              <Button variant="outline" icon={<Server />} onClick={renderOnServer}>
                Render on server
              </Button>
              {contentChanged && <Alert tone="info">You have unsaved edits; the server renders the saved version.</Alert>}
              {previewError && <Alert tone="error">{previewError}</Alert>}
              {serverPreview && (
                <div className="rounded-2xl border border-line bg-surface-subtle p-5">
                  <div className="mx-auto max-w-sm rounded-2xl rounded-bl-md bg-accent-soft px-4 py-3 text-[14px] leading-relaxed text-ink shadow-soft">
                    <p className="whitespace-pre-wrap break-words">{serverPreview.text}</p>
                  </div>
                  <p className="mt-3 text-center text-[12px] text-ink-muted" data-tabular>
                    {serverPreview.analysis.encoding === "UCS2" ? "UCS-2" : "GSM-7"} · {serverPreview.analysis.characters} characters ·{" "}
                    {serverPreview.analysis.segments} segment{serverPreview.analysis.segments === 1 ? "" : "s"}
                  </p>
                </div>
              )}
            </TabPanel>
          )}

          {!isNew && tab === "versions" && (
            <TabPanel idBase="tpl" tabKey="versions">
              {versions.error ? (
                <ErrorState error={versions.error} moduleName="Version history" onRetry={versions.reload} compact />
              ) : !versions.data ? (
                <SkeletonRows rows={4} />
              ) : versions.data.length === 0 ? (
                <EmptyState icon={<History />} title="No versions yet" compact />
              ) : (
                <ol className="relative space-y-4 border-l border-line pl-5">
                  {versions.data.map((v) => {
                    const current = v.id === t?.current_version.id;
                    return (
                      <li key={v.id} className="relative">
                        <span
                          className={`absolute -left-[26px] top-1.5 h-2.5 w-2.5 rounded-full ring-4 ring-surface-raised ${current ? "bg-accent" : "bg-line-strong"}`}
                          aria-hidden="true"
                        />
                        <div className="rounded-xl border border-line bg-surface p-4">
                          <div className="mb-2 flex flex-wrap items-center gap-2">
                            <span className="text-[13.5px] font-semibold text-ink">Version {v.version}</span>
                            {current && <Badge tone="accent">Current</Badge>}
                            <span className="text-[12px] text-ink-faint">
                              {fmtDateTime(v.created_at)}
                              {v.created_by_name ? ` · ${v.created_by_name}` : ""}
                            </span>
                            <span className="ml-auto text-[12px] text-ink-muted" data-tabular>
                              {v.analysis.encoding === "UCS2" ? "UCS-2" : "GSM-7"} · {v.analysis.characters} chars · {v.analysis.segments} seg
                            </span>
                          </div>
                          <p className="whitespace-pre-wrap break-words rounded-lg bg-surface-subtle px-3 py-2 text-[13px] text-ink-muted">{v.body}</p>
                          {Object.keys(v.variables).length > 0 && (
                            <p className="mt-2 text-[12px] text-ink-faint">
                              Fallbacks: {Object.entries(v.variables).map(([k, val]) => `${k} → “${val}”`).join(" · ")}
                            </p>
                          )}
                          {!current && canEdit && (
                            <Button size="xs" variant="ghost" className="mt-2" icon={<RotateCcw />} onClick={() => restore(v)}>
                              Load into editor
                            </Button>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              )}
            </TabPanel>
          )}

          {!isNew && tab === "usage" && (
            <TabPanel idBase="tpl" tabKey="usage" className="space-y-4">
              {usage.error ? (
                <ErrorState error={usage.error} moduleName="Template usage" onRetry={usage.reload} compact />
              ) : !usage.data ? (
                <SkeletonRows rows={3} />
              ) : (
                <>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                    <StatTile label="Campaign variants" value={fmtNumber(usage.data.campaigns.length)} />
                    <StatTile label="Runs" value={fmtNumber(usage.data.runs)} />
                    <StatTile label="Customers contacted" value={fmtNumber(usage.data.contacted)} />
                  </div>
                  <div className="overflow-hidden rounded-xl border border-line">
                    <DataTable
                      id="template-usage"
                      data={usage.data.campaigns}
                      rowKey={(r) => `${r.campaign_id}-${r.variant_key ?? ""}-${r.template_version}`}
                      searchable={false}
                      pageSize={10}
                      empty={<EmptyState icon={<Info />} title="Not used by any campaign yet" compact />}
                      columns={[
                        { id: "campaign", header: "Campaign", accessor: (r) => r.campaign_name, cell: (r) => <span className="font-medium">{r.campaign_name}</span> },
                        { id: "variant", header: "Variant", accessor: (r) => r.variant_key ?? "", cell: (r) => r.variant_key ?? "—" },
                        { id: "version", header: "Bound version", accessor: (r) => r.template_version, cell: (r) => `v${r.template_version}`, align: "right" },
                      ]}
                    />
                  </div>
                </>
              )}
            </TabPanel>
          )}
        </>
      )}
    </Drawer>
  );
}

function pick(vars: Record<string, string>, names: string[]): Record<string, string> {
  return Object.fromEntries(names.filter((n) => vars[n] != null && vars[n] !== "").map((n) => [n, vars[n]]));
}
