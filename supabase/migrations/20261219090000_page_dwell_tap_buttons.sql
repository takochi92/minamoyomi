-- トップの入口に、オッズ一覧・払戻金・モーター相場のボタン（odds・results・motor）を足す。
-- tap に入る名前を増やすだけ。列・権限は 20261214090000_page_dwell_tap.sql のまま。
begin;
alter table public.page_dwell drop constraint if exists page_dwell_tap_check;
alter table public.page_dwell
  add constraint page_dwell_tap_check
  check (tap in ('soon', 'pickup', 'venue', 'buff', 'target', 'menu', 'grade', 'cond', 'past', 'guide', 'odds', 'results', 'motor', 'header', 'footer', 'other'));
commit;
