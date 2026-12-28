"""Cloudflare Pages に送るフォルダ（dist）を site/ から作る（2026-12-28）。

Pages は1回の公開で2万ファイルまで（超えると "Pages only supports up to 20,000 files in a deployment" で公開が止まる）。
- site/ の中身をハードリンクで dist/ に並べる（コピーしないので速く、ディスクも増えない）。
- site/data/races/日付/ の生のレースデータは、レースのページを作る日（sitegen.RACE_PAGE_DAYS）より古い日を送らない。
  ブラウザが読むのは今日の分だけ（app.js）。プレミアムの関数がレースのページの日付で読むので、ページと同じ日数は残す。
  git には今まで通り15日分残す（sitegen・研究の入力）。site/ の中は消さない（このあとデータをコミットする手順があるため）。
- 数を分類ごとにログに出す。LIMIT 以上なら公開せずに止める（理由がログに残る）。WARN 以上なら注意を出す。
python tools/deploy_site.py [site] [dist]
"""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

LIMIT = 20000   # Cloudflare Pages の上限
WARN = 18000
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def keep_from(site: Path) -> str:
    from scraper.race_days import RACE_PAGE_DAYS
    try:
        today = json.loads((site / 'data' / 'index.json').read_text(encoding='utf-8'))['date']
    except (OSError, ValueError, KeyError):
        today = datetime.now().strftime('%Y%m%d')
    return (datetime.strptime(today, '%Y%m%d') - timedelta(days=RACE_PAGE_DAYS - 1)).strftime('%Y%m%d')


def skip(rel: str, oldest: str) -> bool:
    m = re.match(r'data/races/(\d{8})/', rel)
    return bool(m and m.group(1) < oldest)


def category(rel: str) -> str:
    parts = rel.split('/')
    if parts[0] in ('race', 'og') and len(parts) > 2:
        return parts[0] + '/'
    if parts[0] == 'data' and len(parts) > 2:
        return 'data/' + parts[1] + '/'
    return parts[0] + ('/' if len(parts) > 1 else '')


def build(site: Path, dist: Path) -> dict:
    oldest = keep_from(site)
    if dist.exists():
        shutil.rmtree(dist)
    sent, skipped = collections.Counter(), 0
    for dirpath, dirnames, filenames in os.walk(site):
        dirnames[:] = [d for d in dirnames if d not in ('.git', 'node_modules', '__pycache__')]
        for name in filenames:
            src = Path(dirpath) / name
            rel = src.relative_to(site).as_posix()
            if skip(rel, oldest):
                skipped += 1
                continue
            dest = dist / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(src, dest)
            except OSError:
                shutil.copy2(src, dest)
            sent[category(rel)] += 1
    return {'total': sum(sent.values()), 'skipped_old_race_data': skipped, 'oldest_race_data': oldest, 'by_category': sent.most_common()}


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    site = Path(args[0] if args else 'site')
    dist = Path(args[1] if len(args) > 1 else 'dist')
    r = build(site, dist)
    print(f"deploy files: {r['total']} (limit {LIMIT}); old race data not sent: {r['skipped_old_race_data']} (before {r['oldest_race_data']})", flush=True)
    for k, n in r['by_category'][:15]:
        print(f'  {n:6d} {k}', flush=True)
    if r['total'] >= LIMIT:
        print(f'ERROR: Cloudflare Pages の上限 {LIMIT} ファイルを超えます（{r["total"]}）。上の内訳の大きいものを減らす', flush=True)
        return 1
    if r['total'] >= WARN:
        print(f'::warning::Cloudflare Pages に送るファイルが {r["total"]} です（上限 {LIMIT}）。内訳を見て減らす', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
