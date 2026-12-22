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
