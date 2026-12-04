\getenv app_password UNIFOOD_APP_PASSWORD
\getenv migration_password UNIFOOD_MIGRATION_PASSWORD
\getenv database_name POSTGRES_DB

SELECT format(
    'CREATE ROLE unifood_migrator LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS',
    :'migration_password'
) \gexec

SELECT format(
    'CREATE ROLE unifood_app LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS',
    :'app_password'
) \gexec

-- Legacy tables may still be owned by the former runtime role; only migrations may assume it.
GRANT unifood_app TO unifood_migrator WITH INHERIT TRUE, SET TRUE;

SELECT format(
    'GRANT CONNECT, TEMPORARY, CREATE ON DATABASE %I TO unifood_migrator',
    :'database_name'
) \gexec
SELECT format(
    'GRANT CONNECT, TEMPORARY ON DATABASE %I TO unifood_app',
    :'database_name'
) \gexec
ALTER SCHEMA public OWNER TO unifood_migrator;
GRANT USAGE, CREATE ON SCHEMA public TO unifood_migrator;
GRANT USAGE ON SCHEMA public TO unifood_app;
REVOKE CREATE ON SCHEMA public FROM unifood_app;

ALTER DEFAULT PRIVILEGES FOR ROLE unifood_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO unifood_app;
ALTER DEFAULT PRIVILEGES FOR ROLE unifood_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO unifood_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO unifood_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO unifood_app;
