-- Groundline PostgreSQL Bootstrap Initialization
-- Executed once by Postgres docker-entrypoint-initdb.d on fresh volume initialization.
-- Separates schema-owning migration role (groundline_migrator) from non-privileged runtime role (groundline_app).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'groundline_migrator') THEN
        CREATE ROLE groundline_migrator
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT LOGIN
            PASSWORD 'change_me_migrator_dev';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'groundline_app') THEN
        CREATE ROLE groundline_app
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT LOGIN
            PASSWORD 'change_me_app_dev';
    END IF;
END
$$;

ALTER DATABASE groundline OWNER TO groundline_migrator;
ALTER SCHEMA public OWNER TO groundline_migrator;

GRANT USAGE, CREATE ON SCHEMA public TO groundline_migrator;
GRANT USAGE ON SCHEMA public TO groundline_app;

-- Ensure future tables & sequences created by groundline_migrator via Alembic grant minimal runtime DML to groundline_app
ALTER DEFAULT PRIVILEGES FOR ROLE groundline_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO groundline_app;

ALTER DEFAULT PRIVILEGES FOR ROLE groundline_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO groundline_app;
