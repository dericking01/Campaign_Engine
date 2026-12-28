"use client";

import { useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, Eye, FlaskConical, GitBranch, Layers, Plus, Save, Trash2, Undo2 } from "lucide-react";
import { ApiError, api } from "@/services/api";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtNumber, humanize } from "@/lib/format";
import type { CampaignDetail, CampaignVariant, CampaignVariantInput, Channel, MessageTemplate, VariantPreview } from "@/types";
import {
  Alert,
  Badge,
  Button,
  Checkbox,
  EmptyState,
  ErrorState,
  Input,
  Section,
  Select,
  SkeletonRows,
  useConfirm,
  useToast,
} from "@/components/ui";
import { BarList } from "@/components/charts/BarList";
import { RuleBuilder, conditionComplete } from "./RuleBuilder";

const VARIANT_TYPES = ["SMART", "AB", "SERIES"];

function toInput(v: CampaignVariant): CampaignVariantInput {
  return {
    key: v.key,
    channel: v.channel,
    template_id: v.template_id,
    template_version_id: v.template_version_id,
    priority: v.priority,
    weight: v.weight,
    is_fallback: v.is_fallback,
    is_control: v.is_control,
    series_step: v.series_step,
    rule: v.rule,
  };
}

function nextKey(existing: string[]): string {
  for (let i = 0; i < 26; i++) {
    const k = String.fromCharCode(65 + i);
    if (!existing.includes(k)) return k;
  }
  return `V${existing.length + 1}`;
}

/** Client-side checks mirroring the strategy rules; the server re-validates. */
export function validateVariants(type: string, variants: CampaignVariantInput[], channels: string[]): string[] {
  const errs: string[] = [];
  if (variants.length === 0) return ["Add at least one variant."];
  variants.forEach((v) => {
    if (!v.template_id) errs.push(`Variant ${v.key}: choose an approved template.`);
    if (!channels.includes(v.channel)) errs.push(`Variant ${v.key}: channel ${v.channel} is not one of the campaign's channels.`);
  });
  if (type === "SMART") {
    const fallbacks = variants.filter((v) => v.is_fallback);
    if (fallbacks.length !== 1) errs.push("SMART campaigns need exactly one fallback variant.");
    variants
      .filter((v) => !v.is_fallback)
      .forEach((v) => {
        const conds = v.rule?.all ?? [];
        if (conds.length === 0) errs.push(`Variant ${v.key}: add at least one condition (or make it the fallback).`);
        else if (!conds.every(conditionComplete)) errs.push(`Variant ${v.key}: complete every condition.`);
      });
    const prios = variants.map((v) => v.priority);
    if (new Set(prios).size !== prios.length) errs.push("Each variant needs a distinct priority (lower is evaluated first).");
  }
  if (type === "AB") {
    if (variants.length < 2) errs.push("A/B tests need at least two variants.");
    const total = variants.reduce((s, v) => s + (Number(v.weight) || 0), 0);
    if (total !== 100) errs.push(`Variant weights must total 100% (currently ${total}%).`);
    if (variants.some((v) => v.weight < 0 || !Number.isInteger(v.weight))) errs.push("Weights must be whole, non-negative percentages.");
    if (variants.filter((v) => v.is_control).length > 1) errs.push("Mark at most one variant as the control.");
  }
  if (type === "SERIES") {
    const steps = variants.map((v) => v.series_step ?? 0).sort((a, b) => a - b);
    if (steps.some((s, i) => s !== i + 1)) errs.push("Series steps must be numbered 1, 2, 3… without gaps.");
  }
  return errs;
}

