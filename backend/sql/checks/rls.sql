-- Read-only. Include public tables created outside the checked-in schema.
select t.tablename, t.rowsecurity as rls_enabled,
       count(p.policyname) as policy_count,
       case when not t.rowsecurity and t.tablename in
         ('users', 'publications', 'biomodel_publications', 'biomodel_summaries')
         then format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', t.tablename)
       end as proposed_sql
from pg_catalog.pg_tables t
left join pg_catalog.pg_policies p
  on p.schemaname = t.schemaname and p.tablename = t.tablename
where t.schemaname = 'public'
group by t.tablename, t.rowsecurity
order by t.rowsecurity, t.tablename;
