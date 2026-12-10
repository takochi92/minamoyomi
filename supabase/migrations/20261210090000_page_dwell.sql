-- トップページの直帰・滞在の計測（insert 専用）。
-- 1回の表示につき1行。Cookie・IP・UA・利用者IDは持たない。
-- 書き込みは Cloudflare Pages Functions の /api/dwell から anon（publishable key）で行う。
-- 集計は SQL エディタ（postgres）で行う。anon・authenticated は読めない・直せない・消せない。
begin;
create table public.page_dwell (
  page text not null check (page = '/'),
  stayed_10s boolean not null,
  scrolled_50pct boolean not null,
  clicked_race boolean not null,
  created_at timestamptz not null default now()
);
alter table public.page_dwell enable row level security;
revoke all on public.page_dwell from public, anon, authenticated;
grant insert (page, stayed_10s, scrolled_50pct, clicked_race) on public.page_dwell to anon;
create policy page_dwell_anon_insert on public.page_dwell
  for insert to anon with check (page = '/');
commit;
