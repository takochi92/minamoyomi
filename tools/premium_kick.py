"""update-races の中から、プレミアムの夜間反映（premium-nightly）を起動する。

premium-nightly の schedule（日本時間 1:17〜7:47 の30分おき）は、GitHub が混んでいると抜ける。
2026-12-10〜12-15 は1日1回しか起動せず、それも 15:16〜21:41 だった。起動したときの「きのう」を反映するので、
朝の会員ページは「おとといまで」になっていた。前日の結果は毎晩 0:30 にはそろっている（12/11〜12/15 で確認）。

update-races は自分で次をつなぐので、夜中（0:00〜1:59）と朝（7:00〜）も確実に動く。その中から起動する。

- 起動する時間：日本時間 0:30〜1:59 と 7:00〜11:59（それ以外は schedule と手動にまかせる）
- 前日分がもう反映ずみ（premium-nightly が残す cache の印がある）なら起動しない
- premium-nightly が待ち・実行中、または直前（25分以内）に起動されていたら起動しない
- 結果がまだそろっていなければ、premium-nightly のほうが「待ち」で終わる。次の機会にまた起動する

環境変数：GITHUB_TOKEN（actions: write）、GITHUB_REPOSITORY
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

try:
    from tools.update_chain import api, parse
except ImportError:  # python tools/premium_kick.py で動かしたとき
    from update_chain import api, parse

WORKFLOW = 'premium-nightly.yml'
RECENT = 25 * 60
JST = timezone(timedelta(hours=9))


def window(now: datetime) -> bool:
    t = now.astimezone(JST)
    minutes = t.hour * 60 + t.minute
    return 30 <= minutes < 120 or 7 * 60 <= minutes < 12 * 60


def cutoff(now: datetime) -> str:
    return (now.astimezone(JST) - timedelta(days=1)).strftime('%Y%m%d')


def decide(now: datetime, published: bool, runs: list[dict]) -> str:
    if not window(now):
        return 'skip-hours'
    if published:
        return 'skip-published'
    for run in runs:
        if run.get('status') in ('queued', 'in_progress', 'pending', 'waiting', 'requested'):
            return 'skip-busy'
        if now.timestamp() - parse(run['created_at']) < RECENT:
            return 'skip-recent'
    return 'dispatch'


def main() -> int:
    now = datetime.now(timezone.utc)
    if not window(now):
        print('premium-kick: outside hours')
        return 0
    day = cutoff(now)
    key = 'premium-published-' + day
    caches = api('/actions/caches?key=' + key + '&ref=refs/heads/main').get('actions_caches') or []
    published = any(c.get('key') == key for c in caches)
    runs = [] if published else api(f'/actions/workflows/{WORKFLOW}/runs?per_page=10')['workflow_runs']
    decision = decide(now, published, runs)
    if decision == 'dispatch':
        api(f'/actions/workflows/{WORKFLOW}/dispatches', 'POST', {'ref': 'main', 'inputs': {'auto': 'true'}})
    print('premium-kick:', day, decision)
    return 0


if __name__ == '__main__':
    sys.exit(main())
