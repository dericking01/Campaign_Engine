"use client";

import { useEffect, useMemo, useState } from "react";
import { Plus, Save } from "lucide-react";
import { api } from "@/services/api";
import { errorMessage, useResource } from "@/lib/hooks";
import { humanize } from "@/lib/format";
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
  type CreateCampaignPayload,
  type LifecycleSegment,
  type SubscriberPolicy,
} from "@/types";
import { Alert, Button, Checkbox, Drawer, Input, Section, Segmented, Select, useToast } from "@/components/ui";
import { ContentEditor } from "./ContentEditor";

const CHANNELS = ["SMS", "IVR", "DOCTOR"] as const;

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
  productExclusionCodes: string;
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
      productExclusionCodes: "",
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
    };
  return {
    name: c.name,
    description: c.description ?? "",
    channels: new Set(c.channels),
    baseId: String(c.base_id),
    zoneQuotaMode: c.zone_quota_mode,
    dailyTarget: c.daily_target ? String(c.daily_target) : "",
    zoneAllocations: Object.fromEntries(c.zone_allocations.map((a) => [a.zone_code, String(a.allocation_value)])),
    productExclusionCodes: c.product_exclusion_codes.join(", "),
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
  const channelConfigs = useResource(() => api.channels(), []);

  useEffect(() => {
    if (open) {
      setF(initialState(editing));
      setError(null);
    }
  }, [open, editing]);

  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => setF((s) => ({ ...s, [k]: v }));
  const channelList = useMemo(() => Array.from(f.channels), [f.channels]);
  const totalAllocation = Object.values(f.zoneAllocations).reduce((sum, v) => sum + (parseFloat(v) || 0), 0);

  const senderIdHint = useMemo(() => {
    const cfg = channelConfigs.data ?? [];
    const defaults = Array.from(new Set(channelList.map((ch) => cfg.find((c) => c.channel === ch)?.sender_id).filter((v): v is string => !!v)));
    if (defaults.length === 0) return "Leave blank to use each channel's default sender ID.";
    if (defaults.length === 1) return `Leave blank to use the default for ${channelList.join("/")}: "${defaults[0]}".`;
    return `Selected channels have different defaults (${cfg
      .filter((c) => f.channels.has(c.channel))
      .map((c) => `${c.channel}="${c.sender_id}"`)
      .join(", ")}) - leave blank to use each channel's own, or set one value to override all of them.`;
  }, [channelList, channelConfigs.data, f.channels]);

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
    if (f.zoneQuotaMode === "PERCENT" && (!f.dailyTarget || Number(f.dailyTarget) <= 0))
      return setError("Daily target is required for percentage-mode allocation.");
    const holdout = Number(f.holdoutPct);
    if (f.campaignType === "AB" && (!Number.isFinite(holdout) || holdout < 0 || holdout > 50))
      return setError("A/B holdout must be between 0 and 50 percent.");
    const gap = Number(f.stepGapDays);
    if (f.campaignType === "SERIES" && (!Number.isInteger(gap) || gap < 1)) return setError("Series step gap must be a whole number of days, at least 1.");
    if (f.campaignType === "LIFECYCLE" && !f.lifecycleSegment) return setError("Choose the lifecycle segment this campaign targets.");

    const payload: CreateCampaignPayload = {
      name: f.name.trim(),
      description: f.description.trim() || undefined,
      channels: channelList,
      base_id: Number(f.baseId),
      zone_allocations: allocations,
      zone_quota_mode: f.zoneQuotaMode,
      daily_target: f.dailyTarget ? Number(f.dailyTarget) : undefined,
      product_exclusion_codes: f.productExclusionCodes
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean),
      dnd_list_id: f.dndListId ? Number(f.dndListId) : undefined,
      cooldown_days: Number(f.cooldownDays) || 7,
      cooldown_category: f.cooldownCategory.trim() || undefined,
      message_template: f.messageTemplate.trim() || undefined,
      priority: Number(f.priority) || 100,
      sender_id: f.senderId.trim() || undefined,
      include_staff_notifications: f.includeStaffNotifications,
      channel_messages: Object.fromEntries(Object.entries(f.channelMessages).filter(([ch, v]) => f.channels.has(ch) && v.trim())),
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
            <Select label="Base" required value={f.baseId} onChange={(e) => set("baseId", e.target.value)}>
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
            <Input
              label="Excluded product codes (comma-separated)"
              value={f.productExclusionCodes}
              onChange={(e) => set("productExclusionCodes", e.target.value)}
              placeholder="AFYACALL_SUBSCRIBER"
            />
            <div className="grid grid-cols-2 gap-4">
              <Input label="Cooldown days" type="number" min={0} value={f.cooldownDays} onChange={(e) => set("cooldownDays", e.target.value)} />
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
          {zones.data && zones.data.length === 0 && <p className="text-[12.5px] text-ink-faint">No zones configured — add zones in Settings.</p>}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {(zones.data ?? []).map((z) => (
              <Input
                key={z.code}
                size="sm"
                label={z.label}
                type="number"
                min={0}
                value={f.zoneAllocations[z.code] ?? ""}
                onChange={(e) => set("zoneAllocations", { ...f.zoneAllocations, [z.code]: e.target.value })}
                placeholder="0"
              />
            ))}
          </div>
        </Section>

        <Section title="Content">
          <ContentEditor
            channels={channelList}
            template={f.messageTemplate}
            setTemplate={(v) => set("messageTemplate", v)}
            channelMessages={f.channelMessages}
            setChannelMessages={(v) => set("channelMessages", v)}
            senderId={f.senderId}
          />
        </Section>

        <Section title="Delivery">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Input label="Priority" type="number" value={f.priority} onChange={(e) => set("priority", e.target.value)} hint="Lower numbers are dispatched first." />
            <Input
              label="Sender ID (optional override)"
              value={f.senderId}
              onChange={(e) => set("senderId", e.target.value)}
              placeholder="e.g. AFYACALL or 15723"
              hint={senderIdHint}
            />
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
