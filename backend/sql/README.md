# Responding to a Supabase RLS alert

Merging this PR changes no database settings. The SQL files in this directory
document a manually managed schema. Check the live project even if the files
already enable row-level security (RLS).

## Identify and contain the exposure

1. Match the project reference in [VCellAI Security Advisor](https://supabase.com/dashboard/project/jgihatfppinstknxzdkk/advisors/security) to the deployment's Supabase
   URL. Check whether development and production share a database before testing.
   Record the flagged table and alert date privately.
2. Open the [VCellAI SQL Editor](https://supabase.com/dashboard/project/jgihatfppinstknxzdkk/sql/new).
   Start a new query, paste [the read-only audit](checks/rls.sql), click **Run**
   and look for rows where `rls_enabled` is false.
   Compare disabled tables with the current Advisor findings. If the alert
   has cleared, investigate the exposure window before closing the incident.
3. For each affected table, check existing policies in the dashboard, grants
   to `anon` and `authenticated`, and whether any clients need direct access.
   Disabled RLS alone does not establish which operations were possible.
   Existing policies become active when RLS is enabled. Review unexpected
   policies with the owner. A blank proposal for a disabled table means
   its access requirements need separate review.
4. In **SQL Editor**, open a separate blank query. Copy only the matching
   `ALTER TABLE` lines from [003_enable_rls.sql](003_enable_rls.sql) for
   confirmed backend-only tables. For example, if only `public.users` is
   affected, paste just this line and click **Run**.

   ```sql
   ALTER TABLE IF EXISTS public.users ENABLE ROW LEVEL SECURITY;
   ```

   Check the result for errors. A successful command can skip a missing table
   because of `IF EXISTS`. Rerun the audit and confirm the exact table appears
   with `rls_enabled = true`. Refresh Security Advisor and check that
   `rls_disabled_in_public` has cleared for that table.

   With no policies, [Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security)
   denies normal client roles access to rows. The [backend](../app/core/singleton.py)
   uses a service role that bypasses RLS. Keep its key server-side.
   Do not delay containment of an active exposure for a PR merge.
5. Preserve available API and database logs and check for unexpected reads
   and changes during the exposure window. If users were affected, review
   role changes and revoke and replace potentially exposed LiteLLM virtual
   keys. Escalate possible personal data exposure to the incident owner.
   Keep records, logs and credentials out of the PR.

## Fix and verify sensitive_columns_exposed in SQL Editor

1. Expand [the Security Advisor finding](https://supabase.com/dashboard/project/jgihatfppinstknxzdkk/advisors/security).
   Check the exact schema, table and column names. The alert alone does not
   identify the table here or establish that anyone accessed it. Use the
   following scripts **only if the finding names public.users** and direct
   client access is unnecessary. For another table, review its grants and
   policies with its owner before changing access.
2. In [SQL Editor](https://supabase.com/dashboard/project/jgihatfppinstknxzdkk/sql/new),
   open a blank query, paste the verification query below and click **Run**.
   Keep this tab for comparison. Confirm the backend has its own service-role
   grants for reading, inserting and updating users. Review any existing RLS
   policies. The repository expects no client policies on this table.
3. In a separate blank query, paste the entire repair below and click **Run**.
   This replaces the users-only ALTER step above. It enables RLS and removes
   direct grants from both client roles and PUBLIC (all roles). It preserves
   explicit service_role grants. RLS bypass alone does not grant table access.

**Repair (repairs/restrict_users.sql)**

```sql
-- Manual repair only for a confirmed backend-only public.users table.
BEGIN;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE public.users FROM anon, authenticated, PUBLIC;
COMMIT;
```

**Verification (checks/users_access.sql)**

```sql
-- Metadata only. Includes inherited and column-level privileges.
SELECT r.rolname, c.relrowsecurity AS rls_enabled,
       has_any_column_privilege(r.oid, c.oid, 'SELECT') AS can_read,
       has_any_column_privilege(r.oid, c.oid, 'INSERT') AS can_insert,
       has_any_column_privilege(r.oid, c.oid, 'UPDATE') AS can_update,
       has_table_privilege(r.oid, c.oid, 'DELETE') AS can_delete,
       has_table_privilege(r.oid, c.oid, 'TRUNCATE') AS can_truncate
FROM pg_catalog.pg_roles r
CROSS JOIN pg_catalog.pg_class c
WHERE c.oid = 'public.users'::regclass
  AND r.rolname IN ('anon', 'authenticated', 'service_role')
ORDER BY r.rolname;
```

4. Rerun the verification query. Expect three rows with **rls_enabled = true**.
   For **anon** and **authenticated** every `can_*` field should be false.
   For **service_role** expect can_read, can_insert and can_update to be true.
   These fields check privileges independently of RLS. If a row is missing,
   a query fails or privileges differ, check the project, role memberships
   and grants before claiming success. Avoid adding broad client policies.
5. Refresh Security Advisor. Confirm both sensitive_columns_exposed and
   rls_disabled_in_public are absent for the target. Test returning and new
   login and chat. Review logs and role changes and rotate potentially exposed
   LiteLLM keys if users were readable. Keep personal data and keys out of GitHub.

See [Supabase API security guidance](https://supabase.com/docs/guides/api/securing-your-api).

## Verify the change

- Rerun the audit and refresh Security Advisor. Confirm RLS is enabled on
  the target and the corresponding finding has cleared. Review any remaining
  policies individually. A policy count alone cannot establish access.
- In an isolated test project with matching grants and policies, seed a
  synthetic row using the backend role. Through the Data API, test both a
  publishable key alone and a normal authenticated session without service
  credentials. For each, select the fixture, insert a second fixture, and
  attempt to update and delete the first by primary key. Expect permission
  errors or zero visible/affected rows. Check with the backend role that the
  original is unchanged and the second is absent. Clean up the fixtures.
  Never use real user records for write tests.
- Test existing and first-time login with test accounts. Verify last-login
  updates, provisioning, logout and login again, then send a chat message.
  For publication and summary tables, retrieve a known saved summary and
  its linked publications. Confirm successful database reads in backend logs.
- Repeat the audit and applicable smoke tests in each affected deployment.
  If a flow fails, check backend credentials and grants first. Keep RLS
  enabled and review any necessary narrow policy with the table owner.
