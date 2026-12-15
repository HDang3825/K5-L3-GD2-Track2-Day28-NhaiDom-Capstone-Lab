\getenv cdc_pw CDC_PASSWORD
\getenv ingest_pw INGEST_DB_PASSWORD
\getenv app_pw APP_DB_PASSWORD
\getenv airflow_pw AIRFLOW_DB_PASSWORD
\getenv litellm_pw LITELLM_DB_PASSWORD
\getenv langfuse_pw LANGFUSE_DB_PASSWORD
\getenv agent_pw AGENT_DB_PASSWORD

SELECT format('CREATE ROLE %I', r)
FROM unnest(ARRAY['cdc','ingest','agent_app','airflow','litellm','langfuse','agent_state']) AS r
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r)
\gexec

ALTER ROLE cdc         LOGIN REPLICATION PASSWORD :'cdc_pw';
ALTER ROLE ingest      LOGIN PASSWORD :'ingest_pw';
ALTER ROLE agent_app   LOGIN PASSWORD :'app_pw';
ALTER ROLE airflow     LOGIN PASSWORD :'airflow_pw';
ALTER ROLE litellm     LOGIN PASSWORD :'litellm_pw';
ALTER ROLE langfuse    LOGIN PASSWORD :'langfuse_pw';
ALTER ROLE agent_state LOGIN PASSWORD :'agent_pw';
