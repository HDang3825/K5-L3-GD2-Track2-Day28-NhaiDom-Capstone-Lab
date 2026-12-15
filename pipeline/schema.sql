CREATE SCHEMA IF NOT EXISTS crm;
CREATE SCHEMA IF NOT EXISTS erp;
CREATE SCHEMA IF NOT EXISTS serving;
CREATE TABLE IF NOT EXISTS crm.accounts (
 id text PRIMARY KEY, display_name text NOT NULL, region text NOT NULL,
 segment text NOT NULL CHECK(segment IN ('sme','mid','enterprise')),
 status text NOT NULL CHECK(status IN ('active','paused','pending')),
 credit_vnd bigint NOT NULL CHECK(credit_vnd >= 0), updated_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS erp.orders (
 id text PRIMARY KEY, account_id text NOT NULL REFERENCES crm.accounts ON DELETE CASCADE,
 amount_vnd bigint NOT NULL CHECK(amount_vnd >= 0),
 status text NOT NULL CHECK(status IN ('draft','confirmed','paid')), updated_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS erp.credit_requests (
 id text PRIMARY KEY, account_id text NOT NULL REFERENCES crm.accounts ON DELETE CASCADE,
 requested_vnd bigint NOT NULL CHECK(requested_vnd > 0), reason text NOT NULL,
 status text NOT NULL CHECK(status IN ('submitted','approved','rejected')),
 idempotency_key text UNIQUE NOT NULL, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS serving.account_features (
 id text PRIMARY KEY, display_name text, region text, segment text, status text, credit_vnd bigint,
 confirmed_orders bigint, confirmed_total_vnd bigint, open_requests bigint, gold_version bigint NOT NULL
);
GRANT USAGE ON SCHEMA crm,erp TO cdc, agent_app;
GRANT SELECT ON crm.accounts,erp.orders,erp.credit_requests TO cdc,agent_app;
GRANT INSERT ON erp.credit_requests TO agent_app;
GRANT USAGE ON SCHEMA serving TO ingest,agent_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON serving.account_features TO ingest;
GRANT SELECT ON serving.account_features TO agent_app;
DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_publication WHERE pubname='day28_publication') THEN
 CREATE PUBLICATION day28_publication FOR TABLE crm.accounts,erp.orders,erp.credit_requests;
 END IF;
END $$;
