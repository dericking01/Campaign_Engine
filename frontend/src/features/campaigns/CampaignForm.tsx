"use client";

import { useEffect, useMemo, useState } from "react";
import { Plus, Save } from "lucide-react";
import { api } from "@/services/api";
import { errorMessage, useResource } from "@/lib/hooks";
import { fmtNumber, humanize } from "@/lib/format";
import {
  CAMPAIGN_INTENTS,
  CAMPAIGN_TYPES,
  LIFECYCLE_SEGMENTS,
  SUBSCRIBER_POLICIES,
  type CampaignBaseSummary,
  type CampaignDetail,
  type CampaignIntent,
  type CampaignSummary,
  type CampaignType,
  type Channel,
  type CreateCampaignPayload,
  type LifecycleSegment,
  type SubscriberPolicy,
} from "@/types";
import { Alert, Button, Checkbox, Drawer, Input, Section, Segmented, Select, useToast } from "@/components/ui";
import { ContentEditor } from "./ContentEditor";
import { AudienceEstimatePanel } from "./AudienceEstimatePanel";
import { ProductExclusionPicker } from "./ProductExclusionPicker";
import { TemplateContentPicker } from "./TemplateContentPicker";

const CHANNELS = ["SMS", "IVR", "DOCTOR"] as const;
/** Campaign types that send one message per channel: content is either an
 * approved template (saved as the single variant) or free text. */
const SINGLE_MESSAGE_TYPES: CampaignType[] = ["GENERAL", "LIFECYCLE"];

export const TYPE_HELP: Record<CampaignType, string> = {
  GENERAL: "One message for the whole eligible audience.",
  SMART: "Rule-based variants: each customer gets the first variant whose rules match, else the fallback.",
  AB: "Randomised split across variants by weight, with an optional holdout control group.",
  LIFECYCLE: "Targets one lifecycle segment (new, active, inactive, former, recently activated).",
  SERIES: "A sequence of steps sent to the same audience with a fixed gap in days.",
};

const POLICY_LABEL: Record<SubscriberPolicy, string> = {
  EXCLUDE_SUBSCRIBED: "Exclude current subscribers",
  TARGET_ACTIVE_SUBSCRIBERS: "Target active subscribers",
};

interface FormState {
  name: string;
  description: string;
  channels: Set<string>;
  baseId: string;
  zoneQuotaMode: "PERCENT" | "ABSOLUTE";
  dailyTarget: string;
  zoneAllocations: Record<string, string>;
  productExclusionCodes: string[];
  dndListId: string;
  cooldownDays: string;
  cooldownCategory: string;
  messageTemplate: string;
  priority: string;
  senderId: string;
  includeStaffNotifications: boolean;
  channelMessages: Record<string, string>;
  campaignType: CampaignType;
  intent: CampaignIntent;
  subscriberPolicy: SubscriberPolicy;
  lifecycleSegment: LifecycleSegment | "";
  holdoutPct: string;
  stepGapDays: string;
  contentSource: "TEMPLATE" | "TEXT";
  templateByChannel: Record<string, number>;
}

function initialState(c: CampaignDetail | null): FormState {
  if (!c)
    return {
      name: "",
      description: "",
      channels: new Set(["SMS"]),
      baseId: "",
      zoneQuotaMode: "PERCENT",
      dailyTarget: "",
      zoneAllocations: {},
      productExclusionCodes: ["AFYACALL_SUBSCRIBER"],
      dndListId: "",
      cooldownDays: "7",
      cooldownCategory: "",
      messageTemplate: "",
      priority: "100",
      senderId: "",
      includeStaffNotifications: false,
      channelMessages: {},
      campaignType: "GENERAL",
      intent: "ACQUISITION",
      subscriberPolicy: "EXCLUDE_SUBSCRIBED",
      lifecycleSegment: "",
      holdoutPct: "10",
      stepGapDays: "3",
      contentSource: "TEMPLATE",
      templateByChannel: {},
    };
  return {
    name: c.name,
    description: c.description ?? "",
    channels: new Set(c.channels),
    baseId: String(c.base_id),
    zoneQuotaMode: c.zone_quota_mode,
    dailyTarget: c.daily_target ? String(c.daily_target) : "",
    zoneAllocations: Object.fromEntries(c.zone_allocations.map((a) => [a.zone_code, String(a.allocation_value)])),
    productExclusionCodes: [...c.product_exclusion_codes],
    dndListId: c.dnd_list_id ? String(c.dnd_list_id) : "",
    cooldownDays: String(c.cooldown_days),
    cooldownCategory: c.cooldown_category ?? "",
    messageTemplate: c.message_template ?? "",
    priority: String(c.priority),
    senderId: c.sender_id ?? "",
    includeStaffNotifications: c.include_staff_notifications,
    channelMessages: c.channel_messages ?? {},
    campaignType: c.campaign_type ?? "GENERAL",
    intent: c.intent ?? "ACQUISITION",
    subscriberPolicy: c.subscriber_policy ?? "EXCLUDE_SUBSCRIBED",
    lifecycleSegment: c.lifecycle_segment ?? "",
    holdoutPct: c.ab_config ? String(c.ab_config.holdout_pct) : "10",
    stepGapDays: c.series_config ? String(c.series_config.step_gap_days) : "3",
    contentSource: c.message_template || Object.keys(c.channel_messages ?? {}).length ? "TEXT" : "TEMPLATE",
    templateByChannel: {},
  };
}

