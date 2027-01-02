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
  created_at?: string | null;
  // Campaign Intelligence v1 strategy fields (optional until the backend ships them).
  campaign_type?: CampaignType;
  intent?: CampaignIntent;
  subscriber_policy?: SubscriberPolicy;
  lifecycle_segment?: LifecycleSegment | null;
  ab_config?: AbConfig | null;
  series_config?: SeriesConfig | null;
}

export interface ZoneAllocationInput {
  zone_code: string;
  allocation_value: number;
  /** The base this quota draws from; omitted = the campaign's base_id. */
  base_id?: number;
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
  campaign_type?: CampaignType;
  intent?: CampaignIntent;
  subscriber_policy?: SubscriberPolicy;
  lifecycle_segment?: LifecycleSegment | null;
  ab_config?: AbConfig | null;
  series_config?: SeriesConfig | null;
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

export type BaseRotationStatus = "FRESH" | "PARTIAL" | "NEARLY_EXHAUSTED" | "ROTATION_COMPLETE" | "IN_USE" | "NO_MEMBERS";

export interface ZoneRotation {
  zone: string;
  members: number;
  cycle_number: number;
  completed_rotations: number;
  cycle_started_at: string | null;
  eligible_at_cycle_start: number | null;
  used_this_cycle: number;
  reserved_now: number;
  contacted_customers: number;
  cycle_progress: number;
  members_used_share: number;
  rotations: number;
  last_used_at: string | null;
}

export interface BaseRotation {
  base_id: number;
  name: string;
  is_active: boolean;
  base_version_id: number | null;
  members: number;
  zones: ZoneRotation[];
  rotations: number;
  completed_rotations: number;
  cycle_progress: number;
  used_this_cycle: number;
  members_used_share: number;
  contacted_customers: number;
  reserved_now: number;
  runs: number;
  last_used_at: string | null;
  status: BaseRotationStatus;
  suggested_next: boolean;
}

export interface BaseCooldown {
  in_cooldown: number;
  clears_within_24h: number;
  first_clears_at: string | null;
  all_clear_at: string | null;
}

export interface BasesCooldown {
  bases: Record<string, BaseCooldown>;
  computed_at: number | null;
  cached: boolean;
  stale: boolean;
  pending?: boolean;
}

export interface BaseRotationDetail {
  base_id: number;
  base_version_id: number;
  cooldown_category: string;
  members: number;
  contacted_any_base: number;
  contacted_via_other_bases: number;
  in_cooldown: number;
  cooldown_ending_7d: number;
  cooldown_clears_by: string | null;
  untouched: number;
  computed_at: number;
  cached: boolean;
}

export interface BaseZones {
  base_id: number;
  base_version_id: number;
  member_count: number | null;
  zones: { zone: string; members: number }[];
  unzoned_members: number;
}

export interface ZoneEstimate {
  zone: string;
  cycle_number: number;
  base_members: number;
  dnd: number;
  already_subscribed: number;
  not_subscribed: number;
  lifecycle_not_matched: number;
  cooldown: number;
  frequency_cap: number;
  rotation_consumed: number;
  reusable_after_rotation: number;
  /** Would be eligible now, but another campaign on this base (scheduled, or
   *  still preparing) is expected to take them first. */
  upcoming_claims: number;
  claims: { campaign_id: number; customers: number }[];
  /** The exact count timed out; upcoming_claims is an upper bound. */
  claims_approximate: boolean;
  available: number;
}

export interface UpcomingClaimCampaign {
  campaign_id: number;
  campaign_name: string;
  date: string;
  state: string;
  run_id: number | null;
  approval_status: string;
  customers: number;
}

export interface AudienceEstimate {
  base_id: number;
  base_version_id: number;
  member_count: number | null;
  unzoned_members: number;
  cooldown_category: string;
  excluded_product_codes: string[];
  subscriber_policy: string;
  zones: ZoneEstimate[];
  total_available: number;
  upcoming_campaigns: UpcomingClaimCampaign[];
  computed_at: number;
  duration_ms: number;
  cached: boolean;
}

export interface AudienceEstimateRequest {
  base_id: number;
  excluded_product_codes: string[];
  cooldown_category?: string;
  subscriber_policy: string;
  lifecycle_segment?: string | null;
  /** The campaign being edited: its own scheduled run is not counted against it. */
  campaign_id?: number;
}

export interface CustomerProductStatus {
  product_code: string;
  label: string;
  plan_code_pattern: string | null;
  last_success_at: string | null;
  subscribed_count: number | null;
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
  /** Campaign Intelligence v1: excluded by the 2-per-168h frequency cap. */
  frequency_excluded?: number;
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
  /** Every base the campaign draws from (primary base included). */
  base_ids?: number[];
  bases?: { id: number; name: string }[];
  /** TEMPLATE when approved template variants supply the content. */
  content_source?: "TEMPLATE" | "TEXT";
  /** What each channel will send (template body or the campaign's own text). */
  effective_messages?: Record<string, string>;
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
  /** e.g. frequency_cap_violation, scheduled_execution_missed,
   * variant_assignment_mismatch, analytics_refresh_failing,
   * attribution_inconsistency, plus the existing operational keys. */
  alert_key: string;
  severity: "WARNING" | "CRITICAL";
  summary: string;
  detail?: Record<string, unknown> | string | null;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at?: string | null;
  notified_at?: string | null;
  recovery_notified_at?: string | null;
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

// ===========================================================================
// Campaign Intelligence v1 contracts (templates, strategy, planner,
// frequency protection, analytics). All under /api/v1.
// ===========================================================================

export type Channel = "SMS" | "IVR" | "DOCTOR";
export type CampaignType = "GENERAL" | "SMART" | "AB" | "LIFECYCLE" | "SERIES";
export type CampaignIntent = "ACQUISITION" | "ENGAGEMENT" | "RETENTION" | "REACTIVATION" | "PROMOTION" | "AWARENESS";
export type SubscriberPolicy = "EXCLUDE_SUBSCRIBED" | "TARGET_ACTIVE_SUBSCRIBERS";
export type LifecycleSegment = "NEW" | "ACTIVE" | "INACTIVE" | "FORMER" | "RECENTLY_ACTIVATED";

export const CAMPAIGN_TYPES: CampaignType[] = ["GENERAL", "SMART", "AB", "LIFECYCLE", "SERIES"];
export const CAMPAIGN_INTENTS: CampaignIntent[] = ["ACQUISITION", "ENGAGEMENT", "RETENTION", "REACTIVATION", "PROMOTION", "AWARENESS"];
export const SUBSCRIBER_POLICIES: SubscriberPolicy[] = ["EXCLUDE_SUBSCRIBED", "TARGET_ACTIVE_SUBSCRIBERS"];
export const LIFECYCLE_SEGMENTS: LifecycleSegment[] = ["NEW", "ACTIVE", "INACTIVE", "FORMER", "RECENTLY_ACTIVATED"];

export interface AbConfig {
  /** Percent of the audience held out as control, 0-50. */
  holdout_pct: number;
}
export interface SeriesConfig {
  step_gap_days: number;
}

// --- Message templates -----------------------------------------------------

export type TemplateStatus = "DRAFT" | "APPROVED" | "ARCHIVED";
export type TemplateLanguage = "sw" | "en";

export interface TemplateAnalysis {
  encoding: "GSM7" | "UCS2";
  characters: number;
  segments: number;
  per_segment_limit: number;
  non_gsm_chars: string[];
  variables: string[];
  single_segment: boolean;
}

export interface TemplateVersion {
  id: number;
  version: number;
  body: string;
  /** variable name -> fallback text */
  variables: Record<string, string>;
  analysis: TemplateAnalysis;
  created_at: string;
  created_by_name: string | null;
}

export interface MessageTemplate {
  id: number;
  name: string;
  channel: Channel;
  category: string | null;
  product_code: string | null;
  campaign_type: CampaignType | null;
  language: TemplateLanguage;
  status: TemplateStatus;
  current_version: TemplateVersion;
  usage_count: number;
  created_at: string;
  updated_at: string;
  approved_at: string | null;
  approved_by_name: string | null;
}

export interface TemplateCreatePayload {
  name: string;
  channel: Channel;
  category?: string | null;
  product_code?: string | null;
  campaign_type?: CampaignType | null;
  language: TemplateLanguage;
  body: string;
  variables?: Record<string, string>;
}

export type TemplateUpdatePayload = Partial<Omit<TemplateCreatePayload, "channel">>;

export interface TemplateVariableDef {
  name: string;
  description: string;
  example: string;
}

export interface TemplatePreview {
  text: string;
  analysis: TemplateAnalysis;
}

export interface TemplateUsage {
  campaigns: { campaign_id: number; campaign_name: string; variant_key: string | null; template_version: number }[];
  runs: number;
  contacted: number;
}

// --- Campaign strategy / variants -----------------------------------------

export type ConditionOp = "eq" | "neq" | "in" | "not_in" | "between" | "is_null" | "not_null";

export interface VariantCondition {
  attribute: string;
  op: ConditionOp;
  value: unknown;
}

export interface CampaignVariant {
  key: string;
  channel: Channel;
  template_id: number | null;
  template_version_id: number | null;
  /** derived (server) */
  template_name?: string | null;
  /** derived (server) */
  body_preview?: string | null;
  /** lower = evaluated first */
  priority: number;
  /** A/B traffic share, percent */
  weight: number;
  is_fallback: boolean;
  is_control: boolean;
  series_step: number | null;
  rule: { all: VariantCondition[] } | null;
}

export type CampaignVariantInput = Omit<CampaignVariant, "template_name" | "body_preview">;

export interface VariantPreview {
  total: number;
  by_variant: { key: string; count: number }[];
  unmatched: number;
  conflicts: { keys: string[]; description: string }[];
  warnings: string[];
}

export interface AudienceAttribute {
  key: string;
  label: string;
  type: "enum" | "number" | "date" | "bool";
  values?: string[];
  coverage_pct: number | null;
  source: string;
}

// --- Planner ---------------------------------------------------------------

export type PlanRecurrence = "NONE" | "WEEKLY" | "MONTHLY";
export type PlanStatus = "DRAFT" | "APPROVED" | "ACTIVE" | "PAUSED" | "CANCELLED" | "COMPLETED";

export interface PlanApproval {
  status: "NONE" | "APPROVED" | "INVALIDATED";
  approved_by_name: string | null;
  approved_at: string | null;
  invalidated_reason: string | null;
}

export interface CampaignPlan {
  id: number;
  name: string;
  description: string | null;
  start_date: string;
  end_date: string | null;
  recurrence: PlanRecurrence;
  status: PlanStatus;
  approval: PlanApproval;
  entry_count: number;
  created_at: string;
  updated_at: string;
}

export interface PlanPayload {
  name: string;
  description?: string | null;
  start_date: string;
  end_date?: string | null;
  recurrence: PlanRecurrence;
}

export interface PlanEntry {
  id: number;
  campaign_id: number;
  campaign_name: string;
  channels: string[];
  campaign_type: CampaignType;
  intent: CampaignIntent;
  /** Mon=0 .. Sun=6 (WEEKLY plans) */
  day_of_week: number | null;
  /** 1-31 (MONTHLY plans) */
  day_of_month: number | null;
  /** YYYY-MM-DD (NONE recurrence) */
  date: string | null;
  /** HH:MM within 08:00-18:30 */
  window_start: string;
  window_end: string;
  priority: number;
  daily_target: number | null;
  carry_over: "NONE" | "NEXT_WINDOW";
}

export type PlanEntryPayload = Pick<
  PlanEntry,
  "campaign_id" | "day_of_week" | "day_of_month" | "date" | "window_start" | "window_end" | "priority" | "daily_target" | "carry_over"
>;

export type OccurrenceStatus = "PLANNED" | "BLOCKED" | "RUNNING" | "PAUSED" | "COMPLETED" | "FAILED" | "SKIPPED" | "CANCELLED";

export interface Occurrence {
  date: string;
  window_start: string;
  window_end: string;
  plan_id: number | null;
  plan_name: string | null;
  entry_id: number | null;
  schedule_id: number | null;
  campaign_id: number;
  campaign_name: string;
  channels: string[];
  campaign_type: CampaignType;
  intent: CampaignIntent;
  priority: number;
  status: OccurrenceStatus;
  run_id: number | null;
  estimated_audience: number | null;
  estimated_minutes: number | null;
  warnings: string[];
}

export interface PlannerCalendar {
  occurrences: Occurrence[];
  capacity: { date: string; planned_messages: number; daily_capacity: number }[];
  campaign_hours: { opens: string; closes: string; timezone: string };
}

// --- Frequency protection --------------------------------------------------

export interface FrequencySummary {
  cap: number;
  window_hours: number;
  customers_contacted_window: number;
  customers_at_cap: number;
  customers_one_contact: number;
  ambiguous_held: number;
  reservations_open: number;
  exclusions: { today: number; window: number };
  by_day: { date: string; contacts: number; exclusions: number }[];
  legacy_entries: number;
  updated_at: string;
}

export interface FrequencyCustomer {
  msisdn: string;
  cap: number;
  window_hours: number;
  active_contacts: number;
  remaining: number;
  next_eligible_at: string | null;
  contacts: {
    at: string;
    campaign_id: number | null;
    campaign_name: string | null;
    run_id: number | null;
    channel: string;
    state: "CONTACTED" | "AMBIGUOUS" | "RESERVED" | "LEGACY";
    source: string;
  }[];
}

// --- Campaign Intelligence (analytics) --------------------------------------

export type MetricUnit = "count" | "pct" | "tzs" | "tps" | "seconds" | "minutes";

export interface IntelMetric {
  key: string;
  label: string;
  /** For unit "pct" the value is a fraction (0.123 = 12.3%). */
  value: number | null;
  unit: MetricUnit;
  available: boolean;
  reason: string | null;
  denominator: string | null;
  definition: string;
}

export interface IntelSource {
  key: string;
  label: string;
  available: boolean;
  coverage_from: string | null;
  coverage_to: string | null;
  note: string | null;
}

export interface IntelMeta {
  refreshed_at: string | null;
  attribution_window_days: number;
  attribution_model: string;
  sources: IntelSource[];
}

export interface IntelFilters {
  from?: string;
  to?: string;
  product_code?: string;
  zone?: string;
  campaign_id?: number | string;
  channel?: string;
  campaign_type?: string;
  intent?: string;
}

export type IntelTrendPoint = { date: string } & Record<string, number | null | string>;

export interface IntelOverview {
  meta: IntelMeta;
  /** Consequential metrics for the executive view (fixed order). */
  executive: IntelMetric[];
  metrics: IntelMetric[];
  trend: IntelTrendPoint[];
}

export interface IntelCampaignRow {
  campaign_id: number;
  campaign_name: string;
  campaign_type: CampaignType | null;
  intent: CampaignIntent | null;
  base_name: string | null;
  product_codes: string[];
  channels: string[];
  runs: number;
  targeted: number | null;
  eligible: number | null;
  contacted: number | null;
  /** fraction */
  accepted_rate: number | null;
  failed: number | null;
  ambiguous: number | null;
  suppressed: number | null;
  activations: number | null;
  engaged: number | null;
  payers: number | null;
  revenue_tzs: number | null;
  opt_outs: number | null;
  /** fraction */
  conversion_rate: number | null;
  revenue_per_contact: number | null;
  subscribers_contacted: number | null;
  churned_subscribers: number | null;
  /** fraction */
  churn_rate: number | null;
}

export interface IntelCampaigns {
  meta: IntelMeta;
  rows: IntelCampaignRow[];
}

export interface IntelCampaignRunRow {
  run_id: number;
  run_date: string;
  status: string;
  targeted?: number | null;
  eligible?: number | null;
  contacted?: number | null;
  accepted_rate?: number | null;
  activations?: number | null;
  conversion_rate?: number | null;
  revenue_tzs?: number | null;
  exclusion_breakdown: Record<string, number>;
  duration_s: number | null;
  actual_tps: number | null;
  [k: string]: unknown;
}

export interface IntelBreakdownRow {
  key?: string;
  label?: string;
  zone?: string;
  variant_key?: string;
  contacted?: number | null;
  activations?: number | null;
  conversion_rate?: number | null;
  revenue_tzs?: number | null;
  [k: string]: unknown;
}

export interface IntelCampaignMessage {
  variant_key: string | null;
  channel: string | null;
  body: string | null;
  template: string | null;
  is_control?: boolean;
  weight?: number;
  series_step?: number | null;
}

export interface IntelCampaignDetail {
  meta: IntelMeta;
  campaign: {
    id: number;
    name: string;
    campaign_type?: CampaignType | null;
    intent?: CampaignIntent | null;
    description?: string | null;
    subscriber_policy?: string | null;
    base_name?: string | null;
    channels: string[];
    product_codes: string[];
    messages: IntelCampaignMessage[];
    [k: string]: unknown;
  };
  metrics: IntelMetric[];
  executive: IntelMetric[];
  churn: IntelChurn;
  runs: IntelCampaignRunRow[];
  by_zone: IntelBreakdownRow[];
  by_variant: IntelBreakdownRow[];
  trend: IntelTrendPoint[];
}

export type IntelGroupBy = "template" | "variant" | "campaign_type" | "product" | "zone" | "hour";

export interface IntelMessageRow {
  key: string;
  label: string;
  sample_size: number;
  contacted: number | null;
  activations: number | null;
  conversion_rate: number | null;
  engaged: number | null;
  engagement_rate: number | null;
  revenue_tzs: number | null;
  revenue_per_contact: number | null;
  opt_outs: number | null;
  opt_out_rate: number | null;
  low_sample: boolean;
}

export interface IntelMessages {
  meta: IntelMeta;
  group_by: IntelGroupBy;
  rows: IntelMessageRow[];
}

export interface IntelExperiment {
  meta: IntelMeta;
  variants: {
    key: string;
    is_control: boolean;
    contacted: number;
    conversions: number;
    rate: number | null;
    ci_low: number | null;
    ci_high: number | null;
  }[];
  conclusion: "INSUFFICIENT_DATA" | "NO_SIGNIFICANT_DIFFERENCE" | "SIGNIFICANT";
  note: string | null;
}

export interface IntelChurnRow {
  key: string;
  label: string;
  /** distinct churned subscribers */
  churned: number;
  /** churn events (plan level) */
  events: number;
  /** contacted subscribers in the group; null when no valid denominator */
  subscribers: number | null;
  /** fraction */
  churn_rate: number | null;
  low_sample: boolean;
  note?: string;
}

export interface IntelChurn {
  meta: IntelMeta;
  window_days: number;
  subscribers_contacted: number;
  contacted_customers: number;
  churned_subscribers: number;
  churn_rate: number | null;
  churn_events: number;
  customer_level_churned: number;
  horizons: { days: number; churned: number; churn_rate: number | null }[];
  by_day: { day: number; churned: number }[];
  by_type: IntelChurnRow[];
  by_product: IntelChurnRow[];
  by_variant: IntelChurnRow[];
  by_template: IntelChurnRow[];
  by_zone: IntelChurnRow[];
  movement: { activations: number; reactivations: number; churn_events: number; net: number };
  definitions: Record<string, string>;
}

/** GET /campaign-runs/{id}/progress */
export interface RunProgressStep {
  key: string;
  label: string;
  state: "pending" | "active" | "done";
  seconds: number | null;
  pct?: number;
  detail: Record<string, unknown>;
}

export type UpcomingRunState = "WAITING" | "PREPARING" | "NEEDS_APPROVAL" | "WILL_BE_MISSED" | "SKIPPED" | "DEFERRED";

export interface UpcomingRun {
  schedule_id: number;
  campaign_id: number;
  campaign_name: string;
  channels: string[];
  schedule_type: string;
  date: string;
  prepare_at: string;
  window_start: string;
  window_end: string;
  start_by: string;
  catch_up_missed: boolean;
  continue_next_window: boolean;
  state: UpcomingRunState;
  detail: string | null;
  following_date: string | null;
}

export interface RunProgress {
  run_id: number;
  status: string;
  status_reason: string | null;
  base_members: number | null;
  audience: number | null;
  messages: number;
  active_step: string | null;
  steps: RunProgressStep[];
  live_query: { step: string; seconds: number; waiting_on: string | null } | null;
  audience_build_seconds: number | null;
  audience_build_estimate: { seconds: number; based_on_runs: number } | null;
  recorded: boolean;
  dispatch: RunDispatchView;
  updated_at: number;
}

/** Where a run stands in dispatch and why (fair dispatch shares each
 * channel equally between its running runs). */
export interface RunDispatchView {
  state:
    | "preparing" | "waiting_schedule" | "waiting_worker" | "initialising" | "dispatching" | "blocked"
    | "paused" | "completed" | "cancelled" | "failed" | string;
  reason: string | null;
  tps: number | null;
  share_tps: number | null;
  capacity_tps: number | null;
  runs_sharing: number | null;
  outstanding: number | null;
  remaining: number;
  eta_seconds: number | null;
  waiting_seconds: number | null;
}
