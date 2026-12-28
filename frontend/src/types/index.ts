// Roles are now GUI-configurable (campaign.roles), not a fixed set - see
// the Roles & Permissions page. Kept as a `string` alias (not a union)
// so existing call sites don't need updating just because the set of
// valid values is no longer known at build time.
export type Role = string;

export interface CurrentUser {
  id: number;
  email: string;
  role: Role;
  full_name: string | null;
  phone: string | null;
  two_factor_enabled: boolean;
  permissions: string[];
  session_idle_timeout_minutes: number;
}

export interface LoginResult {
  requires_otp: boolean;
  pending_token: string | null;
  access_token: string | null;
  token_type: string;
}

export interface CampaignBaseSummary {
  id: number;
  name: string;
  description: string | null;
  is_active: boolean;
}

export interface CampaignSummary {
  id: number;
  name: string;
  channels: string[];
  status: string;
  priority: number;
  sender_id: string | null;
  include_staff_notifications: boolean;
  approval_status?: "PENDING_APPROVAL" | "APPROVED" | "REJECTED";
  automation_enabled?: boolean;
  archived_at?: string | null;
}

export interface ZoneAllocationInput {
  zone_code: string;
  allocation_value: number;
}

export interface CreateCampaignPayload {
  name: string;
  description?: string;
  channels: string[];
  base_id: number;
  zone_allocations: ZoneAllocationInput[];
  zone_quota_mode: "PERCENT" | "ABSOLUTE";
  daily_target?: number;
  product_exclusion_codes: string[];
  dnd_list_id?: number;
  cooldown_days: number;
  cooldown_category?: string;
  message_template?: string;
  priority: number;
  sender_id?: string;
  include_staff_notifications: boolean;
  channel_messages?: Record<string, string>;
}