/** Create / edit campaign form in a Drawer: audience, quotas, content and
 * strategy. Saving a changed configuration returns an approved campaign
 * to pending approval (server rule). */
export function CampaignForm({
  open,
  editing,
  onClose,
  onSaved,
}: {
  open: boolean;
  editing: CampaignDetail | null;
  onClose: () => void;
  onSaved: (c: CampaignSummary) => void;
}) {
  const toast = useToast();
  const [f, setF] = useState<FormState>(() => initialState(editing));
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const bases = useResource(() => api.bases() as Promise<CampaignBaseSummary[]>, []);
  const zones = useResource(() => api.zones(), []);
  const dndLists = useResource(() => api.dndLists(), []);
  const products = useResource(() => api.customerProducts(), []);
  const baseZones = useResource(f.baseId ? () => api.baseZones(Number(f.baseId)) : null, [f.baseId]);
  const channelConfigs = useResource(() => api.channels(), []);
  const templates = useResource(() => api.templates({ status: "APPROVED" }), []);
  const savedVariants = useResource(editing ? () => api.campaignVariants(editing.id) : null, [editing?.id]);

  useEffect(() => {
    if (open) {
      setF(initialState(editing));
      setError(null);
    }
  }, [open, editing]);

  // Editing: a single-message campaign whose content is a template variant.
  useEffect(() => {
    const vs = savedVariants.data;
    if (!open || !editing || !vs || vs.length === 0) return;
    setF((s) => ({
      ...s,
      contentSource: "TEMPLATE",
      templateByChannel: Object.fromEntries(vs.filter((v) => v.template_id).map((v) => [v.channel, v.template_id as number])),
    }));
  }, [open, editing, savedVariants.data]);

  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => setF((s) => ({ ...s, [k]: v }));
  const channelList = useMemo(() => Array.from(f.channels), [f.channels]);
  const totalAllocation = Object.values(f.zoneAllocations).reduce((sum, v) => sum + (parseFloat(v) || 0), 0);

  // Zone quotas follow the selected base: only the zones its current version
  // covers, plus any saved allocation for a zone the base no longer has.
  // Ignore the previous base's zones while the newly selected base loads.
  const zonesOfBase = baseZones.data?.base_id === Number(f.baseId) ? baseZones.data : undefined;
  const baseZoneCodes = useMemo(() => (zonesOfBase?.zones ?? []).map((z) => z.zone), [zonesOfBase]);
  const zoneLabel = (code: string) => (zones.data ?? []).find((z) => z.code === code)?.label ?? code;
  const strayZones = zonesOfBase
    ? Object.entries(f.zoneAllocations)
        .filter(([code, v]) => v.trim() !== "" && parseFloat(v) > 0 && !baseZoneCodes.includes(code))
        .map(([code]) => code)
    : [];
  useEffect(() => {
    // A base with a single zone: give it the whole daily target.
    if (baseZoneCodes.length === 1 && Object.keys(f.zoneAllocations).length === 0 && f.zoneQuotaMode === "PERCENT")
      setF((s) => ({ ...s, zoneAllocations: { [baseZoneCodes[0]]: "100" } }));
  }, [baseZoneCodes, f.zoneAllocations, f.zoneQuotaMode]);
  const requestedByZone = useMemo(() => {
    const out: Record<string, number> = {};
    const target = Number(f.dailyTarget) || 0;
    for (const [code, v] of Object.entries(f.zoneAllocations)) {
      const n = parseFloat(v) || 0;
      if (n > 0) out[code] = f.zoneQuotaMode === "PERCENT" ? Math.floor((target * n) / 100) : Math.floor(n);
    }
    return out;
  }, [f.zoneAllocations, f.zoneQuotaMode, f.dailyTarget]);
  const estimateRequest = useMemo(
    () =>
      f.baseId
        ? {
            base_id: Number(f.baseId),
            excluded_product_codes: [...f.productExclusionCodes].sort(),
            cooldown_category: f.cooldownCategory.trim() || undefined,
            subscriber_policy: f.subscriberPolicy,
            lifecycle_segment: f.lifecycleSegment || null,
          }
        : null,
    [f.baseId, f.productExclusionCodes, f.cooldownCategory, f.subscriberPolicy, f.lifecycleSegment]
  );

  // Sender ID choices: each channel's own default (SMS/IVR 15723, DOCTOR
  // AFYACALL out of the box), or one configured sender for every channel.
  const senderDefaultLabel = useMemo(() => {
    const cfg = channelConfigs.data ?? [];
    const parts = channelList.flatMap((ch) => {
      const id = cfg.find((c) => c.channel === ch)?.sender_id;
      return id ? [`${ch} ${id}`] : [];
    });
    return parts.length ? `Channel default (${parts.join(", ")})` : "Channel default";
  }, [channelList, channelConfigs.data]);
  const senderOptions = useMemo(() => {
    const ids = new Set((channelConfigs.data ?? []).map((c) => c.sender_id).filter(Boolean));
    if (f.senderId) ids.add(f.senderId);
    return Array.from(ids).sort();
  }, [channelConfigs.data, f.senderId]);

  function toggleChannel(ch: string) {
    const next = new Set(f.channels);
    if (next.has(ch)) next.delete(ch);
    else next.add(ch);
    set("channels", next);
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const allocations = Object.entries(f.zoneAllocations)
      .filter(([, v]) => v.trim() !== "" && parseFloat(v) > 0)
      .map(([zone_code, v]) => ({ zone_code, allocation_value: parseFloat(v) }));
    if (!f.name.trim()) return setError("Name is required.");
    if (f.channels.size === 0) return setError("Select at least one channel.");
    if (!f.baseId) return setError("Select a base.");
    if (allocations.length === 0) return setError("Set at least one zone allocation.");
    if (strayZones.length) return setError(`Remove the quota for ${strayZones.map(zoneLabel).join(", ")}: the selected base has no customers there.`);
    if (f.zoneQuotaMode === "PERCENT" && (!f.dailyTarget || Number(f.dailyTarget) <= 0))
      return setError("Daily target is required for percentage-mode allocation.");
    const holdout = Number(f.holdoutPct);
    if (f.campaignType === "AB" && (!Number.isFinite(holdout) || holdout < 0 || holdout > 50))
      return setError("A/B holdout must be between 0 and 50 percent.");
    const gap = Number(f.stepGapDays);
    if (f.campaignType === "SERIES" && (!Number.isInteger(gap) || gap < 1)) return setError("Series step gap must be a whole number of days, at least 1.");
    if (f.campaignType === "LIFECYCLE" && !f.lifecycleSegment) return setError("Choose the lifecycle segment this campaign targets.");
    const singleMessage = SINGLE_MESSAGE_TYPES.includes(f.campaignType);
    const useTemplates = singleMessage && f.contentSource === "TEMPLATE";
    const approved = templates.data ?? [];
    if (useTemplates) {
      const missing = channelList.filter((ch) => !approved.some((t) => t.id === f.templateByChannel[ch] && t.channel === ch));
      if (missing.length) return setError(`Choose an approved template for ${missing.join(", ")}.`);
    }

    const payload: CreateCampaignPayload = {
      name: f.name.trim(),
      description: f.description.trim() || undefined,
      channels: channelList,
      base_id: Number(f.baseId),
      zone_allocations: allocations,
      zone_quota_mode: f.zoneQuotaMode,
      daily_target: f.dailyTarget ? Number(f.dailyTarget) : undefined,
      product_exclusion_codes: f.productExclusionCodes,
      dnd_list_id: f.dndListId ? Number(f.dndListId) : undefined,
      // Blank means the default of 7; 0 is a valid value and means no cooldown.
      cooldown_days: f.cooldownDays.trim() === "" || !Number.isFinite(Number(f.cooldownDays)) ? 7 : Math.trunc(Number(f.cooldownDays)),
      cooldown_category: f.cooldownCategory.trim() || undefined,
      message_template: useTemplates ? undefined : f.messageTemplate.trim() || undefined,
      // Not used for sending; kept unchanged so an edit does not alter the approved configuration.
      priority: Number(f.priority) || 100,
      sender_id: f.senderId.trim() || undefined,
      include_staff_notifications: f.includeStaffNotifications,
      channel_messages: useTemplates ? {} : Object.fromEntries(Object.entries(f.channelMessages).filter(([ch, v]) => f.channels.has(ch) && v.trim())),
      campaign_type: f.campaignType,
      intent: f.intent,
      subscriber_policy: f.subscriberPolicy,
      lifecycle_segment: f.lifecycleSegment || null,
      ab_config: f.campaignType === "AB" ? { holdout_pct: holdout } : null,
      series_config: f.campaignType === "SERIES" ? { step_gap_days: gap } : null,
    };
    setSubmitting(true);
    try {
      const saved = editing ? await api.updateCampaign(editing.id, payload) : await api.createCampaign(payload);
      try {
        if (useTemplates) {
          // The chosen templates become the campaign's single variant "A" (one row per channel).
          await api.saveCampaignVariants(
            saved.id,
            channelList.map((ch) => {
              const t = approved.find((x) => x.id === f.templateByChannel[ch]) as (typeof approved)[number];
              return { key: "A", channel: ch as Channel, template_id: t.id, template_version_id: t.current_version.id, priority: 100,
                       weight: 100, is_fallback: false, is_control: false, series_step: null, rule: null };
            }),
          );
        } else if (singleMessage && editing && (savedVariants.data ?? []).length > 0) {
          // Switched to free text: drop the template variant so the text is what is sent.
          await api.saveCampaignVariants(saved.id, []);
        }
      } catch (err) {
        // The campaign itself is saved; report the content step instead of re-creating it.
        toast.error("Campaign saved, but its template was not attached", errorMessage(err, "Open it and choose the template again."));
        onSaved(saved);
        return;
      }
      toast.success(editing ? "Campaign saved" : "Campaign created", editing ? "A changed configuration needs re-approval before it can run." : "It needs approval before any run starts.");
      onSaved(saved);
    } catch (err) {
      setError(errorMessage(err, "Could not save campaign"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width="lg"
      title={editing ? `Edit ${editing.name}` : "New campaign"}
      description={
        editing
          ? "Saving a changed configuration returns an approved campaign to pending approval."
          : "Configure the base, exclusions, quotas, content and strategy. The campaign needs approval before any run starts."
      }
      data-testid="campaign-form"
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="campaign-form-el" loading={submitting} icon={editing ? <Save /> : <Plus />} data-testid="save-campaign">
            {editing ? "Save changes" : "Create Campaign"}
          </Button>
        </>
      }
    >
      <form id="campaign-form-el" onSubmit={onSubmit} className="space-y-5" noValidate>
        {error && <Alert tone="error">{error}</Alert>}

        <Section title="Basics">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Input label="Name" required value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="e.g. August ARPU Re-engagement" />
            <Input label="Description (optional)" value={f.description} onChange={(e) => set("description", e.target.value)} />
          </div>
          <fieldset className="mt-4">
            <legend className="mb-2 text-[13px] font-medium text-ink-muted">Channels</legend>
            <div className="flex flex-wrap gap-5">
              {CHANNELS.map((c) => (
                <Checkbox key={c} label={c} checked={f.channels.has(c)} onChange={() => toggleChannel(c)} />
              ))}
            </div>
          </fieldset>
        </Section>

        <Section title="Strategy" description={TYPE_HELP[f.campaignType]}>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Select label="Campaign type" value={f.campaignType} onChange={(e) => set("campaignType", e.target.value as CampaignType)}>
              {CAMPAIGN_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t === "AB" ? "A/B test" : humanize(t)}
                </option>
              ))}
            </Select>
            <Select label="Intent" value={f.intent} onChange={(e) => set("intent", e.target.value as CampaignIntent)}>
              {CAMPAIGN_INTENTS.map((t) => (
                <option key={t} value={t}>
                  {humanize(t)}
                </option>
              ))}
            </Select>
            <Select
              label="Subscriber policy"
              value={f.subscriberPolicy}
              onChange={(e) => set("subscriberPolicy", e.target.value as SubscriberPolicy)}
              hint={
                f.subscriberPolicy === "EXCLUDE_SUBSCRIBED"
                  ? "Customers already subscribed to the excluded products are left out."
                  : "Only customers with an active subscription are targeted (retention, engagement)."
              }
            >
              {SUBSCRIBER_POLICIES.map((p) => (
                <option key={p} value={p}>
                  {POLICY_LABEL[p]}
                </option>
              ))}
            </Select>
            <Select
              label={f.campaignType === "LIFECYCLE" ? "Lifecycle segment" : "Lifecycle segment (optional)"}
              required={f.campaignType === "LIFECYCLE"}
              value={f.lifecycleSegment}
              onChange={(e) => set("lifecycleSegment", e.target.value as LifecycleSegment | "")}
            >
              <option value="">Any segment</option>
              {LIFECYCLE_SEGMENTS.map((s) => (
                <option key={s} value={s}>
                  {humanize(s)}
                </option>
              ))}
            </Select>
            {f.campaignType === "AB" && (
              <Input
                label="Holdout (control) %"
                type="number"
                min={0}
                max={50}
                value={f.holdoutPct}
                onChange={(e) => set("holdoutPct", e.target.value)}
                hint="Share of the audience that receives nothing, to measure lift. 0–50%."
              />
            )}
            {f.campaignType === "SERIES" && (
              <Input
                label="Days between steps"
                type="number"
                min={1}
                value={f.stepGapDays}
                onChange={(e) => set("stepGapDays", e.target.value)}
                hint="Each series step is sent this many days after the previous one."
              />
            )}
          </div>
          {["SMART", "AB", "SERIES"].includes(f.campaignType) && (
            <p className="mt-3 text-[12.5px] text-ink-muted">
              {editing ? "Configure variants" : "After creating the campaign, configure its variants"} under <b>Strategy &amp; variants</b> in the campaign
              detail.
            </p>
          )}
        </Section>

        <Section title="Audience">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Select
              label="Base"
              required
              value={f.baseId}
              onChange={(e) => setF((s) => ({ ...s, baseId: e.target.value, zoneAllocations: {} }))}
              hint={
                zonesOfBase
                  ? `${fmtNumber(zonesOfBase.member_count ?? 0)} members in ${zonesOfBase.zones.map((z) => zoneLabel(z.zone)).join(", ") || "no zone"}`
                  : undefined
              }
              data-testid="base-select"
            >
              <option value="">Select a base...</option>
              {(bases.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
            <Select label="DND list (optional)" value={f.dndListId} onChange={(e) => set("dndListId", e.target.value)}>
              <option value="">None</option>
              {(dndLists.data ?? []).map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
            <ProductExclusionPicker
              products={products.data ?? []}
              value={f.productExclusionCodes}
              onChange={(codes) => set("productExclusionCodes", codes)}
              targeting={f.subscriberPolicy === "TARGET_ACTIVE_SUBSCRIBERS"}
            />
            <div className="grid grid-cols-2 gap-4">
              <Input label="Cooldown days" type="number" min={0} max={365} hint="0 = no cooldown" value={f.cooldownDays} onChange={(e) => set("cooldownDays", e.target.value)} />
              <Input label="Cooldown category" value={f.cooldownCategory} onChange={(e) => set("cooldownCategory", e.target.value)} placeholder="optional" />
            </div>
          </div>
          <p className="mt-3 text-[12.5px] text-ink-faint">
            Every customer is also protected by the fixed frequency cap (2 campaign contacts per rolling 168 hours), applied at generation time.
          </p>
        </Section>

        <Section title="Zone quotas">
          <Segmented
            aria-label="Zone quota mode"
            value={f.zoneQuotaMode}
            onChange={(m) => set("zoneQuotaMode", m)}
            options={[
              { value: "PERCENT", label: "Percent of daily target" },
              { value: "ABSOLUTE", label: "Absolute per-zone count" },
            ]}
          />
          {f.zoneQuotaMode === "PERCENT" && (
            <Input
              wrapperClassName="mt-4"
              label="Daily target (total customers per run, across all zones)"
              type="number"
              min={1}
              value={f.dailyTarget}
              onChange={(e) => set("dailyTarget", e.target.value)}
              placeholder="e.g. 2000000"
            />
          )}
          <div className="mb-2 mt-4 flex items-baseline justify-between">
            <p className="text-[13px] font-medium text-ink-muted">Zone allocations {f.zoneQuotaMode === "PERCENT" ? "(%)" : "(row count)"}</p>
            {f.zoneQuotaMode === "PERCENT" && (
              <span className={totalAllocation > 100 ? "text-[12px] font-medium text-danger-ink" : "text-[12px] text-ink-faint"} data-tabular>
                {totalAllocation}% allocated
              </span>
            )}
          </div>
          {!f.baseId ? (
            <p className="text-[12.5px] text-ink-faint">Select a base first: quotas are set per zone the base covers.</p>
          ) : !zonesOfBase && !baseZones.error ? (
            <p className="text-[12.5px] text-ink-faint">Loading the base&apos;s zones...</p>
          ) : baseZones.error ? (
            <p className="text-[12.5px] text-danger-ink">Could not load the base&apos;s zones.</p>
          ) : baseZoneCodes.length === 0 ? (
            <p className="text-[12.5px] text-danger-ink">This base has no members with a zone, so no quota can reach anyone.</p>
          ) : (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3" data-testid="zone-allocations">
              {(zonesOfBase?.zones ?? []).map((z) => (
                <Input
                  key={z.zone}
                  size="sm"
                  label={zoneLabel(z.zone)}
                  hint={`${fmtNumber(z.members)} members`}
                  type="number"
                  min={0}
                  value={f.zoneAllocations[z.zone] ?? ""}
                  onChange={(e) => set("zoneAllocations", { ...f.zoneAllocations, [z.zone]: e.target.value })}
                  placeholder="0"
                  data-testid={`zone-allocation-${z.zone}`}
                />
              ))}
              {strayZones.map((code) => (
                <Input
                  key={code}
                  size="sm"
                  label={zoneLabel(code)}
                  error="Not in this base"
                  type="number"
                  min={0}
                  value={f.zoneAllocations[code] ?? ""}
                  onChange={(e) => set("zoneAllocations", { ...f.zoneAllocations, [code]: e.target.value })}
                />
              ))}
            </div>
          )}
          <div className="mt-5 border-t border-line pt-4">
            <p className="mb-2 text-[13px] font-medium text-ink-muted">Eligible audience</p>
            <AudienceEstimatePanel request={estimateRequest} requested={requestedByZone} zoneLabel={zoneLabel} />
          </div>
        </Section>

        <Section title="Content">
          {SINGLE_MESSAGE_TYPES.includes(f.campaignType) ? (
            <div className="space-y-4">
              <Segmented
                aria-label="Message source"
                value={f.contentSource}
                onChange={(v) => set("contentSource", v)}
                options={[
                  { value: "TEMPLATE", label: "Use an approved template" },
                  { value: "TEXT", label: "Write the message" },
                ]}
              />
              {f.contentSource === "TEMPLATE" ? (
                <TemplateContentPicker
                  channels={channelList}
                  templates={templates.data ?? []}
                  loading={templates.loading}
                  onReload={templates.reload}
                  value={f.templateByChannel}
                  onChange={(v) => set("templateByChannel", v)}
                />
              ) : (
                <ContentEditor
                  channels={channelList}
                  template={f.messageTemplate}
                  setTemplate={(v) => set("messageTemplate", v)}
                  channelMessages={f.channelMessages}
                  setChannelMessages={(v) => set("channelMessages", v)}
                  senderId={f.senderId}
                />
              )}
            </div>
          ) : (
            <p className="text-[12.5px] text-ink-muted">
              {humanize(f.campaignType)} campaigns send approved templates as variants: {editing ? "set them" : "after creating the campaign, set them"} under{" "}
              <b>Strategy &amp; variants</b> in the campaign detail.
            </p>
          )}
        </Section>

        <Section title="Delivery">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Select
              label="Sender ID"
              value={f.senderId}
              onChange={(e) => set("senderId", e.target.value)}
              hint="The channel default sends each channel with its own sender ID; choosing one sender ID uses it on every selected channel."
              data-testid="sender-id"
            >
              <option value="">{senderDefaultLabel}</option>
              {senderOptions.map((id) => (
                <option key={id} value={id}>
                  {id} (all selected channels)
                </option>
              ))}
            </Select>
          </div>
          <div className="mt-4">
            <Checkbox
              label="Include staff notifications"
              description="Send every message to the Staff Directory too, for compliance."
              checked={f.includeStaffNotifications}
              onChange={(e) => set("includeStaffNotifications", e.target.checked)}
            />
          </div>
        </Section>
      </form>
    </Drawer>
  );
}
