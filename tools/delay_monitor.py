"""表示の遅れ・欠落の見張り（2026-12-30。監査 delay-audit-1229 の次版）。

締切前後に効く表示（展示・結果・オッズ・遅延/中止・要約帯・欠場）と、更新のしくみ（公開の間隔・取得失敗・
送るファイル数・checkout・プレミアムの夜間反映）を、1回ごとに決まった閾値で判定する。

- 判定は ok（正常）・warn（注意：ログの注記だけ）・ng（異常：外の監視 update-watchdog が通知する）・skip（見ない時間帯・材料なし）。
- 通知はここではしない。ここは「判定」と「ログの注記」まで。通知は Cloudflare の update-watchdog が
  monitor.json を毎分読み、ng に変わったとき・戻ったときだけ送る（同じ状態が続く間は送らない）。
- 推測で埋めない：材料（ファイル・公式の時刻）が無い項目は skip とし、理由を detail に書く。

使い方
  更新の中（update.yml）：python -m tools.delay_monitor --site site --out dist/monitor.json --annotate
  外から（homesv・試し）：python -m tools.delay_monitor --live [--now 2026-12-30T10:00] [--state FILE]
  入力（更新の中だけ）：.cache/monitor/run-near.json・run-rest.json・run-fast.json（scraper.run）、deploy.json（tools/deploy_site.py）、
                         環境変数 UPDATE_STARTED・CHECKOUT_DONE・CHECKOUT_RETRY・NEAR_OUTCOME・GITHUB_TOKEN
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
SITE = 'https://teilog.com'
SCHEMA = 1
MONITOR_DIR = Path(os.environ.get('TEILOG_MONITOR_DIR', '.cache/monitor'))
SLUG = {"01": "kiryu", "02": "toda", "03": "edogawa", "04": "heiwajima", "05": "tamagawa", "06": "hamanako", "07": "gamagori",
        "08": "tokoname", "09": "tsu", "10": "mikuni", "11": "biwako", "12": "suminoe", "13": "amagasaki", "14": "naruto",
        "15": "marugame", "16": "kojima", "17": "miyajima", "18": "tokuyama", "19": "shimonoseki", "20": "wakamatsu",
        "21": "ashiya", "22": "fukuoka", "23": "karatsu", "24": "omura"}

# 閾値（分）。根拠は 12/27〜29 の実測（delay-audit-1229/report.md）。warn はログの注記だけ、ng は通知の対象。
LIMITS = {
    # 展示：締切5分前を過ぎても静的に出ていない → warn（12/29 は 27% のレース）。
    #       公式の掲載（homesv の常駐が見た時刻）から 8分たっても静的に出ていない → ng。
    #       公式の時刻が無いときは、締切を過ぎても出ていないレースが同時に3つ以上 → ng。
    'exhibition_warn_before': 5, 'exhibition_official_ng': 8, 'exhibition_past_deadline_ng_count': 3,
    # 結果：公式は締切+5〜7分。締切+16分で warn（公式から約10分。12/29 の90%は公式から15.8分）。
    #       締切+30分（公式から約23分）を過ぎたレースが1つ、または締切+20分を過ぎたレースが同時に5つ以上 → ng。
    'result_warn_after': 16, 'result_ng_after': 30, 'result_count_after': 20, 'result_ng_count': 5,
    # オッズ：締切15分前〜締切のレースで、締切前オッズが12分より古い → warn。
    #         25分より古い・まったく無いレースが2つ以上 → ng（公開が1回抜けた程度＝21分では ng にしない）。
    'odds_window': 15, 'odds_warn_age': 12, 'odds_ng_age': 25, 'odds_ng_count': 2,
    # 結果の表：払戻金は出たのに、着順・スタート（ST）の表が空のまま。締切+25分 warn、締切+45分 ng（1レースでも）。締切+180分まで見る。
    #           12/30 昼〜12/31 に、終わったレースの多くで空のまま残ったのを、だれも見ていなかった（2026-12-31）
    'table_warn_after': 25, 'table_ng_after': 45, 'table_window': 180,
    # 遅延・中止：締切+60分たっても結果も中止も出ていない → ng（中止・順延の取りこぼし。12/27 の結果の最悪は締切+62分）。
    'cancel_missing_after': 60,
    # 公開の間隔（外から見たときの、最後の公開からの経過）：12分 warn、20分 ng（update-watchdog の停止通知と同じ）。
    'publish_warn_age': 12, 'publish_ng_age': 20,
    # 1回の更新の長さ（更新の中）：12分 warn（12/29 の90%は11.4分）、20分 ng。
    'run_warn': 12, 'run_ng': 20,
    # 取得失敗（near＋rest の合計）：3件 warn、10件または2割 ng。
    'fetch_warn': 3, 'fetch_ng': 10, 'fetch_ng_ratio': 0.2,
    # 送るファイル数：Cloudflare Pages の上限は2万。18,000 warn（deploy_site.py と同じ）、19,500 ng。
    'files_warn': 18000, 'files_ng': 19500,
    # checkout：ふだん約40秒。90秒 warn（またはやり直しを使った）、240秒 ng（4分の打ち切りに達した）。
    'checkout_warn': 90, 'checkout_ng': 240,
    # プレミアムの夜間反映：前日分が 9:30 までに反映されていなければ warn、12:00 で ng（12:00 で自動の起動が終わる）。
    'premium_warn_at': '09:30', 'premium_ng_at': '12:00',
}
LABELS = {
    'exhibition': '展示', 'result': '結果', 'odds': 'オッズ', 'delay_cancel': '遅延・中止', 'summary_strip': '要約帯',
    'absent': '欠場', 'publish_interval': '公開の間隔', 'run_duration': '1回の更新の長さ', 'fetch_errors': '取得失敗',
    'file_count': '送るファイル数', 'checkout': 'checkout', 'premium': 'プレミアムの鮮度', 'jobs': '定期の仕事',
    'result_table': '結果の表（着順・ST）',
    'live_feed': '展示速報の送り手（homesv）',
}
ORDER = list(LABELS)


def jst(s: str, date: str | None = None) -> datetime | None:
    """'HH:MM'（date の日）・'YYYY-MM-DDTHH:MM'・ISO 8601 を JST の datetime に"""
    if not s or not isinstance(s, str):
        return None
    try:
        if re.fullmatch(r'\d{1,2}:\d{2}', s) and date:
            h, m = map(int, s.split(':'))
            return datetime(int(date[:4]), int(date[4:6]), int(date[6:8]), tzinfo=JST) + timedelta(hours=h, minutes=m)
        t = datetime.fromisoformat(s)
        return t if t.tzinfo else t.replace(tzinfo=JST)
    except ValueError:
        return None


def mins(a: datetime, b: datetime) -> float:
    return round((a - b).total_seconds() / 60, 1)


def exhibit_shown(race: dict) -> bool:
    """ページの展示タブに展示タイムが出るか（sitegen.shown_before と同じ：before か before_live に1艇でも展示タイム）"""
    for k in ('before', 'before_live'):
        if any(b.get('exhibit_time') for b in ((race.get(k) or {}).get('boats') or [])):
            return True
    return False


def absent_frames(race: dict) -> set:
    out = {b.get('frame') for b in ((race.get('racelist') or {}).get('boats') or []) if b.get('absent')}
    out |= {b.get('frame') for b in ((race.get('before') or {}).get('boats') or []) if b.get('absent')}
    return {f for f in out if f}


def strip_stages(race: dict, html: str) -> tuple:
    """（データの予想の段階, ページの要約帯の段階）"""
    m = re.search(r'<div class="sb-lab">AI本命 <small>([^<]*)予想</small>', html)
    return (race.get('prediction') or {}).get('stage'), (m.group(1) if m else None)


class Local:
    """更新の中：生成したての site/ を読む"""
    recheck_wait = 0          # 同じファイルを読むので、読み直しは要らない
    extra_reads = 10000       # 締切まわりより前のレースを読む上限（手元のファイルなので全部）

    def __init__(self, site: Path):
        self.site = site

    def _read(self, rel: str):
        p = self.site / rel
        return p.read_text(encoding='utf-8') if p.exists() else None

    def index(self):
        s = self._read('data/index.json')
        return json.loads(s) if s else None

    def freshness(self):
        s = self._read('freshness.json')
        return json.loads(s) if s else None

    def race(self, d, jcd, rno):
        s = self._read(f'data/races/{d}/{jcd}{int(rno):02d}.json')
        return json.loads(s) if s else None

    def page(self, d, jcd, rno):
        return self._read(f'race/{d}/{SLUG[jcd]}-{rno}.html')

    def config(self):
        return self._read('config.js')


class Live:
    """外から：公開中の teilog.com を読む（GET だけ）"""
    # 要約帯のデータとページが食い違ったら、この秒数おいて1回だけ読み直す。データを読んでからページを読むまでに公開が切り替わる・
    # 公開の直後の数秒は Cloudflare が前の版を返すことがある（12/31 16:16 実測）ため。#168 のあと ng 4回は全部これだった
    recheck_wait = 5
    recheck_max = 3           # 1回の判定で読み直すレースの上限（見張りの時間を延ばしすぎない）
    extra_reads = 6           # 結果の表を見るために、締切まわりより前のレースを読む上限（外から読むので少なく）

    def __init__(self, base: str = SITE):
        self.base = base

    def _get(self, rel: str):
        req = urllib.request.Request(f'{self.base}/{rel}{"&" if "?" in rel else "?"}m={int(time.time())}',
                                     headers={'User-Agent': 'teilog-delay-monitor', 'Cache-Control': 'no-cache', 'Accept-Encoding': 'gzip'})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read()
                if r.headers.get('Content-Encoding') == 'gzip':
                    import gzip
                    body = gzip.decompress(body)
                return body.decode('utf-8')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def index(self):
        s = self._get('data/index.json')
        return json.loads(s) if s else None

    def freshness(self):
        s = self._get('freshness.json')
        return json.loads(s) if s else None

    def race(self, d, jcd, rno):
        s = self._get(f'data/races/{d}/{jcd}{int(rno):02d}.json')
        return json.loads(s) if s else None

    def page(self, d, jcd, rno):
        return self._get(f'race/{d}/{SLUG[jcd]}-{rno}')

    def config(self):
        return self._get('config.js')


def official_seen(src, date: str) -> dict | None:
    """homesv の常駐が公式の展示を見た時刻（Supabase の live_exhibition・公開キーで読むだけ）。読めなければ None"""
    try:
        cfg = src.config() or ''
        url = (re.search(r'https://[a-z0-9]+\.supabase\.co', cfg) or [None])[0]
        key = (re.search(r'sb_publishable_[A-Za-z0-9_-]+|eyJ[\w-]+\.[\w-]+\.[\w-]+', cfg) or [None])[0]
        if not url or not key:
            return None
        req = urllib.request.Request(f'{url}/rest/v1/live_exhibition?race_date=eq.{date[:4]}-{date[4:6]}-{date[6:]}&select=race_key,official_seen_at',
                                     headers={'apikey': key, 'Authorization': 'Bearer ' + key})
        with urllib.request.urlopen(req, timeout=15) as r:
            rows = json.loads(r.read())
        return {x['race_key']: jst(x['official_seen_at']) for x in rows if x.get('official_seen_at')}
    except Exception:
        return None


def result(cid, state, value=None, limit=None, detail='', keys=()):
    return {'id': cid, 'label': LABELS[cid], 'state': state, 'value': value, 'limit': limit, 'detail': detail, 'keys': list(keys)[:12]}


def races_today(idx: dict, date: str):
    for v in (idx or {}).get('venues') or []:
        for r in v.get('races') or []:
            dl = jst(r.get('deadline'), date)
            if dl:
                yield v, r, dl


def evaluate(src, now: datetime, run: dict | None = None, official: dict | None = None) -> dict:
    """判定の本体。src は Local か Live。run は更新の中の記録（無ければ外から見た判定だけ）"""
    L, run = LIMITS, run or {}
    idx = src.index() or {}
    date = idx.get('date') or now.strftime('%Y%m%d')
    today = date == now.strftime('%Y%m%d')
    out = []
    live_races = [(v, r, dl) for v, r, dl in races_today(idx, date)] if today else []
    active = [(v, r, dl) for v, r, dl in live_races if not v.get('cancelled')]
    # 締切まわりのレースだけ中身を読む（締切40分前〜締切45分後）
    near = {}
    for v, r, dl in active:
        if -45 <= mins(dl, now) <= 40:
            try:
                near[(v['jcd'], r['rno'])] = src.race(date, v['jcd'], r['rno'])
            except Exception:
                near[(v['jcd'], r['rno'])] = None
    key = lambda v, r: f"{date}-{v['jcd']}-{int(r['rno']):02d}"
    name = lambda v, r: f"{v.get('name', v['jcd'])}{r['rno']}R"

    def guard(cid, fn):
        try:
            out.append(fn())
        except Exception as e:  # 見張りそのものが落ちても、更新は止めない
            out.append(result(cid, 'warn', detail=f'判定できませんでした（{type(e).__name__}: {str(e)[:80]}）'))

    # 展示
    def c_exhibition():
        if not active:
            return result('exhibition', 'skip', detail='今日のレースなし')
        late, ng_official, past = [], [], []
        for v, r, dl in active:
            left = mins(dl, now)
            if r.get('result') or r.get('cancelled') or not (-10 <= left <= L['exhibition_warn_before']):
                continue
            race = near.get((v['jcd'], r['rno']))
            if race is None or exhibit_shown(race):
                continue
            late.append(f'{name(v, r)}（締切{left:+.0f}分）')
            if left < 0:
                past.append(key(v, r))
            seen = (official or {}).get(key(v, r))
            if seen and mins(now, seen) >= L['exhibition_official_ng']:
                ng_official.append(f'{name(v, r)}（公式から{mins(now, seen):.0f}分）')
        src_note = '公式の時刻あり' if official is not None else '公式の時刻なし（homesv の常駐の記録が読めない）'
        if ng_official or len(past) >= L['exhibition_past_deadline_ng_count']:
            return result('exhibition', 'ng', len(late), L['exhibition_official_ng'], '静的に展示が出ていない：' + '・'.join(ng_official or late) + f'（{src_note}）', past)
        if late:
            return result('exhibition', 'warn', len(late), L['exhibition_warn_before'], '締切5分前を過ぎて展示なし：' + '・'.join(late) + f'（{src_note}）', past)
        return result('exhibition', 'ok', 0, L['exhibition_warn_before'], src_note)
    guard('exhibition', c_exhibition)

    # 展示速報の送り手（homesv の常駐）が止まっていないか（2026-12-31 本人指示「見張り穴」）。
    # 締切15分前〜締切5分後で、データに展示があるレースが3つ以上あるのに、どれも送り手の記録（公式を見た時刻）がない → 異常、半分未満 → 注意
    def c_live_feed():
        if official is None:
            return result('live_feed', 'skip', detail='送り手の記録（Supabase）を読めない')
        shown = [(v, r) for v, r, dl in active if -5 <= mins(dl, now) <= 15 and not r.get('cancelled')
                 and near.get((v['jcd'], r['rno'])) and exhibit_shown(near[(v['jcd'], r['rno'])])]
        if len(shown) < 3:
            return result('live_feed', 'skip', detail=f'見るレースが少ない（{len(shown)}）')
        got = sum(1 for v, r in shown if official.get(key(v, r)))
        if got == 0:
            return result('live_feed', 'ng', got, len(shown), f'展示の出た{len(shown)}レースのどれにも、送り手の記録がない（homesv の常駐が止まっている）')
        if got * 2 < len(shown):
            return result('live_feed', 'warn', got, len(shown), f'展示の出た{len(shown)}レースのうち、送り手の記録は{got}レースだけ')
        return result('live_feed', 'ok', got, len(shown), f'{len(shown)}レース中{got}レースに記録あり')
    guard('live_feed', c_live_feed)

    # 結果
    def c_result():
        if not active:
            return result('result', 'skip', detail='今日のレースなし')
        warn, ng = [], []
        for v, r, dl in active:
            after = mins(now, dl)
            if r.get('result') or r.get('cancelled') or after < L['result_warn_after']:
                continue
            (ng if after >= L['result_ng_after'] else warn).append((f'{name(v, r)}（締切+{after:.0f}分）', key(v, r), after))
        items = ng + warn
        many = sum(1 for x in items if x[2] >= L['result_count_after']) >= L['result_ng_count']
        if ng or many:
            return result('result', 'ng', len(items), L['result_ng_after'], '結果が出ていない：' + '・'.join(x for x, _, _ in items), [k for _, k, _ in items])
        if warn:
            return result('result', 'warn', len(warn), L['result_warn_after'], '結果が出ていない：' + '・'.join(x for x, _, _ in warn), [k for _, k, _ in warn])
        return result('result', 'ok', 0, L['result_warn_after'])
    guard('result', c_result)

    # 結果の表（着順・スタート）
    def c_result_table():
        warn, ng, seen, extra = [], [], 0, 0
        for v, r, dl in sorted(active, key=lambda x: x[2], reverse=True):     # 新しい締切から
            after = mins(now, dl)
            if not r.get('result') or r.get('cancelled') or not L['table_warn_after'] <= after <= L['table_window']:
                continue
            race = near.get((v['jcd'], r['rno']))
            if race is None:
                if extra >= getattr(src, 'extra_reads', 0):
                    continue
                extra += 1
                try:
                    race = src.race(date, v['jcd'], r['rno'])
                except Exception:
                    race = None
            res = (race or {}).get('result') or {}
            if not res.get('finished') or res.get('cancelled'):
                continue
            seen += 1
            if res.get('order') and res.get('start'):
                continue
            (ng if after >= L['table_ng_after'] else warn).append((f'{name(v, r)}（締切+{after:.0f}分）', key(v, r)))
        if ng:
            return result('result_table', 'ng', len(ng), L['table_ng_after'], '着順・STが空：' + '・'.join(x for x, _ in ng + warn), [k for _, k in ng])
        if warn:
            return result('result_table', 'warn', len(warn), L['table_warn_after'], '着順・STが空：' + '・'.join(x for x, _ in warn), [k for _, k in warn])
        if not seen:
            return result('result_table', 'skip', detail='締切25分〜3時間の終わったレースなし')
        return result('result_table', 'ok', 0, L['table_warn_after'], f'{seen}レースとも着順・STあり')
    guard('result_table', c_result_table)

    # オッズ
    def c_odds():
        warn, ng, seen = [], [], 0
        for v, r, dl in active:
            left = mins(dl, now)
            if r.get('result') or r.get('cancelled') or not (0 <= left <= L['odds_window']):
                continue
            race = near.get((v['jcd'], r['rno']))
            if race is None:
                continue
            seen += 1
            at = jst(((race.get('odds_pre') or {}).get('at')), date)
            if not at:
                ng.append(f'{name(v, r)}（締切前オッズなし）')
                continue
            age = mins(now, at)
            if age >= L['odds_ng_age']:
                ng.append(f'{name(v, r)}（{age:.0f}分前のオッズ）')
            elif age >= L['odds_warn_age']:
                warn.append(f'{name(v, r)}（{age:.0f}分前のオッズ）')
        if not seen:
            return result('odds', 'skip', detail='締切15分前〜締切のレースなし')
        if len(ng) >= L['odds_ng_count']:
            return result('odds', 'ng', len(ng), L['odds_ng_age'], '古いオッズ：' + '・'.join(ng + warn))
        if ng or warn:
            return result('odds', 'warn', len(ng) + len(warn), L['odds_warn_age'], '古いオッズ：' + '・'.join(ng + warn))
        return result('odds', 'ok', 0, L['odds_warn_age'], f'{seen}レース')
    guard('odds', c_odds)

    # 遅延・中止
    def c_delay_cancel():
        if not live_races:
            return result('delay_cancel', 'skip', detail='今日のレースなし')
        missing, mism = [], []
        for v, r, dl in live_races:
            if v.get('cancelled') or r.get('cancelled') or r.get('result'):
                continue
            if mins(now, dl) >= L['cancel_missing_after']:
                missing.append((f'{name(v, r)}（締切+{mins(now, dl):.0f}分）', key(v, r)))
        for v, r, dl in active:   # 遅れ（締切の変更）・中止が、そのレースのページに出ているか
            if not (r.get('sched') or r.get('cancelled')) or not (-45 <= mins(dl, now) <= 40):
                continue
            html = src.page(date, v['jcd'], r['rno'])
            if html is None:
                continue
            want = '中止' if r.get('cancelled') else r['deadline']
            if want not in html:
                mism.append((f'{name(v, r)}（{"中止" if r.get("cancelled") else "締切 " + r["deadline"]} がページにない）', key(v, r)))
        if missing or mism:
            return result('delay_cancel', 'ng', len(missing) + len(mism), L['cancel_missing_after'],
                          '・'.join(x for x, _ in missing + mism), [k for _, k in missing + mism])
        notes = [k for k in (run.get('status_ok_near'), run.get('status_ok_rest')) if k is False]
        if notes:
            return result('delay_cancel', 'warn', len(notes), None, '公式トップ（遅れ・中止）を読めなかった回があります')
        return result('delay_cancel', 'ok', 0, L['cancel_missing_after'])
    guard('delay_cancel', c_delay_cancel)

    # 要約帯（ページとデータが合っているか：作り直しの漏れ・キャッシュの鍵の事故を見つける）
    rechecked = [0]

    def c_summary_strip():
        bad, seen = [], 0
        for v, r, dl in active:
            if r.get('result') or not (-5 <= mins(dl, now) <= 30):
                continue
            race = near.get((v['jcd'], r['rno']))
            html = src.page(date, v['jcd'], r['rno'])
            if not race or html is None:
                continue
            seen += 1
            stage, page_stage = strip_stages(race, html)
            if stage and page_stage != stage and getattr(src, 'recheck_wait', 0) and rechecked[0] < getattr(src, 'recheck_max', 0):
                rechecked[0] += 1
                time.sleep(src.recheck_wait)
                race2, html2 = src.race(date, v['jcd'], r['rno']), src.page(date, v['jcd'], r['rno'])
                if race2 and html2 is not None:
                    race, html = race2, html2
                    stage, page_stage = strip_stages(race, html)
            if stage and page_stage != stage:
                bad.append(f'{name(v, r)}（データ {stage}・ページ {page_stage or "要約帯なし"}）')
            if exhibit_shown(race) and not re.search(r'class="ex-value">\d\.\d\d<', html):
                bad.append(f'{name(v, r)}（データに展示あり・ページに展示なし）')
        # 展示は出ているのに、AI予想（要約帯）がまだ展示の前の段階のまま締切3分前を過ぎた（展示の再確認 before_live は表示だけで、
        # 予想は次の回の通常の取得で作り直すため。12/29 は展示から要約帯の「直前」まで中央値5.3分）→ 注意（ログの注記だけ）
        lag = []
        for v, r, dl in active:
            race = near.get((v['jcd'], r['rno']))
            if race and not r.get('result') and 0 <= mins(dl, now) <= 3 and exhibit_shown(race) and (race.get('prediction') or {}).get('stage') not in (None, '直前'):
                lag.append(f'{name(v, r)}（展示あり・要約帯は{race["prediction"]["stage"]}予想のまま）')
        if bad:
            return result('summary_strip', 'ng', len(bad), 0, 'ページが古い：' + '・'.join(bad + lag))
        if lag:
            return result('summary_strip', 'warn', len(lag), 3, '・'.join(lag))
        if not seen:
            return result('summary_strip', 'skip', detail='締切5分後〜30分前のレースなし')
        return result('summary_strip', 'ok', 0, 0, f'{seen}レースのページとデータが一致')
    guard('summary_strip', c_summary_strip)

    # 欠場
    def c_absent():
        bad, n = [], 0
        for (jcd, rno), race in near.items():
            if not race:
                continue
            ab = absent_frames(race)
            if not ab:
                continue
            n += 1
            v = next(x for x in idx['venues'] if x['jcd'] == jcd)
            r = next(x for x in v['races'] if x['rno'] == rno)
            pred = {b.get('frame'): b for b in ((race.get('prediction') or {}).get('boats') or [])}
            if any(pred.get(f, {}).get('p_win') is not None and not pred.get(f, {}).get('absent') for f in ab):
                bad.append(f'{name(v, r)}（欠場の艇に予想の％が残っている）')
            html = src.page(date, jcd, rno)
            if html is not None and html.count('absent-tag') < 1:
                bad.append(f'{name(v, r)}（ページに欠場の印がない）')
        if bad:
            return result('absent', 'ng', len(bad), 0, '・'.join(bad))
        return result('absent', 'ok' if n else 'skip', n, 0, f'欠場のあるレース {n}' if n else '締切まわりに欠場なし')
    guard('absent', c_absent)

    # 公開の間隔（外から見たとき）
    def c_publish():
        fr = src.freshness() or {}
        at = jst(fr.get('updated_at'))
        if not at:
            return result('publish_interval', 'warn', detail='freshness.json が読めない')
        racing = any(-30 <= mins(dl, now) <= 60 and not r.get('result') and not r.get('cancelled') for v, r, dl in active)
        if run:   # 更新の中：この回は今公開するので、間隔は外（update-watchdog・homesv）で見る
            return result('publish_interval', 'skip', detail='更新の中では見ない（外の見張りが見る）')
        if not racing:
            return result('publish_interval', 'skip', mins(now, at), None, '締切まわりのレースなし')
        age = mins(now, at)
        st = 'ng' if age >= L['publish_ng_age'] else 'warn' if age >= L['publish_warn_age'] else 'ok'
        return result('publish_interval', st, age, L['publish_ng_age'], f'最後の公開 {at.strftime("%H:%M")}（{age:.0f}分前）')
    guard('publish_interval', c_publish)

    # ここから下は、更新の中の記録（run）があるときだけ
    def c_run():
        # 速い経路（tools/fast_loop.py・2026-12-30）では、1回の更新の中で取得と公開を繰り返すので、回の起動からではなく
        # 「この公開に載せるデータの取得の開始」から測る
        cycle = run.get('cycle_started')
        started = cycle or run.get('update_started')
        if not started:
            return result('run_duration', 'skip', detail='更新の中だけで見る')
        m = round((now.timestamp() - started) / 60, 1)
        st = 'ng' if m >= L['run_ng'] else 'warn' if m >= L['run_warn'] else 'ok'
        return result('run_duration', st, m, L['run_ng'], (f'速い経路：取得の開始から公開の直前まで {m}分' if cycle
                                                          else f'起動から公開の直前まで {m}分'))
    guard('run_duration', c_run)

    def c_fetch():
        if 'requests' not in run:
            return result('fetch_errors', 'skip', detail='更新の中だけで見る')
        req, err = run.get('requests', 0), run.get('errors', 0)
        near_failed = run.get('near_outcome') == 'failure'
        ratio = err / req if req else 0
        st = 'ng' if (err >= L['fetch_ng'] or (req >= 10 and ratio >= L['fetch_ng_ratio'])) else 'warn' if (err >= L['fetch_warn'] or near_failed) else 'ok'
        d = f'公式への読み {req}回・失敗 {err}回' + ('・先の取得が失敗' if near_failed else '') + ('・時間切れ（残りは次の回）' if run.get('exhausted') else '')
        if run.get('error_kinds'):
            d += '（' + error_text(run['error_kinds'], run.get('error_sample')) + '）'
        return result('fetch_errors', st, err, L['fetch_ng'], d)
    guard('fetch_errors', c_fetch)

    def c_files():
        dep = run.get('deploy')
        if not dep:
            return result('file_count', 'skip', detail='更新の中だけで見る')
        n = dep.get('total', 0)
        st = 'ng' if n >= L['files_ng'] else 'warn' if (n >= L['files_warn'] or dep.get('dropped_leftovers')) else 'ok'
        return result('file_count', st, n, L['files_ng'], f'{n} / 20000（前の生成の残り {dep.get("leftovers", 0)}・送らなかった {dep.get("dropped_leftovers", 0)}）')
    guard('file_count', c_files)

    def c_checkout():
        s = run.get('checkout_seconds')
        if s is None:
            return result('checkout', 'skip', detail='更新の中だけで見る')
        st = 'ng' if s >= L['checkout_ng'] else 'warn' if (s >= L['checkout_warn'] or run.get('checkout_retry')) else 'ok'
        return result('checkout', st, s, L['checkout_ng'], f'{s}秒' + ('（やり直しを使った）' if run.get('checkout_retry') else ''))
    guard('checkout', c_checkout)

    def c_premium():
        pub = run.get('premium_published')
        hm = now.strftime('%H:%M')
        if pub is None:
            return result('premium', 'skip', detail='反映の印を読めない（GitHub の鍵がない・読めない）')
        if pub or hm < L['premium_warn_at']:
            return result('premium', 'ok', pub, None, f'{run.get("premium_day")} 分：' + ('反映ずみ' if pub else 'まだ（9:30 までは待つ）'))
        st = 'ng' if hm >= L['premium_ng_at'] else 'warn'
        return result('premium', st, pub, None, f'{run.get("premium_day")} 分のモーター評価が、まだ会員ページに反映されていません')
    guard('premium', c_premium)

    # 定期の仕事（成績・選手DB・タイトル記録・X の原稿・節間データ ほか）と main のテスト（2026-12-31）
    # 判定は tools/schedule_kick.py の jobs_status（予定から60分で warn・120分で ng、2回続けて失敗で ng、main のテストの失敗で ng）
    def c_jobs():
        items = run.get('jobs')
        if items is None:
            return result('jobs', 'skip', detail='実行の記録を読めない（GitHub の鍵がない・読めない）')
        ng = [x for x in items if x.get('state') == 'ng']
        warn = [x for x in items if x.get('state') == 'warn']
        text = lambda xs: '・'.join(f"{x.get('job')}（{x.get('detail')}）" for x in xs)
        if ng:
            return result('jobs', 'ng', len(ng), None, '定期の仕事：' + text(ng + warn))
        if warn:
            return result('jobs', 'warn', len(warn), None, '定期の仕事：' + text(warn))
        return result('jobs', 'ok', 0, None, f'{len(items)}件とも予定どおり')
    guard('jobs', c_jobs)

    out.sort(key=lambda c: ORDER.index(c['id']))
    worst = 'ng' if any(c['state'] == 'ng' for c in out) else 'warn' if any(c['state'] == 'warn' for c in out) else 'ok'
    # 締切まわり（締切30分後〜60分前）にまだ終わっていないレースがあるか。外の見張りは、これが true の間だけ公開の間隔を見る
    racing = any(-30 <= mins(dl, now) <= 60 and not r.get('result') and not r.get('cancelled') for v, r, dl in active)
    return {'schema': SCHEMA, 'generated_at': now.isoformat(timespec='seconds'), 'date': date, 'mode': 'run' if run else 'outside',
            'racing': racing, 'worst': worst, 'limits': LIMITS, 'checks': out}


def error_text(kinds: dict, sample: dict | None = None) -> str:
    """失敗の種類の短い文。例「HTTP 403×40・DNS×2／例 raceresult HTTP 403 0.3秒 server=AkamaiGHost 本文「Access Denied…」」"""
    top = sorted(kinds.items(), key=lambda kv: -kv[1])[:4]
    out = '・'.join(f'{k}×{n}' for k, n in top)
    if sample:
        h = sample.get('headers') or {}
        bits = [str(sample.get('page', '')), str(sample.get('kind', '')), f"{sample.get('sec', '?')}秒"]
        if h.get('server'):
            bits.append(f"server={h['server']}")
        if sample.get('body'):
            bits.append('本文「' + str(sample['body'])[:60] + '」')
        elif sample.get('msg'):
            bits.append(str(sample['msg'])[:80])
        out += '／例 ' + ' '.join(bits)
    return out


def run_record(env=os.environ, now: datetime | None = None) -> dict:
    """更新の中の記録を集める（無いものは入れない）"""
    rec = {}
    for ph in ('near', 'rest', 'fast'):
        p = MONITOR_DIR / f'run-{ph}.json'
        if p.exists():
            try:
                d = json.loads(p.read_text(encoding='utf-8'))
            except ValueError:
                continue
            rec['requests'] = rec.get('requests', 0) + int(d.get('requests', 0))
            rec['errors'] = rec.get('errors', 0) + int(d.get('errors', 0))
            rec['exhausted'] = rec.get('exhausted', False) or bool(d.get('exhausted'))
            if 'status_ok' in d:
                rec[f'status_ok_{ph}'] = d['status_ok']
            for k, n in (d.get('error_kinds') or {}).items():   # 失敗の種類（HTTP 403・DNS など。2026-12-31）
                rec.setdefault('error_kinds', {})[k] = rec.get('error_kinds', {}).get(k, 0) + int(n)
            if d.get('error_samples') and 'error_sample' not in rec:
                rec['error_sample'] = d['error_samples'][0]
    p = MONITOR_DIR / 'deploy.json'
    if p.exists():
        try:
            rec['deploy'] = json.loads(p.read_text(encoding='utf-8'))
        except ValueError:
            pass
    if env.get('FAST_CYCLE_STARTED', '').isdigit():
        rec['cycle_started'] = int(env['FAST_CYCLE_STARTED'])
    if env.get('UPDATE_STARTED', '').isdigit():
        rec['update_started'] = int(env['UPDATE_STARTED'])
        if env.get('CHECKOUT_DONE', '').isdigit():
            rec['checkout_seconds'] = int(env['CHECKOUT_DONE']) - int(env['UPDATE_STARTED'])
    if env.get('CHECKOUT_RETRY'):
        rec['checkout_retry'] = env['CHECKOUT_RETRY'] == 'failure'
    if env.get('NEAR_OUTCOME'):
        rec['near_outcome'] = env['NEAR_OUTCOME']
    if env.get('GITHUB_TOKEN') and env.get('GITHUB_REPOSITORY'):
        now = now or datetime.now(JST)
        day = (now - timedelta(days=1)).strftime('%Y%m%d')
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from update_chain import api  # noqa: E402
            caches = api(f'/actions/caches?key=premium-published-{day}&ref=refs/heads/main').get('actions_caches') or []
            rec['premium_published'] = any(c.get('key') == f'premium-published-{day}' for c in caches)
            rec['premium_day'] = day
        except Exception:
            pass
        jobs = jobs_record(now)
        if jobs is not None:
            rec['jobs'] = jobs
    return rec


JOBS_CACHE_SEC = 600   # 定期の仕事の判定は10分に1回だけ読み直す（速い経路は1回の更新で8回ほど公開し、そのたびに見張りが動くので）
JOBS_READ_SEC = 15     # 一覧を読む時間の上限（秒）


def jobs_record(now: datetime) -> list | None:
    """定期の仕事の判定（tools/schedule_kick.py の jobs_status）。MONITOR_DIR/jobs.json に10分残す。読めなければ None"""
    path = MONITOR_DIR / 'jobs.json'
    try:
        d = json.loads(path.read_text(encoding='utf-8'))
        if 0 <= time.time() - float(d['at']) < JOBS_CACHE_SEC:
            return d['items']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from update_chain import api  # noqa: E402
        from schedule_kick import jobs_status  # noqa: E402
        started = time.time()

        def runs_of(workflow):
            # 速い経路の見張りは60秒で打ち切られるので、一覧の読みは合わせて15秒まで（残りは「読めません」）
            if time.time() - started > JOBS_READ_SEC:
                raise TimeoutError('jobs-read-budget')
            return api(f'/actions/workflows/{workflow}/runs?per_page=15')['workflow_runs']
        items = jobs_status(now, runs_of)
    except Exception:
        return None
    try:
        MONITOR_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'at': time.time(), 'items': items}, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass
    return items


def annotate(rep: dict) -> list[str]:
    """GitHub Actions のログの注記（warn → ::warning、ng → ::error）。1行目に要約"""
    cnt = {s: sum(1 for c in rep['checks'] if c['state'] == s) for s in ('ok', 'warn', 'ng', 'skip')}
    lines = [f"delay-monitor: {rep['generated_at']} ng {cnt['ng']}・warn {cnt['warn']}・ok {cnt['ok']}・skip {cnt['skip']}"]
    for c in rep['checks']:
        if c['state'] in ('warn', 'ng'):
            kind = 'error' if c['state'] == 'ng' else 'warning'
            msg = re.sub(r'[\r\n]+', ' ', str(c['detail']))[:400]
            lines.append(f"::{kind} title=遅れの見張り：{c['label']}（{'異常' if c['state'] == 'ng' else '注意'}）::{msg}")
    return lines


# 通知の決まり（update-watchdog の src/notify.mjs と同じ。テストは tests/fixtures/delay_notify_cases.json を両方で使う）
CONFIRM_NG_SEC = 60          # ng が1分以上続いたら（2回続けて見たら）その項目は「異常」
CONFIRM_OK_SEC = 30 * 60     # ng でない状態が30分続いたら「戻った」（行ったり来たりで何度も知らせない）
ADD_EVERY_SEC = 30 * 60      # 異常の間に別の項目が異常になったら、前の通知から30分以上あけて「追加」を知らせる
ADD_DAILY_CAP = 4            # 「追加」は1日4通まで（超えたら記録だけ）。「異常」「戻り」は上限なし（30分の戻り待ちで回数はしぼられる）


def step(mem: dict | None, observed: dict, now_ms: int, day: str) -> tuple[dict, dict | None]:
    """observed = {項目: 'ng'|'ok'}。全体の判定（正常／異常）が変わったときだけ通知の中身を返す。
    observed に無い項目（skip＝見る対象のレースが無い・時間外）は ok として扱う（夜になったら戻れるように）。
    見張りの材料そのものが読めないときは、呼ぶ側が step を呼ばない（前の判定のまま）"""
    mem = json.loads(json.dumps(mem or {}))
    checks = mem.setdefault('checks', {})
    for cid in sorted(set(checks) | set(observed)):
        obs = observed.get(cid, 'ok')
        c = checks.setdefault(cid, {'c': 'ok', 'p': None})
        if obs == c['c']:
            c['p'] = None
            continue
        c['p'] = now_ms if c['p'] is None else c['p']
        if now_ms - c['p'] >= (CONFIRM_NG_SEC if obs == 'ng' else CONFIRM_OK_SEC) * 1000:
            c['c'], c['p'] = obs, None
    ng = sorted(cid for cid, c in checks.items() if c['c'] == 'ng')
    was = mem.get('overall', 'ok')
    msg = None
    if was == 'ok' and ng:
        msg = {'kind': 'ng', 'ids': ng}
        mem['reported'], mem['since'] = ng, now_ms
    elif was == 'ng' and not ng:
        msg = {'kind': 'ok', 'ids': mem.get('reported') or [], 'minutes': round((now_ms - (mem.get('since') or now_ms)) / 60000)}
        mem['reported'], mem['since'] = [], None
    elif was == 'ng':
        new = [cid for cid in ng if cid not in (mem.get('reported') or [])]
        if new and now_ms - (mem.get('last') or 0) >= ADD_EVERY_SEC * 1000:
            msg = {'kind': 'add', 'ids': new}
            mem['reported'] = sorted(set(mem.get('reported') or []) | set(new))
    mem['overall'] = 'ng' if ng else 'ok'
    if msg:
        sent = mem.setdefault('sent', {})
        if sent.get('day') != day:
            sent.clear()
            sent.update({'day': day, 'n': 0, 'add': 0, 'suppressed': 0})
        if msg['kind'] == 'add' and sent['add'] >= ADD_DAILY_CAP:
            sent['suppressed'] += 1
            msg['suppressed'] = True
        else:
            sent['n'] += 1
            sent['add'] += msg['kind'] == 'add'
            mem['last'] = now_ms
    return mem, msg


def message_text(msg: dict, checks: list[dict]) -> str:
    by = {c['id']: c for c in checks}
    names = '・'.join(LABELS.get(i, i) for i in msg['ids'])
    if msg['kind'] == 'ok':
        return f'艇ろぐの表示の遅れ：正常に戻りました（{names}。約{msg.get("minutes", 0)}分）'
    head = '艇ろぐの表示の遅れ：異常' if msg['kind'] == 'ng' else '艇ろぐの表示の遅れ：異常の項目が増えました'
    lines = [f'・{LABELS.get(i, i)}：{(by.get(i) or {}).get("detail", "")[:160]}' for i in msg['ids']]
    return head + '\n' + '\n'.join(lines)


def observed_of(rep: dict) -> dict:
    return {c['id']: ('ng' if c['state'] == 'ng' else 'ok') for c in rep['checks'] if c['state'] != 'skip'}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--site', help='生成した site/（更新の中）')
    ap.add_argument('--live', action='store_true', help='公開中の teilog.com を読む（外から）')
    ap.add_argument('--base', default=SITE)
    ap.add_argument('--now', help='JST 時刻（試し用。例 2026-12-30T10:00）')
    ap.add_argument('--out', help='判定を書く JSON（例 dist/monitor.json）')
    ap.add_argument('--annotate', action='store_true', help='GitHub Actions の注記を出す')
    ap.add_argument('--state', help='（外から）前の判定を残すファイル。変わったときだけ1行出す')
    ap.add_argument('--no-official', action='store_true', help='Supabase（公式の展示の時刻）を読まない')
    a = ap.parse_args(argv)
    now = datetime.fromisoformat(a.now).replace(tzinfo=JST) if a.now else datetime.now(JST)
    src = Live(a.base) if a.live else Local(Path(a.site or 'site'))
    try:
        idx = src.index() or {}
        official = None if a.no_official else official_seen(src, idx.get('date') or now.strftime('%Y%m%d'))
        rep = evaluate(src, now, None if a.live else run_record(now=now), official)
    except Exception as e:   # 見張りが落ちても更新は止めない
        print(f'::warning title=遅れの見張りが動きませんでした::{type(e).__name__}: {str(e)[:200]}', flush=True)
        return 0
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    if a.annotate:
        print('\n'.join(annotate(rep)), flush=True)
    if a.state:
        p = Path(a.state)
        prev = json.loads(p.read_text(encoding='utf-8')) if p.exists() else None
        mem, msg = step(prev, observed_of(rep), int(now.timestamp() * 1000), now.strftime('%Y%m%d'))
        p.write_text(json.dumps(mem, ensure_ascii=False), encoding='utf-8')
        line = {'at': rep['generated_at'], 'worst': rep['worst'], 'overall': mem['overall'],
                'ng': [c['id'] for c in rep['checks'] if c['state'] == 'ng'], 'warn': [c['id'] for c in rep['checks'] if c['state'] == 'warn']}
        if msg:
            line['message'] = message_text(msg, rep['checks']) + ('（上限のため送らない）' if msg.get('suppressed') else '')
        print(json.dumps(line, ensure_ascii=False), flush=True)
    if not a.annotate and not a.state:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
