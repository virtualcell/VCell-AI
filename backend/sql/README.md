# Responding to a Supabase RLS alert

Merging this guide changes no database settings. The SQL files in this directory
document a manually managed schema. Check the live project even if the files
already enable row-level security (RLS).

## Identify and contain the exposure

1. Match the project reference in Security Advisor to the deployment's Supabase
   URL. Check whether development and production share a database before testing.
   Record the flagged table and alert date privately.
2. Run [the read-only audit](checks/rls.sql) in the project's SQL Editor.
   Compare disabled tables with the current Advisor findings. If the alert
   has cleared, investigate the exposure window before closing the incident.
3. For each affected table, check existing policies in the dashboard, grants
   to `anon` and `authenticated`, and whether any clients need direct access.
   Disabled RLS alone does not establish which operations were possible.
   Existing policies become active when RLS is enabled. Review unexpected
   policies with the owner. A blank proposal for a disabled table means
   its access requirements need separate review.
4. For a confirmed backend-only table, run just its reviewed `proposed_sql`
   in the SQL Editor. For example, if the affected table is `public.users`:

   ```sql
   ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
   ```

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
