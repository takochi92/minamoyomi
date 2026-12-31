"""外の見張り（Cloudflare の update-watchdog）が動いているかを、homesv から5分おきに見る（2026-12-31 本人指示「見張り穴」）。

外の見張りは、更新の停止・表示の遅れを ntfy で知らせる役だが、見張りそのものが止まると、知らせも出ない。
そこで、見張りの /alive（鍵なし。最後に見た時刻と状態の名前だけ）を別の場所（homesv）から読み、
見張りが止まっていたら、見張りを通さずに ntfy へ直接知らせる。

- 動かす時間：外の見張りと同じ（日本時間 7:00〜22:59・0:00〜1:59）。それ以外は見ない
- 最後に見た時刻が 10分より古い、または /alive を2回続けて読めない → 「止まっている」を1回だけ知らせる
- 戻ったら「戻った」を1回だけ知らせる
- 環境変数（systemd の EnvironmentFile で渡す。このスクリプトは値を表示・記録しない）
    WATCHDOG_URL  … 見張りの URL（例 https://teilog-update-watchdog.<アカウント>.workers.dev）
    NTFY_TOPIC    … 知らせる先（外の見張りと同じ topic）
  どちらかが無ければ、判定だけしてログに出す（知らせない）
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
STALE_MIN = 10
FAILS_TO_ALERT = 2
STATE = Path(os.environ.get('WATCHDOG_ALIVE_STATE', Path.home() / '.local/state/teilog-watchdog-alive.json'))


def operating(now: datetime) -> bool:
    h = now.astimezone(JST).hour
    return h < 2 or 7 <= h < 23


def decide(prev: dict, now: datetime, alive: dict | None) -> tuple[dict, str | None]:
    """（次の状態, 知らせる種類 'down'|'up'|None）。alive は /alive の中身（読めなければ None）"""
    st = dict(prev or {})
    st['at'] = now.isoformat(timespec='seconds')
    if alive is None:
        st['fails'] = st.get('fails', 0) + 1
        down = st['fails'] >= FAILS_TO_ALERT
        why = f"/alive を {st['fails']}回続けて読めない"
    else:
        st['fails'] = 0
        try:
            seen = datetime.fromisoformat(str(alive.get('checkedAt')).replace('Z', '+00:00'))
            age = (now - seen).total_seconds() / 60
        except (TypeError, ValueError):
            age = None
        down = age is None or age > STALE_MIN
        why = '最後に見た時刻が読めない' if age is None else f'最後に見たのが {age:.0f}分前（状態 {alive.get("state")}）'
    st['why'] = why
    was = st.get('down', False)
    st['down'] = down
    if down and not was:
        return st, 'down'
    if was and not down:
        return st, 'up'
    return st, None


def read_alive(url: str) -> dict | None:
    try:
        req = urllib.request.Request(url.rstrip('/') + '/alive', headers={'User-Agent': 'teilog-watchdog-alive', 'Cache-Control': 'no-cache'})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except Exception:
        return None


def notify(topic: str, kind: str, why: str) -> int:
    title = '艇ろぐ：外の見張りが止まっています' if kind == 'down' else '艇ろぐ：外の見張りが戻りました'
    msg = (f'更新の停止・表示の遅れを知らせる見張り（Cloudflare）が動いていません（{why}）。'
           'Cloudflare の Workers の画面で teilog-update-watchdog を確かめてください。') if kind == 'down' else f'外の見張りが動いています（{why}）。'
    body = json.dumps({'topic': topic, 'title': title, 'message': msg, 'tags': ['warning' if kind == 'down' else 'white_check_mark']}).encode()
    req = urllib.request.Request('https://ntfy.sh/', data=body, method='POST', headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


def main() -> int:
    now = datetime.now(JST)
    if not operating(now):
        return 0
    url, topic = os.environ.get('WATCHDOG_URL', ''), os.environ.get('NTFY_TOPIC', '')
    if not url:
        print(json.dumps({'at': now.isoformat(timespec='seconds'), 'event': 'skip', 'why': 'WATCHDOG_URL がない'}, ensure_ascii=False))
        return 0
    try:
        prev = json.loads(STATE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        prev = {}
    st, kind = decide(prev, now, read_alive(url))
    sent = None
    if kind and topic:
        try:
            sent = notify(topic, kind, st['why'])
        except Exception as e:
            sent = f'error {type(e).__name__}'
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding='utf-8')
    print(json.dumps({'at': st['at'], 'event': kind or 'check', 'down': st['down'], 'why': st['why'],
                      **({'sent': sent} if kind else {})}, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