export interface CampaignRun {
  id: number;
  campaign_id: number;
  run_date: string;
  status: string;
  status_reason?: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface AudienceMember {
  customer_msisdn: string;
  zone: string;
  eligible: boolean;
}

export interface AudienceMembersPage {
  items: AudienceMember[];
  total: number;
  limit: number;
  offset: number;
}

export interface DndListSummary {
  id: number;
  name: string;
  is_active: boolean;
}

export interface MessageStatusSummary {
  counts: Record<string, number>;
}

export interface ImportSummary {
  id: number;
  source_type: "UPLOAD" | "SERVER_DROP";
  import_kind: "BASE" | "DND";
  original_filename: string | null;
  status: string;
  total_rows: number | null;
  valid_rows: number | null;
  invalid_rows: number | null;
  duplicate_rows: number | null;
  created_at: string;
}

export interface EligibilityPreview {
  total_candidates: number;
  dnd_excluded: number;
  subscriber_excluded: number;
  cooldown_excluded: number;
  final_eligible: number;
  zone_breakdown: Record<string, number>;
}

export interface ZoneConfig {
  id: number;
  code: string;
  label: string;
  parent_zone_id: number | null;
  is_active: boolean;
}

export interface ZoneCandidate {
  territory: string;
  members: number;
  code: string | null;
  valid: boolean;
  configured: boolean;
  active: boolean | null;
  matches_verbatim: boolean;
}

export interface ZoneCandidates {
  base_id: number;
  base_version_id: number;
  zones: ZoneCandidate[];
}

export interface ZoneSeedResult {
  base_id: number;
  created: string[];
  skipped: { territory: string; reason: string }[];
}

export interface ChannelConfigItem {
  channel: string;
  sender_id: string;
  tps_allocation: number;
  is_active: boolean;
}

export interface ChannelRate {
  channel: string;
  tps_allocation: number;
  current_tps: number;
}

export interface RateLimitStatus {
  global_tps_limit: number;
  global_current_tps: number;
  channels: ChannelRate[];
}

export interface DropFile {
  filename: string;
  size_bytes: number;
  modified_at: string;
  detected_format: string;
}

export interface ImportPreview {
  id: number;
  import_kind: "BASE" | "DND";
  status: string;
  total_rows: number | null;
  valid_rows: number | null;
  invalid_rows: number | null;
  duplicate_rows: number | null;
  zone_distribution: Record<string, number> | null;
  sample_rows: {
    valid: Record<string, string>[];
    rejected: { row_number: number; raw: Record<string, string>; validation_status: string; rejection_reason: string }[];
  } | null;
}

export interface AuditLogEntry {
  id: number;
  created_at: string;
  actor_id: number | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  old_value: Record<string, unknown> | null;
  new_value: Record<string, unknown> | null;
}

export interface StaffContact {
  id: number;
  name: string;
  msisdn: string;
  is_active: boolean;
}

export interface UserAccount {
  id: number;
  email: string;
  role: Role;
  full_name: string | null;
  phone: string | null;
  is_active: boolean;
  two_factor_enabled: boolean;
  last_login_at: string | null;
  last_login_ip: string | null;
  last_login_browser: string | null;
}

export interface RoleDetail {
  code: string;
  label: string;
  description: string | null;
  is_system: boolean;
  actions: string[];
}

export interface ActionCatalogItem {
  value: string;
  label: string;
}

export interface CoreMetrics {
  campaign_id: number;
  campaign_name: string;
  run_status: string;
  run_date: string;
  total_audience: number;
  unique_customers_messaged: number;
  status_counts: Record<string, number>;
  success_rate: number | null;
  duration_seconds: number | null;
  actual_tps: number | null;
  zone_breakdown: Record<string, Record<string, number>>;
  channel_breakdown: Record<string, Record<string, number>>;
  demographic_breakdown: {
    by_gender: Record<string, Record<string, number>>;
    by_arpu_segment: Record<string, Record<string, number>>;
  } | null;
}

export interface ChatEngagement {
  apu: number;
  hgu: number;
  engagement_rate: number | null;
  avg_messages_per_user: number | null;
  avg_active_days_per_user: number | null;
  days_active_distribution: Record<string, number>;
}

export interface ProviderEngagement {
  audience_size: number;
  engaged_count: number;
  engagement_rate: number | null;
  total_events: number;
}

export interface AnalyticsRollup {
  campaign_run_id: number;
  computed_at: string;
  core_metrics: CoreMetrics;
  chat_engagement: ChatEngagement | null;
  provider_engagement: ProviderEngagement | null;
}

export interface ConversionResult {
  audience_size: number;
  subscribed_count: number;
  conversion_rate: number | null;
  product_code: string;
}

export interface CampaignAnalyticsSummary {
  campaign_id: number;
  total_runs: number;
  rolled_up_runs: number;
  total_sent: number;
  total_dead: number;
  total_failed_unconfirmed: number;
  total_audience: number;
  avg_success_rate: number | null;
  avg_engagement_rate: number | null;
}

export interface ReadyCheck {
  // Driven by live backend dependency checks - kept as a plain string
  // rather than a narrow literal union so the UI degrades gracefully if
  // the backend ever reports an additional status value.
  status: string;
  checks: Record<string, string>;
}

// ---------------------------------------------------------------------------
// Phase 3-4: approval, schedules, automation, reports, alerts
// ---------------------------------------------------------------------------

export interface SmsInfo {
  encoding: "GSM-7" | "UCS-2";
  characters: number;
  units: number;
  segments: number;
  non_gsm_characters: string[];
}

export interface ScheduleConfig {
  id?: number;
  schedule_type: "ONE_TIME" | "RECURRING";
  run_date?: string | null;
  weekdays?: number[] | null;
  start_date?: string | null;
  end_date?: string | null;
  window_start: string;
  window_end: string;
  timezone?: string;
  prepare_minutes_before: number;
  continue_next_window: boolean;
  catch_up_missed: boolean;
  status?: string;
}

export interface ScheduleExecution {
  planned_date: string;
  action: string;
  campaign_run_id: number | null;
  detail: string | null;
  created_at: string;
  campaign_name?: string;
  campaign_id?: number;
}

export interface CampaignDetail extends CampaignSummary {
  description: string | null;
  base_id: number;
  product_exclusion_codes: string[];
  dnd_list_id: number | null;
  cooldown_days: number;
  cooldown_category: string | null;
  zone_quota_mode: "PERCENT" | "ABSOLUTE";
  daily_target: number | null;
  message_template: string | null;
  channel_messages: Record<string, string>;
  zone_allocations: ZoneAllocationInput[];
  approved_by: number | null;
  approved_at: string | null;
  approval_note: string | null;
  approval: { approved: boolean; changed_since_approval: boolean; config_hash: string };
  active_run_id: number | null;
  content: Record<string, SmsInfo>;
  content_errors: string[];
  schedule: ScheduleConfig | null;
  next_planned_dates: string[];
  schedule_executions: ScheduleExecution[];
}

export type Counts = Record<string, number>;

export interface RunReport {
  run: {
    id: number; campaign_id: number; campaign_name: string; run_date: string; status: string;
    status_reason: string | null; trigger: string; started_at: string | null; completed_at: string | null;
  };
  audience: { eligible: number; excluded: number; exclusions: Counts };
  messages_total: number;
  messages_terminal: number;
  messages_remaining: number;
  progress_pct: number;
  by_status: Counts;
  by_channel: Record<string, Counts>;
  by_zone: Record<string, Counts>;
  suppression_reasons: Counts;
  failure_reasons: Counts;
  gateway_attempts: Counts;
  reconciliations: Counts;
  gateway_accepted: number;
  gateway_acceptance_rate: number | null;
  ambiguous: number;
  current_tps_60s: number;
  eta_seconds: number | null;
  duration_seconds: number | null;
  avg_tps: number | null;
}

export interface UnconfirmedItem {
  id: number;
  customer_msisdn: string;
  channel: string;
  attempt_count: number;
  updated_at: string;
  decision: string | null;
  reason: string | null;
  reconciled_at: string | null;
  attempts: { attempt_number: number; attempted_at: string; outcome: string | null; kannel_port: number | null;
    http_status: number | null; gateway_response: string | null }[];
}

export interface AlertItem {
  id: number;
  alert_key: string;
  severity: "WARNING" | "CRITICAL";
  summary: string;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at?: string | null;
}

export interface CampaignHours {
  timezone: string;
  opens: string;
  closes: string;
  open_now: boolean;
  dispatch_available: boolean;
  server_time: string | null;
  next_change?: string;
}

export interface DashboardSummary {
  automation_clock: string;
  today: string;
  switches: { automation_enabled: boolean; dispatch_enabled: boolean };
  runs_today: { id: number; campaign_id: number; campaign_name: string; status: string; trigger: string;
    started_at: string | null; completed_at: string | null }[];
  run_status_counts_30d: Counts;
  messages_today: Counts;
  audience_today: number;
  scheduled: { schedule_id: number; campaign_id: number; campaign_name: string; next_date: string; window: string;
    authorised: boolean }[];
  next_execution: DashboardSummary["scheduled"][number] | null;
  throughput: Record<string, { limit_tps?: number; effective_limit_tps?: number | null;
    gateway_requests?: { last_1s: number; avg_10s: number; avg_60s: number; max_1s_60s: number } }>;
  workers: { worker_type: string; host: string | null; age_s: number; healthy: boolean }[];
  projection_freshness: { product_code: string; age_hours: number | null; fresh: boolean; last_error: string | null }[];
  outbox: { unpublished: number; oldest_unpublished_age_s: number };
  open_alerts: AlertItem[];
  unreconciled_ambiguous_30d: number;
  campaign_hours?: CampaignHours;
}

export interface SystemSettings {
  switches: { automation_enabled: boolean; dispatch_enabled: boolean };
  environment: string;
  automation_clock: string;
  clock_offset_seconds: number;
  projection_max_age_hours: number;
  tps_safety_margin_pct: number;
  campaign_hours?: CampaignHours;
}

export interface ImportProfile {
  id: number;
  name: string;
  delimiter: string;
  encoding: string;
  by_header: Record<string, string>;
  by_position: Record<string, number>;
}
