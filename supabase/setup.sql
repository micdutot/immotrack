-- ImmoTrack : accès réservé aux membres de la famille.
-- À exécuter dans Supabase > SQL Editor. Peut être relancé sans perdre les annonces.

-- 1. Annonces partagées
create table if not exists public.annonces (
  id text primary key,
  data jsonb not null
);
alter table public.annonces enable row level security;

-- 2. Liste des membres autorisés (jamais lisible depuis l'application)
create table if not exists public.membres (
  email text primary key check (email = lower(email))
);
alter table public.membres enable row level security;
revoke all on public.membres from anon, authenticated;

-- 3. Le compte connecté fait-il partie de la famille ?
create or replace function public.est_membre()
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.membres m
    where m.email = lower(auth.jwt() ->> 'email')
  );
$$;
revoke all on function public.est_membre() from public, anon;
grant execute on function public.est_membre() to authenticated;

-- 4. Suppression des anciens accès ouverts, puis accès réservé aux membres
do $$
declare p record;
begin
  for p in select policyname from pg_policies where schemaname = 'public' and tablename = 'annonces' loop
    execute format('drop policy %I on public.annonces', p.policyname);
  end loop;
end $$;
revoke all on public.annonces from anon;
grant select, insert, update, delete on public.annonces to authenticated;
create policy "Membres de la famille" on public.annonces
  for all to authenticated
  using ((select public.est_membre()))
  with check ((select public.est_membre()));

-- 5. Mises à jour en temps réel
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'annonces'
  ) then
    alter publication supabase_realtime add table public.annonces;
  end if;
end $$;
