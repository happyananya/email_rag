-- Postgres row-level security: a second line of tenant isolation under the user_id filters
-- in repo.py. A bug that forgets `WHERE user_id = ...` now returns no rows instead of other
-- tenants' data, and a write that names another tenant's user_id is rejected.
--
-- How it works
--   * The application connects as the master user, then `SET ROLE emailrag_app`
--     (email_rag.db.get_conn). emailrag_app is neither superuser nor BYPASSRLS, so policies apply.
--   * Each repo call runs in a transaction that sets `app.user_id` (tenant scope) or
--     `app.rls_bypass = 'on'` (system scope: sync, backfill and other cross-tenant pipeline work).
--     Both are transaction-local (`set_config(..., true)`), so nothing leaks between requests.
--   * With neither set, policies match no rows (fail closed).
--   * FORCE ROW LEVEL SECURITY also applies the policies to the table owner (the master user), so
--     connecting without SET ROLE is still protected. Migrations opt in to bypass explicitly.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'emailrag_app') THEN
        CREATE ROLE emailrag_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
END
$$;

-- Let the master user switch to the app role (PostgreSQL 16 membership options).
GRANT emailrag_app TO CURRENT_USER WITH INHERIT FALSE, SET TRUE;

GRANT USAGE ON SCHEMA public TO emailrag_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON users TO emailrag_app;
GRANT SELECT, INSERT, UPDATE, DELETE
    ON email_accounts, emails, email_chunks, summaries, drafts, action_items
    TO emailrag_app;

DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'email_accounts', 'emails', 'email_chunks', 'summaries', 'drafts', 'action_items'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', t);
        EXECUTE format(
            $policy$
            CREATE POLICY tenant_isolation ON %I
                USING (
                    current_setting('app.rls_bypass', true) = 'on'
                    OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                )
                WITH CHECK (
                    current_setting('app.rls_bypass', true) = 'on'
                    OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
                )
            $policy$,
            t
        );
    END LOOP;
END
$$;
