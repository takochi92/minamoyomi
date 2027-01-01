-- 流入の内訳（page_land・2027-01-01）：日本時間の日ごとに、外から来た表示の数と、来た元ごとの数。
-- SQL エディタ（postgres）で実行する。検索・X・note・直接（ブックマーク・アプリ・リファラーなし）・その他。
-- 下の2つ目は、検索から来た人が最初に開いたページの種類（オッズ・レース・結果など）。
select (created_at at time zone 'Asia/Tokyo')::date as jst_date,
       count(*) as visits,
       count(*) filter (where src = 'search') as search,
       count(*) filter (where src = 'x') as x,
       count(*) filter (where src = 'note') as note,
       count(*) filter (where src = 'direct') as direct,
       count(*) filter (where src = 'other') as other
from public.page_land
where created_at >= now() - interval '14 days'
group by 1
order by 1 desc;

select kind, count(*) as visits
from public.page_land
where src = 'search' and created_at >= now() - interval '7 days'
group by kind
order by visits desc;
