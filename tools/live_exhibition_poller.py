"""展示の速報（homesv の常駐。2026-12-25）。

公式の直前情報（boatrace.jp）を、締切25分前〜展示が出るまでのレースだけ20秒おきに読み、
展示タイム・チルト・スタート展示・水面気象を Supabase の関数 live-exhibition へ送る。
ページは Realtime（Postgres Changes）で受け取り、その場で展示タブを更新する（表示だけ。予想・買い目・バフは変えない）。

- 予定は公開されている https://teilog.com/data/index.json（場・レース・締切）を5分おきに読む。リポジトリには触らない。
- 解析は Actions の取得と同じ scraper.parse.parse_beforeinfo。
- 公式への読みは、1回ずつ間を空ける（REQUEST_GAP 秒）。同じレースは READ_EVERY 秒より短い間隔では読まない。
- 全艇の展示タイムとスタート展示がそろったら、そのレースはもう読まない。締切を過ぎても出なければあきらめる。
- 合言葉は環境変数 TEILOG_LIVE_WRITE_KEY（64桁の16進）。値はこのファイル・ログに書かない。

使い方（homesv）: python tools/live_exhibition_poller.py
  試し: python tools/live_exhibition_poller.py --dry-run（公式は読むが送らない。送る中身を表示するだけ。合言葉はいらない）
  必要なもの: requests, beautifulsoup4（requirements.txt にある）
  環境変数: TEILOG_LIVE_WRITE_KEY（必須）、TEILOG_LIVE_FUNCTION_URL・TEILOG_INDEX_URL（省略可）
"""
from __future__ import annotations

import json
import os
import re
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper.parse import parse_beforeinfo  # noqa: E402

JST = timezone(timedelta(hours=9))
INDEX_URL = os.environ.get('TEILOG_INDEX_URL', 'https://teilog.com/data/index.json')
FUNCTION_URL = os.environ.get('TEILOG_LIVE_FUNCTION_URL', 'https://xkibgkdniwlfocwpmuzy.supabase.co/functions/v1/live-exhibition')
OFFICIAL = 'https://www.boatrace.jp/owpc/pc/race/beforeinfo'
UA = 'Mozilla/5.0 (compatible; BoatYosouBot/1.0; +https://teilog.com/about)'
READ_EVERY = 20          # 同じレースを読む間隔（秒）
OPEN_BEFORE = 25         # 締切の何分前から読むか（12/25 の実測：公式に出たのは締切の11.0〜23.9分前）
GIVE_UP_AFTER = 2        # 締切の何分後まで待つか
REQUEST_GAP = 0.5        # 公式への読みの間（秒）
SCHEDULE_EVERY = 300     # 予定を読み直す間隔（秒）


def race_key(date: str, jcd: str, rno: int) -> str:
    return f'{date}-{jcd}-{int(rno):02d}'


def schedule(index: dict) -> list[dict]:
    """index.json から、今日のまだ終わっていないレースを [{key, date, jcd, rno, deadline(datetime)}] で返す"""
    date = index.get('date') or ''
    if not re.fullmatch(r'\d{8}', date):
        return []
    out = []
    for v in index.get('venues') or []:
        jcd = str(v.get('jcd') or '')
        if v.get('cancelled') or not re.fullmatch(r'\d{2}', jcd):
            continue
        for r in v.get('races') or []:
            rno, dl = r.get('rno'), r.get('deadline') or ''
            if r.get('result') or not isinstance(rno, int) or not re.fullmatch(r'\d{1,2}:\d{2}', dl):
                continue
            deadline = datetime.strptime(date + dl, '%Y%m%d%H:%M').replace(tzinfo=JST)
            out.append({'key': race_key(date, jcd, rno), 'date': date, 'jcd': jcd, 'rno': rno, 'deadline': deadline})
    return sorted(out, key=lambda x: x['deadline'])


def in_window(race: dict, now: datetime) -> bool:
    dl = race['deadline']
    return dl - timedelta(minutes=OPEN_BEFORE) <= now <= dl + timedelta(minutes=GIVE_UP_AFTER)


def payload(race: dict, bi: dict, seen_at: datetime) -> dict | None:
    """解析結果から送る中身を作る。展示タイムが1つも無ければ None（まだ公式に出ていない）。名前は送らない"""
    boats = [{'frame': b['frame'], 'exhibit_time': b.get('exhibit_time'), 'tilt': b.get('tilt')}
             for b in bi.get('boats') or [] if isinstance(b.get('frame'), int)]
    if not any(b['exhibit_time'] for b in boats):
        return None
    se = [{'course': x['course'], 'frame': x['frame'], 'st': x.get('st'), 'flag': x.get('flag') or ''}
          for x in bi.get('start_exhibition') or []]
    w = bi.get('weather') or {}
    weather = {k: w.get(k) for k in ('as_of', 'weather', 'wind_speed', 'wave_cm', 'air_temp', 'water_temp') if w.get(k) not in (None, '')}
    return {'race_key': race['key'], 'boats': boats, 'start_exhibition': se, 'weather': weather or None,
            'official_seen_at': seen_at.isoformat(timespec='seconds')}


def complete(bi: dict) -> bool:
    """出走する全艇の展示タイムと、スタート展示がそろったか（12/25 の実測では、公式は全部を一度に出す）"""
    live = [b for b in bi.get('boats') or [] if not b.get('absent')]
    return bool(live) and all(b.get('exhibit_time') for b in live) and len(bi.get('start_exhibition') or []) >= len(live)


