-- トップページで最初に押したリンクの入口の種類（tap）を page_dwell に足す。
-- 入るのは決まった名前だけ（どのリンク・どのレースかは持たない）。押さなかった表示は null。
-- Cookie・IP・UA・利用者IDは今までどおり持たない。anon は insert だけ（読めない・直せない・消せない）。
begin;
alter table public.page_dwell
  add column tap text
  check (tap in ('soon', 'pickup', 'venue', 'buff', 'target', 'menu', 'grade', 'cond', 'past', 'guide', 'header', 'footer', 'other'));
grant insert (tap) on public.page_dwell to anon;
commit;
