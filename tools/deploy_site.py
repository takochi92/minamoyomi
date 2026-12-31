"""Cloudflare Pages に送るフォルダ（dist）を site/ から作る（2026-12-28）。

Pages は1回の公開で2万ファイルまで（超えると "Pages only supports up to 20,000 files in a deployment" で公開が止まる）。
- site/ の中身をハードリンクで dist/ に並べる（コピーしないので速く、ディスクも増えない）。
- site/data/races/日付/ の生のレースデータは、レースのページを作る日（race_days.RACE_PAGE_DAYS）より古い日を送らない。
  ブラウザが読むのは今日の分だけ（app.js）。プレミアムの関数がレースのページの日付で読むので、ページと同じ日数は残す。
  git には今まで通り15日分残す（sitegen・研究の入力）。site/ の中は消さない（このあとデータをコミットする手順があるため）。
- 数を分類ごとにログに出す。LIMIT 以上なら公開せずに止める（理由がログに残る）。WARN 以上なら注意を出す。
- 前の生成の残り（2026-12-28 夜に追加）：update は1回に2度ページを作る（先の公開と通常の公開）。
  12/28 昼は、先の公開があった回だけ最後の公開がこの手順で止まった（先の公開のときは1万8千未満）。
  最後の生成が作った一覧（sitegen の .cache/sitegen-made.txt）・git が追跡しているファイル・data/ のどれでもないものを
  「前の生成の残り」として数える。LIMIT 以上のときだけ、それを送らない（先の公開がない回と同じ中身になる）。
- 数と内訳は、毎回 GitHub の注記（::notice:: など）にも出す。注記はログと違い、権限なしで API から読める。
- build_cache の一時ファイル（*.build-cache-tmp）は、上限に関係なく送らない（2026-12-28：同じ回の2回目の生成で
  選手ページ・選手の全出走結果・データバンクの一時ファイルが残り、送るファイルが 23,320 になった。原因は build_cache で直した）。
python tools/deploy_site.py [site] [dist]
"""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

LIMIT = 20000   # Cloudflare Pages の上限
WARN = 18000
ROOT = Path(__file__).resolve().parent.parent
MADE = ROOT / '.cache' / 'sitegen-made.txt'
ALWAYS = ('data/',)   # 生成の残りとして扱わない（取得したデータ・write_database_assets の出力）
sys.path.insert(0, str(ROOT))


def keep_from(site: Path) -> str:
    from scraper.race_days import race_page_from
    try:
        today = json.loads((site / 'data' / 'index.json').read_text(encoding='utf-8'))['date']
    except (OSError, ValueError, KeyError):
        today = datetime.now().strftime('%Y%m%d')
    return race_page_from(today)


def skip(rel: str, oldest: str) -> bool:
    m = re.match(r'data/races/(\d{8})/', rel)
    return bool(m and m.group(1) < oldest)


def is_tmp(rel: str) -> bool:
    from scraper.build_cache import TMP_SUFFIX
    return rel.endswith(TMP_SUFFIX)


def category(rel: str) -> str:
    parts = rel.split('/')
    if parts[0] in ('race', 'og') and len(parts) > 2:
        return parts[0] + '/'
    if parts[0] == 'data' and len(parts) > 2:
        return 'data/' + parts[1] + '/'
    return parts[0] + ('/' if len(parts) > 1 else '')


def read_made(path: Path = MADE):
    try:
        return set(x for x in path.read_text(encoding='utf-8').split('\n') if x)
    except OSError:
        return None


