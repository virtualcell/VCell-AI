-- Manual repair only for a confirmed backend-only public.users table.
BEGIN;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE public.users FROM anon, authenticated, PUBLIC;
COMMIT;
