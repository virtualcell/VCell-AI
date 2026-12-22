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
