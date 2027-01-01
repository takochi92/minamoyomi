-- 流入の内訳（insert 専用・2027-01-01）。外から来た最初の1表示につき1行。
-- 持つのは来た元の種類 src（search・x・note・direct・other）とページの種類 kind と時刻だけ。
-- Cookie・IP・UA・URL・リファラーそのもの・利用者IDは持たない。
-- 書き込みは Cloudflare Pages Functions の /api/land から anon（publishable key）で行う。
-- 集計は SQL エディタ（postgres）で行う。anon・authenticated は読めない・直せない・消せない。
begin;
create table public.page_land (
  src text not null check (src in ('search', 'x', 'note', 'direct', 'other')),
  kind text not null check (kind in ('top', 'odds', 'race', 'results', 'venue', 'racer', 'motor', 'other')),
  created_at timestamptz not null default now()
);
alter table public.page_land enable row level security;
revoke all on public.page_land from public, anon, authenticated;
grant insert (src, kind) on public.page_land to anon;
create policy page_land_anon_insert on public.page_land
  for insert to anon with check (true);
commit;
