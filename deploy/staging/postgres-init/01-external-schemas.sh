#!/bin/sh
# Staging PostgreSQL 18 initialisation (runs once, on an empty volume).
#
# Recreates - with SYNTHETIC data only, loaded later by deploy/staging/stagingctl.sh -
# the external AfyaCall tables the Campaign Engine reads, with production's
# column shapes and indexes (captured 2026-12-14 from information_schema/pg_indexes),
# and the least-privilege campaign_app role exactly as deploy/scripts/bootstrap_db.sh
# defines it. NOTE: production campaign_app is currently SUPERUSER (owner-accepted
# exception); staging deliberately keeps the intended least-privilege model so any
# code that silently depends on extra privileges fails here first.
set -eu
: "${CAMPAIGN_APP_DB_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -v app_pw="$CAMPAIGN_APP_DB_PASSWORD" <<'SQL'
ALTER DATABASE afyacall SET timezone TO 'Africa/Dar_es_Salaam';
CREATE ROLE campaign_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_pw';
ALTER ROLE campaign_app SET search_path = campaign, public;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA campaign AUTHORIZATION campaign_app;

CREATE SCHEMA subscription;
CREATE TABLE subscription.subscribers (
  id bigserial PRIMARY KEY,
  customer_msisdn varchar(50) NOT NULL,
  plan_code varchar(50) NOT NULL,
  opt_in_log_id bigint,
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  next_billing_at timestamptz,
  last_charged_at timestamptz,
  retry_count integer NOT NULL DEFAULT 0,
  last_failure_reason varchar(100),
  total_charge_attempts integer NOT NULL DEFAULT 0,
  payment_potential_score integer DEFAULT 50,
  successful_charge_count integer NOT NULL DEFAULT 0,
  billing_priority smallint NOT NULL DEFAULT 1,
  has_mpesa_success boolean DEFAULT false,
  daily_charge_attempts_count integer DEFAULT 0,
  daily_charge_attempts_date date,
  billing_holiday_until timestamptz,
  billing_holiday_grant_id bigint
);
CREATE UNIQUE INDEX uk_subscribers_msisdn_plan ON subscription.subscribers (customer_msisdn, plan_code);
CREATE INDEX idx_subscribers_plan_code ON subscription.subscribers (plan_code);
CREATE INDEX idx_subscribers_msisdn_plan ON subscription.subscribers (customer_msisdn, plan_code);

CREATE SCHEMA chat;
CREATE TABLE chat.chat_history (
  id serial PRIMARY KEY,
  session_id varchar(255) NOT NULL,
  message jsonb NOT NULL
);

CREATE SCHEMA provider;
CREATE TABLE provider.provider_appearances (
  id bigserial PRIMARY KEY,
  provider_id varchar(50) NOT NULL,
  customer_msisdn varchar(50),
  search_query text,
  appeared_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_provider_appearances_appeared_at ON provider.provider_appearances (appeared_at);
CREATE INDEX idx_provider_appearances_provider_id ON provider.provider_appearances (provider_id);
CREATE TABLE provider.provider_impressions (
  id bigserial PRIMARY KEY,
  provider_id varchar(36) NOT NULL,
  customer_msisdn varchar(15),
  viewed_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_provider_impressions_provider_id ON provider.provider_impressions (provider_id);
CREATE INDEX idx_provider_impressions_viewed_at ON provider.provider_impressions (viewed_at);

-- Grants: identical to deploy/scripts/bootstrap_db.sh (read-only outside campaign).
GRANT USAGE ON SCHEMA subscription TO campaign_app;
GRANT SELECT ON subscription.subscribers TO campaign_app;
GRANT USAGE ON SCHEMA chat TO campaign_app;
GRANT SELECT ON chat.chat_history TO campaign_app;
GRANT USAGE ON SCHEMA provider TO campaign_app;
GRANT SELECT ON provider.provider_appearances TO campaign_app;
GRANT SELECT ON provider.provider_impressions TO campaign_app;
ALTER DEFAULT PRIVILEGES FOR ROLE campaign_app IN SCHEMA campaign GRANT ALL ON TABLES TO campaign_app;
SQL
echo "staging init: campaign_app (least privilege) + mirrored external schemas created"
