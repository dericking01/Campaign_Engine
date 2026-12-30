// Thin typed client over the FastAPI control-plane API. The backend base URL
// is server-side only (nginx proxies /api/ to backend-api) - no secret or
// backend-only credential is ever embedded in this bundle, per the security
// requirement that no secrets appear in the frontend build output.

import { AUTH_EXPIRED_EVENT } from "@/features/auth/constants";
import { getToken, setToken } from "./tokenStorage";
import type {
  ActionCatalogItem,
  AnalyticsRollup,
  AudienceMembersPage,
  AlertItem,
  AuditLogEntry,
  CampaignAnalyticsSummary,
  CampaignDetail,
  ImportProfile,
  DashboardSummary,
  RunProgress,
  RunReport,
  ScheduleConfig,
  ScheduleExecution,
  SmsInfo,
  SystemSettings,
  UnconfirmedItem,
  CampaignRun,
  CampaignSummary,
  ChannelConfigItem,
  CreateCampaignPayload,
  CurrentUser,
  AudienceEstimate,
  AudienceEstimateRequest,
  BaseRotation,
  BaseRotationDetail,
  BasesCooldown,
  UpcomingRun,
  BaseZones,
  CustomerProductStatus,
  DndListSummary,
  DropFile,
  EligibilityPreview,
  ConversionResult,
  ImportPreview,
  ImportSummary,
  LoginResult,
  MessageStatusSummary,
  RateLimitStatus,
  ReadyCheck,
  RoleDetail,
  StaffContact,
  UserAccount,
  ZoneCandidates,
  ZoneConfig,
  ZoneSeedResult,
  AudienceAttribute,
  CampaignPlan,
  CampaignVariant,
  CampaignVariantInput,
  FrequencyCustomer,
  FrequencySummary,
  IntelCampaignDetail,
  IntelCampaigns,
  IntelChurn,
  IntelExperiment,
  IntelFilters,
  IntelGroupBy,
  IntelMessages,
  IntelOverview,
  MessageTemplate,
  Occurrence,
  PlanEntry,
  PlanEntryPayload,
  PlannerCalendar,
  PlanPayload,
  TemplateAnalysis,
  TemplateCreatePayload,
  TemplatePreview,
  TemplateUpdatePayload,
  TemplateUsage,
  TemplateVariableDef,
  TemplateVersion,
  VariantPreview,
} from "@/types";

