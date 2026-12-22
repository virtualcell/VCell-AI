-- Manual Supabase SQL Editor repair for existing VCell-AI tables.
-- Copy only the lines for reviewed backend-only tables (see README.md).
-- Safe to repeat. Existing policies and grants are preserved.
ALTER TABLE IF EXISTS public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.publications ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.biomodel_publications ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.biomodel_summaries ENABLE ROW LEVEL SECURITY;