export function VariantsEditor({ campaign, canEdit, onSaved }: { campaign: CampaignDetail; canEdit: boolean; onSaved: () => void }) {
  const confirm = useConfirm();
  const toast = useToast();
  const type = campaign.campaign_type ?? "GENERAL";
  const needsVariants = VARIANT_TYPES.includes(type);
  const variants = useResource(() => api.campaignVariants(campaign.id), [campaign.id]);
  const attributes = useResource(type === "SMART" ? () => api.audienceAttributes() : null, [type]);
  const templates = useResource(() => api.templates({ status: "APPROVED" }), []);
  const [draft, setDraft] = useState<CampaignVariantInput[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState<VariantPreview | null>(null);
  const [previewError, setPreviewError] = useState<unknown>(null);
  const [previewing, setPreviewing] = useState(false);

  useEffect(() => {
    if (variants.data) setDraft(variants.data.map(toInput));
  }, [variants.data]);

  const saved = useMemo(() => JSON.stringify((variants.data ?? []).map(toInput)), [variants.data]);
  const dirty = draft != null && JSON.stringify(draft) !== saved;
  const errors = draft ? validateVariants(type, draft, campaign.channels) : [];
  const editable = canEdit && !campaign.archived_at;

  const update = (i: number, patch: Partial<CampaignVariantInput>) => setDraft((d) => (d ? d.map((v, j) => (j === i ? { ...v, ...patch } : v)) : d));

  function addVariant() {
    setDraft((d) => {
      const list = d ?? [];
      const key = nextKey(list.map((v) => v.key));
      const maxPrio = list.reduce((m, v) => Math.max(m, v.priority), 0);
      const v: CampaignVariantInput = {
        key,
        channel: (campaign.channels[0] ?? "SMS") as Channel,
        template_id: null,
        template_version_id: null,
        priority: type === "SMART" ? maxPrio + 10 : list.length + 1,
        weight: 0,
        is_fallback: false,
        is_control: false,
        series_step: type === "SERIES" ? list.length + 1 : null,
        rule: type === "SMART" ? { all: [] } : null,
      };
      return [...list, v];
    });
  }

  function removeVariant(i: number) {
    setDraft((d) => {
      if (!d) return d;
      const next = d.filter((_, j) => j !== i);
      return type === "SERIES" ? next.map((v, j) => ({ ...v, series_step: j + 1 })) : next;
    });
  }

  function moveStep(i: number, dir: -1 | 1) {
    setDraft((d) => {
      if (!d) return d;
      const sorted = [...d].sort((a, b) => (a.series_step ?? 0) - (b.series_step ?? 0));
      const j = i + dir;
      if (j < 0 || j >= sorted.length) return d;
      [sorted[i], sorted[j]] = [sorted[j], sorted[i]];
      return sorted.map((v, k) => ({ ...v, series_step: k + 1 }));
    });
  }

  function splitEvenly() {
    setDraft((d) => {
      if (!d || d.length === 0) return d;
      const base = Math.floor(100 / d.length);
      return d.map((v, i) => ({ ...v, weight: base + (i < 100 - base * d.length ? 1 : 0) }));
    });
  }

  async function save() {
    if (!draft || errors.length) return;
    const ok = await confirm({
      title: "Save variants?",
      description: "Changing variants is a material edit of the campaign.",
      body: (
        <p>
          {campaign.approval.approved
            ? "The current approval will be invalidated and automation authorisation removed. The campaign must be re-approved before it can run."
            : "The campaign still needs approval before any run starts."}
        </p>
      ),
      confirmLabel: "Save variants",
    });
    if (ok === null) return;
    setSaving(true);
    try {
      const payload = draft.map((v) => ({
        ...v,
        weight: type === "AB" ? Number(v.weight) : 0,
        rule: type === "SMART" && !v.is_fallback ? v.rule : null,
        is_fallback: type === "SMART" ? v.is_fallback : false,
        is_control: type === "AB" ? v.is_control : false,
        series_step: type === "SERIES" ? v.series_step : null,
      }));
      const res = await api.saveCampaignVariants(campaign.id, payload);
      variants.setData(res);
      setPreview(null);
      toast.success("Variants saved", campaign.approval.approved ? "Approval was invalidated - re-approve to run." : undefined);
      onSaved();
    } catch (err) {
      toast.error("Could not save variants", errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function runPreview() {
    setPreviewing(true);
    setPreviewError(null);
    try {
      setPreview(await api.previewCampaignVariants(campaign.id));
    } catch (err) {
      setPreviewError(err);
    } finally {
      setPreviewing(false);
    }
  }

  if (!needsVariants) {
    return (
      <EmptyState
        compact
        icon={<Layers />}
        title={`${humanize(type)} campaigns use a single message`}
        description="Content comes from the campaign's default and per-channel messages. Switch the campaign type to SMART, A/B or SERIES in Edit to configure variants."
      />
    );
  }
  if (variants.error) return <ErrorState compact error={variants.error} moduleName="Campaign strategy" onRetry={variants.reload} />;
  if (!draft) return <SkeletonRows rows={3} />;

  const templateList: MessageTemplate[] = templates.data ?? [];
  const templatesMissing = templates.error instanceof ApiError && templates.error.status === 404;
  const ordered = type === "SERIES" ? [...draft].map((v, i) => ({ v, i })).sort((a, b) => (a.v.series_step ?? 0) - (b.v.series_step ?? 0)) : draft.map((v, i) => ({ v, i }));
  const totalWeight = draft.reduce((s, v) => s + (Number(v.weight) || 0), 0);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-2xl text-[13px] leading-relaxed text-ink-muted">
          {type === "SMART" && "Each customer receives the first variant (lowest priority number) whose conditions all match; customers matching none get the fallback."}
          {type === "AB" && (
            <>
              Traffic is split randomly by weight across variants. Holdout:{" "}
              <b className="text-ink">{campaign.ab_config ? `${campaign.ab_config.holdout_pct}%` : "not set"}</b> of the audience receives nothing (set in Edit). Mark the
              baseline variant as control.
            </>
          )}
          {type === "SERIES" && (
            <>
              Steps are sent in order to the same audience,{" "}
              <b className="text-ink">{campaign.series_config ? `${campaign.series_config.step_gap_days} day(s)` : "gap not set"}</b> apart (set in Edit).
            </>
          )}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" icon={<Eye />} loading={previewing} onClick={runPreview} disabled={(variants.data ?? []).length === 0}>
            Audience by variant
          </Button>
          {editable && dirty && (
            <Button size="sm" variant="ghost" icon={<Undo2 />} onClick={() => setDraft((variants.data ?? []).map(toInput))}>
              Discard changes
            </Button>
          )}
          {editable && (
            <Button size="sm" icon={<Save />} loading={saving} disabled={!dirty || errors.length > 0} onClick={save}>
              Save variants
            </Button>
          )}
        </div>
      </div>

      {templatesMissing && <Alert tone="warning">The template library is not available on the server yet, so templates cannot be picked.</Alert>}
      {type === "SMART" && attributes.error && <ErrorState compact error={attributes.error} moduleName="Audience attributes" onRetry={attributes.reload} />}

      {draft.length === 0 && (
        <EmptyState compact icon={<GitBranch />} title="No variants yet" description={editable ? "Add the first variant to define who receives which message." : undefined} />
      )}

      <ul className="space-y-3">
        {ordered.map(({ v, i }, pos) => {
          const tpl = templateList.find((t) => t.id === v.template_id);
          const options = templateList.filter((t) => t.channel === v.channel);
          const server = variants.data?.find((s) => s.key === v.key);
          return (
            <li key={v.key}>
              <Section
                title={
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="flex h-6 w-6 items-center justify-center rounded-md bg-accent-soft text-[12px] font-bold text-accent-ink">{v.key}</span>
                    {type === "SERIES" && <span>Step {v.series_step}</span>}
                    {type === "SMART" && v.is_fallback && <Badge tone="info">Fallback</Badge>}
                    {type === "AB" && v.is_control && <Badge tone="info">Control</Badge>}
                    {tpl && <span className="text-[12.5px] font-normal text-ink-muted">{tpl.name}</span>}
                  </span>
                }
                action={
                  editable ? (
                    <div className="flex gap-1">
                      {type === "SERIES" && (
                        <>
                          <Button size="icon-sm" variant="ghost" aria-label={`Move step ${v.series_step} earlier`} disabled={pos === 0} onClick={() => moveStep(pos, -1)}>
                            <ArrowUp className="h-4 w-4" />
                          </Button>
                          <Button
                            size="icon-sm"
                            variant="ghost"
                            aria-label={`Move step ${v.series_step} later`}
                            disabled={pos === ordered.length - 1}
                            onClick={() => moveStep(pos, 1)}
                          >
                            <ArrowDown className="h-4 w-4" />
                          </Button>
                        </>
                      )}
                      <Button size="icon-sm" variant="ghost" aria-label={`Remove variant ${v.key}`} onClick={() => removeVariant(i)}>
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  ) : undefined
                }
              >
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-[140px_minmax(0,1fr)_120px]">
                  <Select
                    size="sm"
                    label="Channel"
                    disabled={!editable}
                    value={v.channel}
                    onChange={(e) => update(i, { channel: e.target.value as Channel, template_id: null, template_version_id: null })}
                  >
                    {campaign.channels.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </Select>
                  <Select
                    size="sm"
                    label="Approved template"
                    disabled={!editable || templatesMissing}
                    value={v.template_id ?? ""}
                    hint={options.length === 0 && templates.data ? `No approved ${v.channel} templates yet.` : undefined}
                    onChange={(e) => {
                      const t = templateList.find((x) => x.id === Number(e.target.value));
                      update(i, { template_id: t?.id ?? null, template_version_id: t?.current_version.id ?? null });
                    }}
                  >
                    <option value="">Choose a template…</option>
                    {options.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} · v{t.current_version.version} · {t.language.toUpperCase()}
                      </option>
                    ))}
                    {v.template_id && !tpl && <option value={v.template_id}>{server?.template_name ?? `Template #${v.template_id}`}</option>}
                  </Select>
                  {type === "SMART" && (
                    <Input
                      size="sm"
                      label="Priority"
                      type="number"
                      disabled={!editable}
                      value={v.priority}
                      onChange={(e) => update(i, { priority: Number(e.target.value) })}
                      hint="Lower first"
                    />
                  )}
                  {type === "AB" && (
                    <Input
                      size="sm"
                      label="Weight %"
                      type="number"
                      min={0}
                      max={100}
                      disabled={!editable}
                      value={v.weight}
                      onChange={(e) => update(i, { weight: Number(e.target.value) })}
                    />
                  )}
                </div>
                {(tpl?.current_version.body || server?.body_preview) && (
                  <p className="mt-3 whitespace-pre-wrap rounded-lg border border-line bg-surface px-3 py-2 text-[12.5px] text-ink-muted">
                    {tpl?.current_version.body ?? server?.body_preview}
                  </p>
                )}
                {type === "SMART" && (
                  <div className="mt-3 space-y-3">
                    <Checkbox
                      label="Fallback variant"
                      description="Sent to customers no other variant matches. Exactly one is required; it has no conditions."
                      disabled={!editable}
                      checked={v.is_fallback}
                      onChange={(e) =>
                        setDraft((d) =>
                          d
                            ? d.map((x, j) =>
                                j === i
                                  ? { ...x, is_fallback: e.target.checked, rule: e.target.checked ? null : { all: [] } }
                                  : e.target.checked
                                    ? { ...x, is_fallback: false, rule: x.rule ?? { all: [] } }
                                    : x
                              )
                            : d
                        )
                      }
                    />
                    {!v.is_fallback && (
                      <RuleBuilder
                        conditions={v.rule?.all ?? []}
                        attributes={attributes.data ?? []}
                        disabled={!editable}
                        onChange={(all) => update(i, { rule: { all } })}
                      />
                    )}
                  </div>
                )}
                {type === "AB" && (
                  <div className="mt-3">
                    <Checkbox
                      label="Control (baseline) variant"
                      disabled={!editable}
                      checked={v.is_control}
                      onChange={(e) => setDraft((d) => (d ? d.map((x, j) => ({ ...x, is_control: j === i ? e.target.checked : e.target.checked ? false : x.is_control })) : d))}
                    />
                  </div>
                )}
              </Section>
            </li>
          );
        })}
      </ul>

      {editable && (
        <div className="flex flex-wrap items-center gap-3">
          <Button size="sm" variant="outline" icon={<Plus />} onClick={addVariant}>
            Add {type === "SERIES" ? "step" : "variant"}
          </Button>
          {type === "AB" && draft.length > 1 && (
            <>
              <Button size="sm" variant="ghost" icon={<FlaskConical />} onClick={splitEvenly}>
                Split evenly
              </Button>
              <span className={totalWeight === 100 ? "text-[12.5px] text-ink-faint" : "text-[12.5px] font-medium text-danger-ink"} data-tabular>
                Weights total {totalWeight}%
              </span>
            </>
          )}
        </div>
      )}

      {dirty && errors.length > 0 && (
        <Alert tone="warning" title="Fix before saving">
          <ul className="list-disc pl-4">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </Alert>
      )}
      {dirty && errors.length === 0 && <p className="text-[12.5px] text-warning-ink">Unsaved changes. Saving invalidates the campaign&apos;s approval.</p>}

      {previewError != null && <ErrorState compact error={previewError} moduleName="Variant preview" onRetry={runPreview} />}
      {preview && (
        <Section
          title="Audience by variant"
          description={`Based on the saved variants and the current base version · ${fmtNumber(preview.total)} eligible customers.`}
        >
          <BarList
            ariaLabel="Customers per variant"
            items={[
              ...preview.by_variant.map((b) => ({
                key: b.key,
                label: `Variant ${b.key}`,
                value: b.count,
                hint: preview.total ? `${((b.count / preview.total) * 100).toFixed(1)}%` : undefined,
              })),
              ...(preview.unmatched ? [{ key: "_unmatched", label: "Unmatched (not contacted)", value: preview.unmatched }] : []),
            ]}
          />
          {preview.conflicts.length > 0 && (
            <Alert tone="warning" title="Conflicts" className="mt-4">
              <ul className="list-disc pl-4">
                {preview.conflicts.map((c, k) => (
                  <li key={k}>
                    <b>{c.keys.join(" / ")}</b>: {c.description}
                  </li>
                ))}
              </ul>
            </Alert>
          )}
          {preview.warnings.length > 0 && (
            <Alert tone="info" className="mt-3">
              <ul className="list-disc pl-4">
                {preview.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </Alert>
          )}
        </Section>
      )}
    </div>
  );
}
