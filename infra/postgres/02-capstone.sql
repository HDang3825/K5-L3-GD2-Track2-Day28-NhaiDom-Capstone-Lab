-- Phần nền của db capstone. Bảng, quyền trên bảng và publication CDC nằm ở pipeline/schema.sql.
SET client_min_messages = warning;
CREATE EXTENSION IF NOT EXISTS vector;
GRANT CONNECT ON DATABASE capstone TO cdc, ingest, agent_app;