const API_PREFIX = "/api/v1";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getToken();
  const headers = new Headers(init?.headers);
  headers.set("Accept", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(`${API_PREFIX}${path}`, { ...init, headers });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    // 401 always means "not authenticated" (app.core.deps.get_current_user
    // is the only source of it) - broadcast so AuthProvider can clear state
    // and redirect from wherever the app currently is, e.g. a token that
    // expired mid-session. 403 (authenticated but not permitted) is a
    // normal error the calling page handles itself, not a session issue.
    if (res.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    }
    throw new ApiError(res.status, body.detail ?? res.statusText);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

/** Authenticated file download (CSV exports): fetch with the bearer token,
 * then hand the blob to the browser. */
export async function downloadFile(path: string, filename: string): Promise<void> {
  const token = getToken();
  const res = await fetch(`${API_PREFIX}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, body.detail ?? res.statusText);
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

/** Builds "?a=1&b=2" from defined, non-empty values ("" when none). */
export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    p.set(k, String(v));
  }
  const str = p.toString();
  return str ? `?${str}` : "";
}

export const api = {
  health: () => apiFetch<{ status: string }>("/health"),
  ready: () => apiFetch<ReadyCheck>("/ready"),
  me: () => apiFetch<CurrentUser>("/auth/me"),

  updateProfile: (patch: { full_name?: string; email?: string; phone?: string }) =>
    apiFetch<CurrentUser>("/auth/me", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  updateTwoFactor: (enabled: boolean) =>
    apiFetch<{ two_factor_enabled: boolean }>("/auth/me/2fa", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    }),

  requestPasswordChange: (currentPassword: string) =>
    apiFetch<{ pending_token: string }>("/auth/change-password/request", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current_password: currentPassword }),
    }),

  confirmPasswordChange: (pendingToken: string, code: string, newPassword: string) =>
    apiFetch<{ detail: string }>("/auth/change-password/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pending_token: pendingToken, code, new_password: newPassword }),
    }),

  forgotPasswordRequest: (identifier: string) =>
    apiFetch<{ pending_token: string }>("/auth/forgot-password/request", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ identifier }),
    }),

  forgotPasswordReset: (pendingToken: string, code: string, newPassword: string) =>
    apiFetch<{ detail: string }>("/auth/forgot-password/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pending_token: pendingToken, code, new_password: newPassword }),
    }),
  bases: () => apiFetch("/bases"),
  baseVersions: (baseId: number) => apiFetch(`/bases/${baseId}/versions`),
  campaigns: () => apiFetch<CampaignSummary[]>("/campaigns"),
  imports: () => apiFetch("/imports"),
  zones: () => apiFetch<ZoneConfig[]>("/system/zones"),
  createZone: (body: { code: string; label: string; parent_zone_id?: number | null }) =>
    apiFetch<ZoneConfig>("/system/zones", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  updateZone: (id: number, patch: { label?: string; is_active?: boolean }) =>
    apiFetch<ZoneConfig>(`/system/zones/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),
  zoneCandidates: (baseId: number) => apiFetch<ZoneCandidates>(`/system/zones/base-candidates/${baseId}`),
  seedZonesFromBase: (baseId: number) =>
    apiFetch<ZoneSeedResult>("/system/zones/seed-from-base", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ base_id: baseId }),
    }),
  channels: () => apiFetch<ChannelConfigItem[]>("/system/channels"),
  rateLimitStatus: () => apiFetch<RateLimitStatus>("/system/rate-limit-status"),

  updateChannelSenderId: (channel: string, senderId: string) =>
    apiFetch<ChannelConfigItem>(`/system/channels/${channel}/sender-id`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sender_id: senderId }),
    }),

  staff: () => apiFetch<StaffContact[]>("/staff"),

  createStaff: (name: string, msisdn: string) =>
    apiFetch<StaffContact>("/staff", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, msisdn }),
    }),

  updateStaff: (id: number, patch: { name?: string; msisdn?: string; is_active?: boolean }) =>
    apiFetch<StaffContact>(`/staff/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  deleteStaff: (id: number) => apiFetch<void>(`/staff/${id}`, { method: "DELETE" }),

  users: () => apiFetch<UserAccount[]>("/users"),

  createUser: (payload: { email: string; phone: string; role: string; full_name?: string }) =>
    apiFetch<UserAccount>("/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateUser: (
    id: number,
    patch: { role?: string; full_name?: string; phone?: string; is_active?: boolean }
  ) =>
    apiFetch<UserAccount>(`/users/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  resetUserPassword: (id: number) => apiFetch<UserAccount>(`/users/${id}/reset-password`, { method: "POST" }),

  deleteUser: (id: number) => apiFetch<void>(`/users/${id}`, { method: "DELETE" }),

  roles: () => apiFetch<RoleDetail[]>("/roles"),

  roleActions: () => apiFetch<ActionCatalogItem[]>("/roles/actions"),

  createRole: (payload: { code: string; label: string; description?: string; actions: string[] }) =>
    apiFetch<RoleDetail>("/roles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateRole: (code: string, patch: { label?: string; description?: string; actions?: string[] }) =>
    apiFetch<RoleDetail>(`/roles/${code}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  deleteRole: (code: string) => apiFetch<void>(`/roles/${code}`, { method: "DELETE" }),

  runRollup: (runId: number, refresh = false) =>
    apiFetch<AnalyticsRollup>(`/analytics/runs/${runId}${refresh ? "?refresh=true" : ""}`),

  runConversion: (runId: number, productCode: string) =>
    apiFetch<ConversionResult>(`/analytics/runs/${runId}/conversion?product_code=${encodeURIComponent(productCode)}`),

  campaignAnalyticsSummary: (campaignId: number) =>
    apiFetch<CampaignAnalyticsSummary>(`/analytics/campaigns/${campaignId}/summary`),

  createCampaign: (payload: CreateCampaignPayload) =>
    apiFetch<CampaignSummary>("/campaigns", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  campaignRuns: () => apiFetch<CampaignRun[]>("/campaign-runs"),

  getCampaignRun: (id: number) => apiFetch<CampaignRun>(`/campaign-runs/${id}`),

  createCampaignRun: (campaignId: number, runDate: string) =>
    apiFetch<CampaignRun>("/campaign-runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ campaign_id: campaignId, run_date: runDate }),
    }),

  audienceMembers: (runId: number, limit = 100, offset = 0) =>
    apiFetch<AudienceMembersPage>(`/audience/runs/${runId}/members?limit=${limit}&offset=${offset}`),

  messageStatusSummary: (runId: number) =>
    apiFetch<MessageStatusSummary>(`/messages/runs/${runId}/summary`),

  startRun: (runId: number) => apiFetch<{ detail: string }>(`/campaign-runs/${runId}/start`, { method: "POST" }),
  pauseRun: (runId: number) => apiFetch<{ detail: string }>(`/campaign-runs/${runId}/pause`, { method: "POST" }),
  resumeRun: (runId: number) => apiFetch<{ detail: string }>(`/campaign-runs/${runId}/resume`, { method: "POST" }),
  stopRun: (runId: number) => apiFetch<{ detail: string }>(`/campaign-runs/${runId}/stop`, { method: "POST" }),

  uploadImport: async (file: File, importKind: "BASE" | "DND" = "BASE", profileId?: number): Promise<ImportSummary> => {
    const token = getToken();
    const form = new FormData();
    form.append("file", file);
    form.append("import_kind", importKind);
    if (profileId) form.append("import_profile_id", String(profileId));
    const res = await fetch(`${API_PREFIX}/imports/upload`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new ApiError(res.status, body.detail ?? res.statusText);
    }
    return res.json();
  },

  scanDropPath: () => apiFetch<DropFile[]>("/imports/drop-path/scan"),

  createFromDrop: (filename: string, importKind: "BASE" | "DND" = "BASE", profileId?: number) =>
    apiFetch<ImportSummary>("/imports/drop-path/create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename, import_kind: importKind, import_profile_id: profileId ?? null }),
    }),

  importProfiles: () => apiFetch<ImportProfile[]>("/import-profiles"),
  saveImportProfile: (p: Omit<ImportProfile, "id">, id?: number) =>
    apiFetch<ImportProfile>(id ? `/import-profiles/${id}` : "/import-profiles", json(id ? "PUT" : "POST", p)),
  retryCommit: (id: number, body: { base_id?: number; dnd_list_name?: string }) =>
    apiFetch<ImportSummary>(`/imports/${id}/retry-commit`, json("POST", body)),

  previewImport: (id: number) => apiFetch<ImportPreview>(`/imports/${id}/preview`),

  approveImport: (
    id: number,
    body: { base_id?: number; new_base_name?: string; dnd_list_name?: string }
  ) =>
    apiFetch<ImportSummary>(`/imports/${id}/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  rejectImport: (id: number) => apiFetch<ImportSummary>(`/imports/${id}/reject`, { method: "POST" }),

  retryStaging: (id: number) =>
    apiFetch<ImportSummary>(`/imports/${id}/retry-staging`, { method: "POST" }),

  dndLists: () => apiFetch<DndListSummary[]>("/dnd/lists"),

  customerProducts: () => apiFetch<CustomerProductStatus[]>("/subscriptions/status"),

  baseZones: (baseId: number) => apiFetch<BaseZones>(`/bases/${baseId}/zones`),

  basesRotation: (fresh = false) => apiFetch<{ bases: BaseRotation[]; computed_at: number; cached: boolean }>(`/bases/rotation${fresh ? "?fresh=true" : ""}`),

  basesCooldown: () => apiFetch<BasesCooldown>("/bases/cooldown"),

  baseRotationDetail: (baseId: number, category = "GENERAL") =>
    apiFetch<BaseRotationDetail>(`/bases/${baseId}/rotation-detail?category=${encodeURIComponent(category)}`),

  audienceEstimate: (req: AudienceEstimateRequest) =>
    apiFetch<AudienceEstimate>("/audience/estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    }),

  syncSubscriptions: (productCode: string) =>
    apiFetch<{ product_code: string; upserted: number; unsubscribed: number }>(
      "/subscriptions/sync",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ product_code: productCode }),
      }
    ),

  auditLogs: () => apiFetch<AuditLogEntry[]>("/audit"),

  // --- Phase 3-4 ---
  campaignDetail: (id: number) => apiFetch<CampaignDetail>(`/campaigns/${id}/detail`),
  updateCampaign: (id: number, payload: CreateCampaignPayload) =>
    apiFetch<CampaignSummary>(`/campaigns/${id}`, json("PUT", payload)),
  duplicateCampaign: (id: number) => apiFetch<CampaignSummary>(`/campaigns/${id}/duplicate`, json("POST")),
  archiveCampaign: (id: number, archive: boolean) =>
    apiFetch<CampaignSummary>(`/campaigns/${id}/${archive ? "archive" : "unarchive"}`, json("POST")),
  approveCampaign: (id: number, note: string, automationEnabled: boolean) =>
    apiFetch<CampaignSummary>(`/campaigns/${id}/approve`, json("POST", { note, automation_enabled: automationEnabled })),
  rejectCampaign: (id: number, note: string) =>
    apiFetch<CampaignSummary>(`/campaigns/${id}/reject`, json("POST", { note })),
  contentPreview: (body: { channels: string[]; message_template?: string; channel_messages?: Record<string, string>;
    sender_id?: string }) =>
    apiFetch<{ channels: Record<string, SmsInfo>; errors: string[] }>("/campaigns/content-preview", json("POST", body)),
  setSchedule: (id: number, schedule: ScheduleConfig) =>
    apiFetch<{ schedule: ScheduleConfig; approval_reset: boolean }>(`/campaigns/${id}/schedule`, json("PUT", schedule)),
  scheduleAction: (id: number, action: "enable" | "disable" | "cancel") =>
    apiFetch<{ schedule_status: string }>(`/campaigns/${id}/schedule/${action}`, json("POST")),
  regenerateAudience: (runId: number) =>
    apiFetch<CampaignRun>(`/campaign-runs/${runId}/regenerate-audience`, json("POST")),

  runReport: (runId: number) => apiFetch<RunReport>(`/reports/runs/${runId}`),
  upcomingRuns: () => apiFetch<{ now: string; upcoming: UpcomingRun[] }>("/campaign-runs/upcoming"),
  runProgress: (runId: number) => apiFetch<RunProgress>(`/campaign-runs/${runId}/progress`),
  runEngagement: (runId: number, days: number) => apiFetch<Record<string, unknown>>(`/reports/runs/${runId}/engagement?days=${days}`),
  campaignsReport: (days = 30) => apiFetch<Record<string, unknown>[]>(`/reports/campaigns?days=${days}`),
  campaignRunsReport: (id: number) => apiFetch<Record<string, unknown>[]>(`/reports/campaigns/${id}/runs`),
  dashboard: () => apiFetch<DashboardSummary>("/dashboard/summary"),

  messages: (runId: number, status: string, limit = 100, offset = 0) =>
    apiFetch<{ items: { id: number; customer_msisdn: string; channel: string; status: string; attempt_count: number }[];
      total: number }>(`/messages/runs/${runId}?status_filter=${encodeURIComponent(status)}&limit=${limit}&offset=${offset}`),
  retryMessage: (messageId: number) => apiFetch<{ detail: string }>(`/messages/${messageId}/retry`, json("POST")),
  unconfirmed: (runId: number) =>
    apiFetch<{ items: UnconfirmedItem[]; unreconciled_total: number }>(`/messages/runs/${runId}/unconfirmed`),
  reconcile: (runId: number, messageId: number, body: { decision: string; evidence: string; reason: string;
    resend: boolean; confirm?: string }) =>
    apiFetch<{ status: string }>(`/messages/runs/${runId}/${messageId}/reconcile`, json("POST", body)),

  systemSettings: () => apiFetch<SystemSettings>("/system/settings"),
  setSwitch: (key: "automation_enabled" | "dispatch_enabled", enabled: boolean, reason: string) =>
    apiFetch<{ enabled: boolean }>(`/system/settings/${key}`, json("PUT", { enabled, reason })),
  setClockOffset: (offsetSeconds: number) =>
    apiFetch<{ automation_clock: string }>("/system/automation/clock-offset", json("PUT", { offset_seconds: offsetSeconds })),
  automationTick: () => apiFetch<Record<string, unknown>>("/system/automation/tick", json("POST")),
  automationExecutions: (limit = 100) => apiFetch<ScheduleExecution[]>(`/system/automation/executions?limit=${limit}`),
  alerts: (includeResolved = false, limit?: number) =>
    apiFetch<AlertItem[]>(`/system/alerts${qs({ include_resolved: includeResolved, limit })}`),
  toggleDndList: (id: number, action: "activate" | "deactivate", reason: string, deactivateOthers = false) =>
    apiFetch<{ is_active: boolean }>(`/dnd/lists/${id}/${action}`, json("POST", { reason, deactivate_other_versions: deactivateOthers })),

  // --- Campaign Intelligence v1 -------------------------------------------

  // Message templates
  templates: (f: { status?: string; channel?: string; language?: string; q?: string } = {}) =>
    apiFetch<MessageTemplate[]>(`/templates${qs(f)}`),
  template: (id: number) => apiFetch<MessageTemplate>(`/templates/${id}`),
  createTemplate: (body: TemplateCreatePayload) => apiFetch<MessageTemplate>("/templates", json("POST", body)),
  updateTemplate: (id: number, body: TemplateUpdatePayload) => apiFetch<MessageTemplate>(`/templates/${id}`, json("PUT", body)),
  templateVersions: (id: number) => apiFetch<TemplateVersion[]>(`/templates/${id}/versions`),
  approveTemplate: (id: number) => apiFetch<MessageTemplate>(`/templates/${id}/approve`, json("POST")),
  archiveTemplate: (id: number) => apiFetch<MessageTemplate>(`/templates/${id}/archive`, json("POST")),
  duplicateTemplate: (id: number, name?: string) =>
    apiFetch<MessageTemplate>(`/templates/${id}/duplicate`, json("POST", name ? { name } : {})),
  analyzeTemplate: (body: string) => apiFetch<TemplateAnalysis>("/templates/analyze", json("POST", { body })),
  previewTemplate: (id: number, variables?: Record<string, string>) =>
    apiFetch<TemplatePreview>(`/templates/${id}/preview`, json("POST", variables ? { variables } : {})),
  templateUsage: (id: number) => apiFetch<TemplateUsage>(`/templates/${id}/usage`),
  templateVariables: () => apiFetch<TemplateVariableDef[]>("/templates/variables"),

  // Campaign strategy
  campaignVariants: (campaignId: number) => apiFetch<CampaignVariant[]>(`/campaigns/${campaignId}/variants`),
  saveCampaignVariants: (campaignId: number, variants: CampaignVariantInput[]) =>
    apiFetch<CampaignVariant[]>(`/campaigns/${campaignId}/variants`, json("PUT", variants)),
  previewCampaignVariants: (campaignId: number) => apiFetch<VariantPreview>(`/campaigns/${campaignId}/variants/preview`),
  audienceAttributes: () => apiFetch<AudienceAttribute[]>("/audience/attributes"),

  // Planner
  plans: () => apiFetch<CampaignPlan[]>("/plans"),
  plan: (id: number) => apiFetch<{ plan: CampaignPlan; entries: PlanEntry[] }>(`/plans/${id}`),
  createPlan: (body: PlanPayload) => apiFetch<CampaignPlan>("/plans", json("POST", body)),
  updatePlan: (id: number, body: Partial<PlanPayload>) => apiFetch<CampaignPlan>(`/plans/${id}`, json("PUT", body)),
  addPlanEntry: (id: number, entry: PlanEntryPayload) => apiFetch<PlanEntry>(`/plans/${id}/entries`, json("POST", entry)),
  updatePlanEntry: (id: number, entryId: number, entry: Partial<PlanEntryPayload>) =>
    apiFetch<PlanEntry>(`/plans/${id}/entries/${entryId}`, json("PUT", entry)),
  deletePlanEntry: (id: number, entryId: number) =>
    apiFetch<{ ok: boolean }>(`/plans/${id}/entries/${entryId}`, { method: "DELETE" }),
  approvePlan: (id: number) => apiFetch<CampaignPlan>(`/plans/${id}/approve`, json("POST")),
  planAction: (id: number, action: "pause" | "resume" | "cancel") => apiFetch<CampaignPlan>(`/plans/${id}/${action}`, json("POST")),
  duplicatePlan: (id: number, body: { name: string; start_date?: string }) =>
    apiFetch<CampaignPlan>(`/plans/${id}/duplicate`, json("POST", body)),
  plannerCalendar: (from: string, to: string) => apiFetch<PlannerCalendar>(`/planner/calendar${qs({ from, to })}`),
  planExecutions: (id: number, from?: string, to?: string) => apiFetch<Occurrence[]>(`/plans/${id}/executions${qs({ from, to })}`),

  // Frequency protection
  frequencySummary: () => apiFetch<FrequencySummary>("/frequency/summary"),
  frequencyCustomer: (msisdn: string) => apiFetch<FrequencyCustomer>(`/frequency/customers/${encodeURIComponent(msisdn)}`),

  // Campaign Intelligence (analytics)
  intelOverview: (f: IntelFilters) => apiFetch<IntelOverview>(`/intelligence/overview${qs({ ...f })}`),
  intelCampaigns: (f: IntelFilters) => apiFetch<IntelCampaigns>(`/intelligence/campaigns${qs({ ...f })}`),
  intelCampaign: (campaignId: number, f: IntelFilters) =>
    apiFetch<IntelCampaignDetail>(`/intelligence/campaigns/${campaignId}${qs({ ...f })}`),
  intelMessages: (groupBy: IntelGroupBy, f: IntelFilters) =>
    apiFetch<IntelMessages>(`/intelligence/messages${qs({ ...f, group_by: groupBy })}`),
  intelExperiment: (campaignId: number, f: IntelFilters) =>
    apiFetch<IntelExperiment>(`/intelligence/experiments/${campaignId}${qs({ ...f })}`),
  intelChurn: (f: IntelFilters) => apiFetch<IntelChurn>(`/intelligence/churn${qs({ ...f })}`),
  /** CSV export of any intelligence list endpoint (format=csv). */
  intelExport: (path: string, f: Record<string, string | number | undefined>, filename: string) =>
    downloadFile(`${path}${qs({ ...f, format: "csv" })}`, filename),

  // Alerts
  evaluateAlerts: () => apiFetch<Record<string, unknown>>("/system/alerts/evaluate", json("POST")),

  previewEligibility: (baseVersionId: number, excludedProductCodes: string[]) =>
    apiFetch<EligibilityPreview>("/audience/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        base_version_id: baseVersionId,
        excluded_product_codes: excludedProductCodes,
      }),
    }),
};

