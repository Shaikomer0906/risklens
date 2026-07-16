-- ============================================================
-- RiskLens Phase 3: Snowflake Warehouse, Modeling, RBAC & Audit
-- ============================================================

-- 1. Warehouse & Database Setup
CREATE WAREHOUSE IF NOT EXISTS risklens_wh
  WITH WAREHOUSE_SIZE = 'XSMALL'
  AUTO_SUSPEND = 60
  AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE;

CREATE DATABASE IF NOT EXISTS risklens_db;
CREATE SCHEMA IF NOT EXISTS risklens_db.raw;
CREATE SCHEMA IF NOT EXISTS risklens_db.curated;
CREATE SCHEMA IF NOT EXISTS risklens_db.analytics;

-- 2. Secure S3 Integration (IAM role trust, not raw keys)
CREATE OR REPLACE STORAGE INTEGRATION risklens_s3_integration
  TYPE = EXTERNAL_STAGE
  STORAGE_PROVIDER = 'S3'
  ENABLED = TRUE
  STORAGE_AWS_ROLE_ARN = 'arn:aws:iam::207262936883:role/risklens-snowflake-role'
  STORAGE_ALLOWED_LOCATIONS = ('s3://risklens-curated-data-shaik-omer/');

CREATE OR REPLACE STAGE risklens_db.raw.s3_curated_stage
  URL = 's3://risklens-curated-data-shaik-omer/transactions_enriched/'
  STORAGE_INTEGRATION = risklens_s3_integration
  FILE_FORMAT = (TYPE = 'PARQUET');

-- 3. Raw Table + Load from S3
CREATE OR REPLACE TABLE risklens_db.raw.transactions_enriched (
  transaction_id STRING,
  account_id STRING,
  timestamp TIMESTAMP_NTZ,
  amount FLOAT,
  merchant STRING,
  merchant_category STRING,
  city STRING,
  state STRING,
  is_fraud INT,
  fraud_type STRING,
  home_city STRING,
  home_state STRING,
  typical_min_amount FLOAT,
  typical_max_amount FLOAT,
  txn_count_last_10min INT,
  amount_outside_typical_range BOOLEAN,
  location_mismatch BOOLEAN
);

COPY INTO risklens_db.raw.transactions_enriched
  FROM @risklens_db.raw.s3_curated_stage
  FILE_FORMAT = (TYPE = 'PARQUET')
  MATCH_BY_COLUMN_NAME = CASE_INSENSITIVE;

-- 4. Star Schema: Fact + Dimension Tables
CREATE OR REPLACE TABLE risklens_db.curated.dim_accounts AS
SELECT DISTINCT
  account_id, home_city, home_state, typical_min_amount, typical_max_amount
FROM risklens_db.raw.transactions_enriched;

CREATE OR REPLACE TABLE risklens_db.curated.fact_transactions AS
SELECT
  transaction_id, account_id, timestamp, amount, merchant, merchant_category,
  city, state, is_fraud, fraud_type, txn_count_last_10min,
  amount_outside_typical_range, location_mismatch
FROM risklens_db.raw.transactions_enriched;

-- 5. RBAC: Role-Based Access Control
CREATE ROLE IF NOT EXISTS risklens_analyst;   -- read-only, curated/analytics only
CREATE ROLE IF NOT EXISTS risklens_engineer;  -- full read/write, all schemas
CREATE ROLE IF NOT EXISTS risklens_auditor;   -- read-only, curated + audit visibility

GRANT USAGE ON WAREHOUSE risklens_wh TO ROLE risklens_analyst;
GRANT USAGE ON WAREHOUSE risklens_wh TO ROLE risklens_engineer;
GRANT USAGE ON WAREHOUSE risklens_wh TO ROLE risklens_auditor;

-- Analyst: curated + analytics only, NO access to raw
GRANT USAGE ON DATABASE risklens_db TO ROLE risklens_analyst;
GRANT USAGE ON SCHEMA risklens_db.curated TO ROLE risklens_analyst;
GRANT USAGE ON SCHEMA risklens_db.analytics TO ROLE risklens_analyst;
GRANT SELECT ON ALL TABLES IN SCHEMA risklens_db.curated TO ROLE risklens_analyst;
GRANT SELECT ON ALL TABLES IN SCHEMA risklens_db.analytics TO ROLE risklens_analyst;

-- Engineer: full pipeline access
GRANT USAGE ON DATABASE risklens_db TO ROLE risklens_engineer;
GRANT ALL ON SCHEMA risklens_db.raw TO ROLE risklens_engineer;
GRANT ALL ON SCHEMA risklens_db.curated TO ROLE risklens_engineer;
GRANT ALL ON SCHEMA risklens_db.analytics TO ROLE risklens_engineer;
GRANT ALL ON ALL TABLES IN SCHEMA risklens_db.raw TO ROLE risklens_engineer;
GRANT ALL ON ALL TABLES IN SCHEMA risklens_db.curated TO ROLE risklens_engineer;
GRANT ALL ON ALL TABLES IN SCHEMA risklens_db.analytics TO ROLE risklens_engineer;

-- Auditor: read-only on curated
GRANT USAGE ON DATABASE risklens_db TO ROLE risklens_auditor;
GRANT USAGE ON SCHEMA risklens_db.curated TO ROLE risklens_auditor;
GRANT SELECT ON ALL TABLES IN SCHEMA risklens_db.curated TO ROLE risklens_auditor;

-- 6. Audit Logging: track access to sensitive raw data
CREATE TABLE IF NOT EXISTS risklens_db.raw.access_audit_log (
  log_id STRING DEFAULT UUID_STRING(),
  accessed_by STRING,
  role_used STRING,
  query_text STRING,
  accessed_table STRING,
  accessed_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

-- Refresh audit log with new raw-table access events (safe to re-run repeatedly)
INSERT INTO risklens_db.raw.access_audit_log (accessed_by, role_used, query_text, accessed_table, accessed_at)
SELECT
  user_name, role_name, query_text, 'RISKLENS_DB.RAW.TRANSACTIONS_ENRICHED', start_time
FROM TABLE(risklens_db.INFORMATION_SCHEMA.QUERY_HISTORY())
WHERE query_text ILIKE '%raw.transactions_enriched%'
  AND execution_status = 'SUCCESS'
  AND start_time > (SELECT COALESCE(MAX(accessed_at), '2000-01-01') FROM risklens_db.raw.access_audit_log);

-- ============================================================
-- NOTE: Testing RBAC boundaries requires disabling secondary
-- roles first (USE SECONDARY ROLES NONE), since Snowflake
-- sessions inherit all held roles' privileges by default when
-- USE SECONDARY ROLES ALL is active. This was discovered and
-- fixed during testing - see audit log for the real evidence.
-- ============================================================
