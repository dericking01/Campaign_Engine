from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- App ---
    app_name: str = "AfyaCall Campaign Engine"
    environment: str = "development"
    api_v1_prefix: str = "/api/v1"

    # --- Postgres (existing host instance; NEVER a second database) ---
    postgres_host: str
    postgres_port: int = 5432
    postgres_db: str
    postgres_user: str
    postgres_password: str
    postgres_pool_size: int = 10
    postgres_max_overflow: int = 20

    @property
    def sqlalchemy_database_uri(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    # --- Redis ---
    redis_host: str = "redis"
    redis_port: int = 6379
    redis_db: int = 0

    # --- Kafka ---
    kafka_bootstrap_servers: str = "kafka:9092"

    # --- Kannel (downstream gateway; never called directly from the API) ---
    kannel_host: str = "192.168.1.10"
    kannel_ports: str = "6016,6017,6018"
    kannel_username: str = ""
    kannel_password: str = ""

    @property
    def kannel_port_list(self) -> list[int]:
        return [int(p) for p in self.kannel_ports.split(",") if p]

    # --- Kannel HTTP client (persistent pooled connections, Phase 2) ---
    kannel_connect_timeout_seconds: float = 2.0
    kannel_read_timeout_seconds: float = 8.0
    kannel_max_connections: int = 64
    # Keep-alive reuse is on by default; set false if the gateway closes idle
    # connections aggressively (a reused-but-dead connection is an ambiguous
    # outcome, so it must not happen routinely) - see docs/architecture.md.
    kannel_keepalive: bool = True
    kannel_keepalive_expiry_seconds: float = 4.0

    # --- Global rate limit: the hard combined ceiling (env is its single source).
    # Per-channel allocations have exactly one source too: the
    # campaign.channel_configs.tps_allocation column (see app.redis.ratelimit).
    # The old SMS/IVR/DOCTOR_TPS_ALLOCATION env vars only seed channel_configs
    # on a brand-new install (app.scripts.bootstrap); they are not read at runtime.
    # A channel allocation is that channel's own cap, not a reserved share:
    # every channel draws from the one global per-second budget, so a
    # single active channel may use the whole ceiling and concurrent
    # channels together never exceed it.
    global_tps_limit: int = 200
    seed_sms_tps_allocation: int = 200
    seed_ivr_tps_allocation: int = 200
    seed_doctor_tps_allocation: int = 200

    # --- Dispatch / recovery (Phase 2) ---
    dispatch_concurrency: int = 8  # in-flight gateway requests per dispatch worker process
    dispatch_batch_size: int = 200  # Kafka records fetched per batch
    # Runs a scheduler / audience replica prepares or initialises at once (x3 replicas).
    run_worker_concurrency: int = 2
    dispatch_ratelimit_max_wait_seconds: float = 5.0
    # A rate-limit slot is discarded (and a new one reserved) when the worker
    # wakes more than this after it - keeps every 1-second window at the
    # gateway within the TPS cap despite scheduling jitter. 0 disables.
    dispatch_slot_max_lateness_ms: float = 10.0
    # Operational safety margin under every TPS cap (channel and global):
    # the limiter reserves slots at cap x (1 - margin/100). Absorbs the
    # send-path jitter that otherwise lets a sliding 1-second window at the
    # gateway exceed the cap by ~3 % (Phase 2 measurement). The configured
    # allocations stay the source of truth; this only lowers the effective
    # rate. 0 disables. This is the ONLY headroom margin: 2.5 % of the
    # 200 TPS ceiling gives the owner-approved effective 195 TPS.
    dispatch_tps_safety_margin_pct: float = 2.5
    # A SUBMITTING claim older than this is presumed abandoned (worker crash) and
    # resolved to FAILED_UNCONFIRMED - must exceed the worst-case
    # rate-limit wait + connect + read timeout of one attempt by a wide margin.
    dispatch_claim_expiry_seconds: int = 120
    # A QUEUED message of a RUNNING run is "stranded" (its dispatch command was
    # lost) only if it is older than this AND every command published before it
    # was already consumed - see app.services.recovery_service.
    stranded_queued_threshold_seconds: int = 600
    recovery_interval_seconds: int = 30
    retry_max_backoff_seconds: int = 300
    completion_check_min_interval_seconds: float = 5.0

    # --- Eligibility (Phase 2) ---
    # Fail closed (no audience generation / no submission) when the subscriber
    # projection is older than this or has never been synced successfully.
    subscription_projection_max_age_hours: float = 48.0

    # --- Automation / sync / alerts (Phase 3-4) ---
    # Scheduler tick (hosted by worker-rotation). Both master switches live
    # in campaign.system_settings and start FALSE (migration 0015).
    automation_tick_seconds: int = 30
    # A planned run not created by window_start + this is MISSED and skipped
    # (unless the schedule sets catch_up_missed).
    automation_missed_grace_minutes: int = 15
    # Hourly subscriber projection refresh (plus a refresh before every
    # scheduled preparation). 0 disables the periodic sync.
    subscription_sync_interval_minutes: int = 60
    # Final source check: immediately before submission, re-check the batch
    # against the live subscriber table, catching customers who subscribed
    # between projection refreshes. Fails closed (batch deferred) on error.
    dispatch_final_subscriber_check: bool = True
    # Approval: the campaign owner cannot approve their own campaign.
    approval_require_second_person: bool = False
    # Alerts -> the existing AfyaCall OpenTelemetry collector (OTLP/HTTP
    # JSON logs). Empty = alerts are only stored and shown in the portal.
    alert_otlp_logs_url: str = ""
    alert_evaluate_seconds: int = 60
    alert_renotify_minutes: int = 60
    eligibility_fail_closed_when_stale: bool = True

    # --- Auth ---
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    # The JWT's own cryptographic expiry - a generous outer ceiling, not
    # the real session-length enforcement. That's session_idle_timeout_minutes
    # below (a sliding window checked on every request) - see
    # app.services.session_service.
    jwt_access_token_expire_minutes: int = 480

    # --- Sessions (sliding inactivity timeout) ---
    session_idle_timeout_minutes: int = 30

    # --- 2FA / OTP (SMS, same Kannel gateway as campaign dispatch) ---
    otp_sender_id: str = "AFYACALL"
    otp_expiry_minutes: int = 5
    otp_max_attempts: int = 5

    # --- Initial SUPER_ADMIN (created once by app.scripts.bootstrap; login is
    # by email or phone - super_username is stored as the display name) ---
    super_username: str | None = None
    super_email: str | None = None
    super_password: str | None = None
    super_phone: str | None = None

    # --- Auth hardening (Phase 2) ---
    # Comma-separated CIDRs of reverse proxies allowed to set X-Real-IP /
    # X-Forwarded-For. Empty = trust no proxy header (use the socket peer).
    trusted_proxy_cidrs: str = ""
    login_max_failures_per_identifier: int = 5
    login_identifier_window_minutes: int = 15
    login_max_attempts_per_ip: int = 30
    login_ip_window_minutes: int = 15
    otp_max_requests_per_user: int = 5
    otp_request_window_minutes: int = 15
    otp_verify_max_per_ip: int = 30
    otp_verify_ip_window_minutes: int = 15

    # --- Portal link included in welcome/reset SMS ---
    portal_url: str = "https://simba.afyacall.co.tz"

    # --- Server-side import drop path (operator-controlled, manual trigger only) ---
    server_drop_path: str = "/data/campaign/incoming"

    # --- GUI-upload staging area (separate namespace from the drop path) ---
    import_storage_path: str = "/var/lib/campaign-engine/imports/uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()