// Step 1: email-or-phone + password. Returns either a real token
// (requires_otp: false - 2FA off or no phone on file) or a pending_token
// the caller must pass to verifyLoginOtp - the token is NOT stored yet
// in the requires_otp case, since no real session exists until the code
// is verified.
export async function login(identifier: string, password: string, remember = true): Promise<LoginResult> {
  const body = new URLSearchParams({ username: identifier, password });
  const res = await fetch(`${API_PREFIX}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, data.detail ?? "Login failed");
  }
  if (!data.requires_otp) {
    setToken(data.access_token, remember);
  }
  return data;
}

export async function verifyLoginOtp(pendingToken: string, code: string, remember: boolean): Promise<void> {
  const res = await fetch(`${API_PREFIX}/auth/login/verify-otp`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pending_token: pendingToken, code }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, data.detail ?? "Verification failed");
  }
  setToken(data.access_token, remember);
}

// Server-side logout: revokes the session so the token stops working
// immediately, not only in this browser. Best effort - a network failure
// or an already-expired session (401) must never block signing out
// locally, and must not trigger the AUTH_EXPIRED broadcast.
export async function logoutSession(token: string | null): Promise<void> {
  if (!token) return;
  try {
    await fetch(`${API_PREFIX}/auth/logout`, {
      method: "POST",
      headers: { Accept: "application/json", Authorization: `Bearer ${token}` },
      keepalive: true,
    });
  } catch {
    /* signed out locally regardless */
  }
}
