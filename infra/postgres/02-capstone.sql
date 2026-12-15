-- Schema nguồn theo docs/DATA-SPEC.md và quyền tối thiểu theo docs/SERVICES.md.
-- Người 1 sở hữu phần bảng; publication CDC do Người 1 thêm ở bước đăng ký Debezium.
SET client_min_messages = warning;
BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS crm;
CREATE SCHEMA IF NOT EXISTS erp;
CREATE SCHEMA IF NOT EXISTS serving;

CREATE TABLE IF NOT EXISTS crm.accounts (
    id           text PRIMARY KEY,
    display_name text NOT NULL,
    region       text NOT NULL,
    segment      text NOT NULL CHECK (segment IN ('sme', 'mid', 'enterprise')),
    status       text NOT NULL CHECK (status IN ('active', 'paused', 'pending')),
    -- Không CHECK trần theo phân khúc: contract ở lakehouse phải là nơi bắt lỗi này.
    credit_vnd   bigint NOT NULL CHECK (credit_vnd >= 0),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS erp.orders (
    id         text PRIMARY KEY,
    account_id text NOT NULL REFERENCES crm.accounts (id),
    amount_vnd bigint NOT NULL CHECK (amount_vnd >= 0),
    status     text NOT NULL CHECK (status IN ('draft', 'confirmed', 'paid')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS orders_account_idx ON erp.orders (account_id);

CREATE TABLE IF NOT EXISTS erp.credit_requests (
    id              text PRIMARY KEY,
    account_id      text NOT NULL REFERENCES crm.accounts (id),
    requested_vnd   bigint NOT NULL CHECK (requested_vnd > 0),
    reason          text NOT NULL,
    status          text NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted', 'approved', 'rejected')),
    idempotency_key text NOT NULL UNIQUE,
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS credit_requests_account_idx ON erp.credit_requests (account_id);

GRANT CONNECT ON DATABASE capstone TO cdc, ingest, agent_app;

GRANT USAGE ON SCHEMA crm, erp TO cdc, agent_app;
GRANT SELECT ON ALL TABLES IN SCHEMA crm, erp TO cdc, agent_app;
GRANT INSERT ON erp.credit_requests TO agent_app;

-- `ingest` tự tạo bảng trong serving; default privileges để agent_app đọc được bảng tạo sau.
GRANT USAGE, CREATE ON SCHEMA serving TO ingest;
GRANT USAGE ON SCHEMA serving TO agent_app;
GRANT SELECT ON ALL TABLES IN SCHEMA serving TO agent_app;
ALTER DEFAULT PRIVILEGES FOR ROLE ingest IN SCHEMA serving GRANT SELECT ON TABLES TO agent_app;

COMMIT;
