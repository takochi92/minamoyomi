-- トップページの直帰・滞在の集計（Supabase の SQL エディタで実行）。
-- 日本時間の日別と、最後の行（jst_date が空）に期間の合計。
-- 期間は from_day〜to_day（日本時間、両端を含む）。既定は「計測開始から今日まで」。
with span as (
  select date '2026-12-10' as from_day,
         (now() at time zone 'Asia/Tokyo')::date as to_day
), rows as (
  select (d.created_at at time zone 'Asia/Tokyo')::date as jst_date, d.*
  from public.page_dwell d, span
  where d.page = '/'
    and (d.created_at at time zone 'Asia/Tokyo')::date between span.from_day and span.to_day
)
select
  jst_date,
  count(*) as visits,
  round(100.0 * count(*) filter (where stayed_10s) / count(*), 1) as stayed_10s_pct,
  round(100.0 * count(*) filter (where scrolled_50pct) / count(*), 1) as scrolled_50pct_pct,
  round(100.0 * count(*) filter (where clicked_race) / count(*), 1) as clicked_race_pct,
  round(100.0 * count(*) filter (where not stayed_10s and not scrolled_50pct and not clicked_race) / count(*), 1) as quick_exit_pct
from rows
group by rollup (jst_date)
order by jst_date nulls last;
