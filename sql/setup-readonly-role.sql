-- A role for postgres-readonly-mcp: it can log in and read the reporting schema, nothing else.
-- Run as an admin. Put the password in your secrets manager, not in this file.

CREATE ROLE mcp_reader LOGIN PASSWORD :'mcp_reader_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 5;

-- Cap anything the server doesn't: a hard ceiling even if the server's own settings change.
ALTER ROLE mcp_reader SET default_transaction_read_only = on;
ALTER ROLE mcp_reader SET statement_timeout = '15s';
ALTER ROLE mcp_reader SET idle_in_transaction_session_timeout = '10s';

GRANT CONNECT ON DATABASE reporting TO mcp_reader;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO mcp_reader;

-- Grant table by table. Leave out anything with personal or patient data.
GRANT SELECT ON public.db_metrics, public.failed_logins TO mcp_reader;

-- Or, where every table in the schema is safe to read:
-- GRANT SELECT ON ALL TABLES IN SCHEMA public TO mcp_reader;
-- ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO mcp_reader;
