-- トップページの入口別タップの集計（Supabase の SQL エディタで実行）。
-- 1行＝入口の種類。visits は期間中のトップの表示回数、taps はその入口を最初に押した表示の数。
-- share_of_visits は表示に対する割合、share_of_taps は押した表示の中での割合。最後の行（tap が空）は押さずに出た表示。
-- 期間は from_day〜to_day（日本時間、両端を含む）。既定は「入口の計測を入れた日から今日まで」。
-- tap の列ができる前の行（計測を入れる前）は数えない。
with span as (
  select date '2026-12-15' as from_day,
         (now() at time zone 'Asia/Tokyo')::date as to_day
), rows as (
  select d.tap
  from public.page_dwell d, span
  where d.page = '/'
    and (d.created_at at time zone 'Asia/Tokyo')::date between span.from_day and span.to_day
), total as (
  select count(*) as visits, count(tap) as tapped from rows
)
select
  r.tap,
  t.visits,
  count(*) as taps,
  round(100.0 * count(*) / nullif(t.visits, 0), 1) as share_of_visits,
  case when r.tap is null then null else round(100.0 * count(*) / nullif(t.tapped, 0), 1) end as share_of_taps
from rows r cross join total t
group by r.tap, t.visits, t.tapped
order by r.tap is null, count(*) desc, r.tap;