def git_tracked(site: Path):
    try:
        out = subprocess.run(['git', 'ls-files', '-z'], cwd=site, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return set(x for x in out.stdout.decode('utf-8', 'replace').split('\0') if x)


def leftovers(rels, made, tracked):
    """最後の生成が作っておらず、git も追跡しておらず、data/ でもないファイル（前の生成の残り）。一覧がなければ空。"""
    if made is None or tracked is None:
        return []
    return [r for r in rels if r not in made and r not in tracked and not r.startswith(ALWAYS)]


def top(counter, n=8):
    return ', '.join(f'{k} {v}' for k, v in counter.most_common(n))


def build(site: Path, dist: Path, made=None, tracked=None, limit=None, overlay=None) -> dict:
    """overlay：速い経路の公開の始めに固めたデータ（site/data と同じ並び）。そこにあるデータは、そちらを送る（2026-12-31：
    ページを作ったときのデータと、送るデータをそろえる）"""
    limit = LIMIT if limit is None else limit
    oldest = keep_from(site)
    rels, skipped, tmp = [], 0, collections.Counter()
    for dirpath, dirnames, filenames in os.walk(site):
        dirnames[:] = [d for d in dirnames if d not in ('.git', 'node_modules', '__pycache__')]
        for name in filenames:
            rel = (Path(dirpath) / name).relative_to(site).as_posix()
            if is_tmp(rel):
                tmp[category(rel)] += 1
                continue
            if skip(rel, oldest):
                skipped += 1
                continue
            rels.append(rel)
    left = leftovers(rels, made, tracked)
    left_cat = collections.Counter(category(r) for r in left)
    dropped = 0
    if len(rels) >= limit and left:
        gone = set(left)
        rels = [r for r in rels if r not in gone]
        dropped = len(gone)
    if dist.exists():
        shutil.rmtree(dist)
    sent = collections.Counter()
    for rel in rels:
        src, dest = site / rel, dist / rel
        if overlay is not None and rel.startswith('data/') and (Path(overlay) / rel[5:]).is_file():
            src = Path(overlay) / rel[5:]
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, dest)
        except OSError:
            shutil.copy2(src, dest)
        sent[category(rel)] += 1
    return {'total': sum(sent.values()), 'skipped_old_race_data': skipped, 'oldest_race_data': oldest,
            'by_category': sent.most_common(), 'leftovers': len(left), 'leftovers_by_category': left_cat.most_common(),
            'dropped_leftovers': dropped, 'made_list': made is not None, 'tracked_list': tracked is not None,
            'tmp_not_sent': sum(tmp.values()), 'tmp_by_category': tmp.most_common(),
            '_sent': sent, '_left': left_cat, '_tmp': tmp}


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    site = Path(args[0] if args else 'site')
    dist = Path(args[1] if len(args) > 1 else 'dist')
    try:
        snap = os.environ.get('PUBLISH_DATA_SNAPSHOT')
        r = build(site, dist, read_made(), git_tracked(site), overlay=Path(snap) if snap and Path(snap).is_dir() else None)
    except Exception as exc:   # ログを読めなくても理由が分かるよう、注記に出す
        print(f'::error title=送るフォルダを作れません::{type(exc).__name__}: {str(exc)[:300]}', flush=True)
        traceback.print_exc()
        return 1
    print(f"deploy files: {r['total']} (limit {LIMIT}); old race data not sent: {r['skipped_old_race_data']} (before {r['oldest_race_data']}); "
          f"leftovers from an earlier build: {r['leftovers']} (not sent: {r['dropped_leftovers']})", flush=True)
    for k, n in r['by_category'][:15]:
        print(f'  {n:6d} {k}', flush=True)
    if r['leftovers']:
        print('leftovers by category: ' + top(r['_left'], 15), flush=True)
    if r['tmp_not_sent']:
        print(f"build_cache temporary files not sent: {r['tmp_not_sent']} ({top(r['_tmp'], 15)})", flush=True)
    if not (r['made_list'] and r['tracked_list']):
        print('note: 生成の一覧または git の一覧が読めないため、前の生成の残りは数えていません', flush=True)
    try:   # 遅れの見張り（tools/delay_monitor.py）への記録。送るフォルダには入れない
        mon = Path(os.environ.get('TEILOG_MONITOR_DIR', '.cache/monitor'))
        mon.mkdir(parents=True, exist_ok=True)
        (mon / 'deploy.json').write_text(json.dumps({k: r[k] for k in ('total', 'leftovers', 'dropped_leftovers', 'tmp_not_sent') if k in r}), encoding='utf-8')
    except Exception:
        traceback.print_exc()
    summary = f"{r['total']} / {LIMIT}（前の生成の残り {r['leftovers']}・送らなかった {r['dropped_leftovers']}）内訳 {top(r['_sent'])}"
    if r['leftovers']:
        summary += f"。残りの内訳 {top(r['_left'])}"
    if r['tmp_not_sent']:
        summary += f"。一時ファイル（送らない）{r['tmp_not_sent']}：{top(r['_tmp'])}"
    if r['total'] >= LIMIT:
        print(f'::error title=Cloudflare Pages の上限を超えます::{summary}', flush=True)
        print(f'ERROR: Cloudflare Pages の上限 {LIMIT} ファイルを超えます（{r["total"]}）。上の内訳の大きいものを減らす', flush=True)
        return 1
    if r['dropped_leftovers']:
        print(f'::warning title=前の生成の残りを送りませんでした::{summary}', flush=True)
    elif r['total'] >= WARN:
        print(f'::warning title=Cloudflare Pages に送るファイルが多い::{summary}', flush=True)
    else:
        print(f'::notice title=Cloudflare Pages に送るファイル::{summary}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
