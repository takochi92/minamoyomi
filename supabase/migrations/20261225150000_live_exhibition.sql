-- 展示の速報（2026-12-25）。homesv が公式の直前情報を読み、関数 live-exhibition を通して書く。
-- ページは公開キーで「読むだけ」（Realtime の Postgres Changes と、最初の1回の読み）。名前・登録番号は入れない。
create table if not exists public.live_exhibition (
  race_key text primary key check (race_key ~ '^[0-9]{8}-[0-9]{2}-[0-9]{2}$'),
  race_date date not null,
  jcd text not null check (jcd ~ '^[0-9]{2}$'),
  rno smallint not null check (rno between 1 and 12),
  boats jsonb not null check (jsonb_typeof(boats) = 'array'),
  start_exhibition jsonb not null default '[]' check (jsonb_typeof(start_exhibition) = 'array'),
  weather jsonb check (weather is null or jsonb_typeof(weather) = 'object'),
  official_seen_at timestamptz not null,
  written_at timestamptz not null default now()
);
alter table public.live_exhibition enable row level security;
revoke all on public.live_exhibition from anon, authenticated;
grant select on public.live_exhibition to anon, authenticated;
grant select, insert, update, delete on public.live_exhibition to service_role;
drop policy if exists live_exhibition_read on public.live_exhibition;
create policy live_exhibition_read on public.live_exhibition for select to anon, authenticated
  using (race_date >= (now() at time zone 'Asia/Tokyo')::date - 1);
do $$ begin
  if not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime'
                 and schemaname = 'public' and tablename = 'live_exhibition') then
    alter publication supabase_realtime add table public.live_exhibition;
  end if;
end $$;