class Poller:
    def __init__(self, get, post, clock=lambda: datetime.now(JST), sleep=time.sleep, log=print):
        self.get, self.post, self.clock, self.sleep, self.log = get, post, clock, sleep, log
        self.races: list[dict] = []
        self.state: dict[str, dict] = {}
        self.loaded_at = None
        self.stats = {'reads': 0, 'sent': 0, 'errors': 0}

    def refresh(self, now: datetime):
        if self.loaded_at and (now - self.loaded_at).total_seconds() < SCHEDULE_EVERY:
            return
        try:
            self.races = schedule(json.loads(self.get(INDEX_URL, None)))
            self.loaded_at = now
        except Exception as e:  # 予定が読めなくても、前の予定で続ける
            self.stats['errors'] += 1
            self.log(json.dumps({'at': now.isoformat(timespec='seconds'), 'event': 'schedule_error', 'error': str(e)[:120]}, ensure_ascii=False))
            self.loaded_at = now - timedelta(seconds=SCHEDULE_EVERY - 60)   # 1分後にもう一度

    def due(self, now: datetime) -> list[dict]:
        out = []
        for r in self.races:
            st = self.state.setdefault(r['key'], {'next': None, 'done': False, 'sent': None})
            if st['done'] or not in_window(r, now) or (st['next'] and now < st['next']):
                continue
            out.append(r)
        return out

    def read(self, race: dict, now: datetime):
        st = self.state[race['key']]
        st['next'] = now + timedelta(seconds=READ_EVERY)
        try:
            html = self.get(OFFICIAL, {'rno': race['rno'], 'jcd': race['jcd'], 'hd': race['date']})
            self.stats['reads'] += 1
            bi = parse_beforeinfo(html)
        except Exception as e:
            self.stats['errors'] += 1
            self.log(json.dumps({'at': now.isoformat(timespec='seconds'), 'event': 'read_error', 'race': race['key'], 'error': str(e)[:120]}, ensure_ascii=False))
            return
        body = payload(race, bi, now)
        if body:
            sig = json.dumps({k: body[k] for k in ('boats', 'start_exhibition', 'weather')}, sort_keys=True)
            if sig != st['sent']:
                try:
                    status = self.post(body)
                except Exception as e:
                    status = f'error {str(e)[:80]}'
                ok = status == 204
                if ok:
                    st['sent'] = sig
                    self.stats['sent'] += 1
                else:
                    self.stats['errors'] += 1
                self.log(json.dumps({'at': now.isoformat(timespec='seconds'), 'event': 'sent' if ok else 'send_error', 'race': race['key'], 'status': status,
                                     'min_before_deadline': round((race['deadline'] - now).total_seconds() / 60, 1)}, ensure_ascii=False))
            if st['sent'] == sig and complete(bi):
                st['done'] = True
        if now > race['deadline'] + timedelta(minutes=GIVE_UP_AFTER) - timedelta(seconds=READ_EVERY):
            st['done'] = True

    def tick(self):
        now = self.clock()
        self.refresh(now)
        for i, race in enumerate(self.due(now)):
            if i:
                self.sleep(REQUEST_GAP)
            self.read(race, self.clock())


def main(argv=None):
    import requests
    dry = '--dry-run' in (sys.argv[1:] if argv is None else argv)
    key = os.environ.get('TEILOG_LIVE_WRITE_KEY', '')
    if not dry and not re.fullmatch(r'[a-f0-9]{64}', key):
        raise SystemExit('TEILOG_LIVE_WRITE_KEY（64桁の16進）がありません')
    s = requests.Session()
    s.headers.update({'User-Agent': UA, 'Accept-Language': 'ja'})

    def get(url, params):
        r = s.get(url, params=params, timeout=15)
        r.raise_for_status()
        return r.text

    def post(body):
        if dry:
            print(json.dumps({'event': 'dry_run', 'would_send': body}, ensure_ascii=False), flush=True)
            return 204
        r = requests.post(FUNCTION_URL, data=json.dumps(body, ensure_ascii=False).encode('utf-8'), timeout=10,
                          headers={'Content-Type': 'application/json', 'x-teilog-live-key': key})
        return r.status_code

    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    p = Poller(get, post)
    day, last_stats = None, time.time()
    print(json.dumps({'at': datetime.now(JST).isoformat(timespec='seconds'), 'event': 'start', 'every': READ_EVERY, 'dry_run': dry}), flush=True)
    while not stop:
        p.tick()
        today = datetime.now(JST).strftime('%Y%m%d')
        if day and today != day:   # 日付が変わったら、前の日の集計を1行だけ残して状態を空にする
            print(json.dumps({'at': datetime.now(JST).isoformat(timespec='seconds'), 'event': 'day', 'date': day, **p.stats}), flush=True)
            p.state.clear()
            p.stats = {'reads': 0, 'sent': 0, 'errors': 0}
        day = today
        if time.time() - last_stats >= 600:   # 10分ごとに、その日の読んだ回数・送った回数・失敗を1行
            last_stats = time.time()
            print(json.dumps({'at': datetime.now(JST).isoformat(timespec='seconds'), 'event': 'stats', **p.stats}), flush=True)
        sys.stdout.flush()
        time.sleep(1)


if __name__ == '__main__':
    main()
