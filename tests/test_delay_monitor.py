"""遅れ・欠落の見張り（tools/delay_monitor.py）。わざと遅らせた・欠けさせたデータで、決めた閾値どおりに検知するか。"""
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tools import delay_monitor as M

JST = M.JST
NOW = datetime(2026, 12, 30, 11, 0, tzinfo=JST)
D = '20261230'


def hm(minutes):
    return (NOW + timedelta(minutes=minutes)).strftime('%H:%M')


def race(rno, dl, exhibit=False, odds_at=None, result=False, stage='直前', absent=(), p_absent=False):
    boats = [{'frame': f, 'exhibit_time': (6.7 if exhibit and f not in absent else None), **({'absent': True} if f in absent else {})} for f in range(1, 7)]
    return {'date': D, 'jcd': '10', 'rno': rno, 'deadline': dl,
            'racelist': {'boats': [{'frame': f, **({'absent': True} if f in absent else {})} for f in range(1, 7)]},
            'before': {'boats': boats, 'exhibition_done': exhibit and not absent},
            'prediction': {'stage': stage, 'boats': [{'frame': f, 'p_win': (0.1 if (f not in absent or p_absent) else None)} for f in range(1, 7)]},
            **({'odds_pre': {'at': odds_at}} if odds_at else {}),
            **({'result': {'finished': True, 'trifecta': '1-2-3'}} if result else {})}


def page(stage='直前', exhibit=True, extra=''):
    return (f'<section class="sumband"><div class="sb-lab">AI本命 <small>{stage}予想</small></div><div class="sb-facts"></div></section>'
            + ('<td class="r num"><span class="ex-value">6.70</span></td>' if exhibit else '<p data-live-ex-wait>展示の取得待ちです</p>') + extra)


def site(tmp_path, races, pages=None, venue_extra=None, index_races=None, freshness=None):
    """races: {rno: race dict}。index は races から作る（result・cancelled・sched を写す）"""
    root = tmp_path / 'site'
    (root / 'data' / 'races' / D).mkdir(parents=True)
    (root / 'race' / D).mkdir(parents=True)
    idx_races = index_races or []
    if not index_races:
        for rno, r in sorted(races.items()):
            s = {'rno': rno, 'deadline': r['deadline'], 'stage': (r.get('prediction') or {}).get('stage', '')}
            if (r.get('result') or {}).get('finished'):
                s['result'] = '1-2-3'
            for k in ('cancelled', 'sched'):
                if r.get(k):
                    s[k] = r[k]
            idx_races.append(s)
    idx = {'date': D, 'updated_at': NOW.strftime('%Y-%m-%dT%H:%M'), 'venues': [{'jcd': '10', 'name': '三国', 'races': idx_races, **(venue_extra or {})}]}
    (root / 'data' / 'index.json').write_text(json.dumps(idx, ensure_ascii=False), encoding='utf-8')
    for rno, r in races.items():
        (root / 'data' / 'races' / D / f'10{rno:02d}.json').write_text(json.dumps(r, ensure_ascii=False), encoding='utf-8')
    for rno, html in (pages or {}).items():
        (root / 'race' / D / f'mikuni-{rno}.html').write_text(html, encoding='utf-8')
    if freshness:
        (root / 'freshness.json').write_text(json.dumps({'updated_at': freshness}), encoding='utf-8')
    return M.Local(root)


def check(rep, cid):
    return next(c for c in rep['checks'] if c['id'] == cid)


def test_exhibition_thresholds(tmp_path):
    # 締切4分前・展示なし → 注意（ログの注記だけ）
    src = site(tmp_path, {1: race(1, hm(4))})
    assert check(M.evaluate(src, NOW), 'exhibition')['state'] == 'warn'
    # 公式（homesv の常駐）は9分前に見ていた → 異常
    rep = M.evaluate(src, NOW, official={f'{D}-10-01': NOW - timedelta(minutes=9)})
    c = check(rep, 'exhibition')
    assert c['state'] == 'ng' and '公式から9分' in c['detail']
    # 公式から7分ならまだ注意
    assert check(M.evaluate(src, NOW, official={f'{D}-10-01': NOW - timedelta(minutes=7)}), 'exhibition')['state'] == 'warn'
    # 展示が出ていれば正常
    assert check(M.evaluate(site(tmp_path / 'b', {1: race(1, hm(4), exhibit=True)}), NOW), 'exhibition')['state'] == 'ok'


def test_exhibition_many_past_deadline_without_official(tmp_path):
    src = site(tmp_path, {1: race(1, hm(-1)), 2: race(2, hm(-3)), 3: race(3, hm(-5))})
    c = check(M.evaluate(src, NOW), 'exhibition')
    assert c['state'] == 'ng' and len(c['keys']) == 3


def test_result_thresholds(tmp_path):
    assert check(M.evaluate(site(tmp_path, {1: race(1, hm(-17), exhibit=True)}), NOW), 'result')['state'] == 'warn'
    assert check(M.evaluate(site(tmp_path / 'b', {1: race(1, hm(-31), exhibit=True)}), NOW), 'result')['state'] == 'ng'
    many = {i: race(i, hm(-21), exhibit=True) for i in range(1, 6)}
    assert check(M.evaluate(site(tmp_path / 'c', many), NOW), 'result')['state'] == 'ng'
    four = {i: race(i, hm(-21), exhibit=True) for i in range(1, 5)}
    assert check(M.evaluate(site(tmp_path / 'd', four), NOW), 'result')['state'] == 'warn'
    done = {1: race(1, hm(-40), exhibit=True, result=True)}
    assert check(M.evaluate(site(tmp_path / 'e', done), NOW), 'result')['state'] == 'ok'


def test_odds_age(tmp_path):
    old = {1: race(1, hm(5), exhibit=True, odds_at=hm(-26)), 2: race(2, hm(8), exhibit=True, odds_at=hm(-27))}
    assert check(M.evaluate(site(tmp_path, old), NOW), 'odds')['state'] == 'ng'
    one = {1: race(1, hm(5), exhibit=True, odds_at=hm(-13))}
    assert check(M.evaluate(site(tmp_path / 'b', one), NOW), 'odds')['state'] == 'warn'
    fresh = {1: race(1, hm(5), exhibit=True, odds_at=hm(-4))}
    assert check(M.evaluate(site(tmp_path / 'c', fresh), NOW), 'odds')['state'] == 'ok'
    missing = {1: race(1, hm(5), exhibit=True), 2: race(2, hm(9), exhibit=True)}
    assert check(M.evaluate(site(tmp_path / 'd', missing), NOW), 'odds')['state'] == 'ng'


def test_delay_cancel(tmp_path):
    # 締切+61分、結果も中止もない → 異常（中止・順延の取りこぼし）
    src = site(tmp_path, {1: race(1, hm(-61), exhibit=True)})
    assert check(M.evaluate(src, NOW), 'delay_cancel')['state'] == 'ng'
    # 締切の変更（遅れ）がページに出ていない → 異常／出ていれば正常
    r = {**race(2, hm(15), exhibit=True), 'sched': hm(5)}
    bad = site(tmp_path / 'b', {2: r}, pages={2: page() + f'<p>締切 {hm(5)}</p>'})
    assert check(M.evaluate(bad, NOW), 'delay_cancel')['state'] == 'ng'
    good = site(tmp_path / 'c', {2: r}, pages={2: page() + f'<p>締切 {hm(15)}</p>'})
    assert check(M.evaluate(good, NOW), 'delay_cancel')['state'] == 'ok'
    # 中止のレースは結果がなくても異常にしない（ページに「中止」があること）
    c = {**race(3, hm(-70)), 'cancelled': '中止'}
    assert check(M.evaluate(site(tmp_path / 'd', {3: c}, pages={3: page() + '中止'}), NOW), 'delay_cancel')['state'] == 'ok'
    # 公式トップが読めなかった回 → 注意
    rep = M.evaluate(site(tmp_path / 'e', {4: race(4, hm(20), exhibit=True)}), NOW, run={'status_ok_near': False})
    assert check(rep, 'delay_cancel')['state'] == 'warn'


def test_summary_strip_page_stale(tmp_path):
    r = race(1, hm(10), exhibit=True)
    assert check(M.evaluate(site(tmp_path, {1: r}, pages={1: page('直前')}), NOW), 'summary_strip')['state'] == 'ok'
    # データは直前・ページは当日のまま（作り直しの漏れ・キャッシュの鍵の事故）→ 異常
    c = check(M.evaluate(site(tmp_path / 'b', {1: r}, pages={1: page('当日')}), NOW), 'summary_strip')
    assert c['state'] == 'ng' and '当日' in c['detail']
    # データに展示があるのにページに無い → 異常
    assert check(M.evaluate(site(tmp_path / 'c', {1: r}, pages={1: page('直前', exhibit=False)}), NOW), 'summary_strip')['state'] == 'ng'


def test_summary_strip_stage_lag_is_warn(tmp_path):
    r = race(1, hm(2), exhibit=True, stage='当日')
    c = check(M.evaluate(site(tmp_path, {1: r}), NOW), 'summary_strip')
    assert c['state'] == 'warn' and '当日予想のまま' in c['detail']


def test_absent(tmp_path):
    r = race(1, hm(10), exhibit=True, absent=(3,))
    ok = site(tmp_path, {1: r}, pages={1: page() + '<span class="pill absent-tag">欠場</span>'})
    assert check(M.evaluate(ok, NOW), 'absent')['state'] == 'ok'
    no_tag = site(tmp_path / 'b', {1: r}, pages={1: page()})
    assert check(M.evaluate(no_tag, NOW), 'absent')['state'] == 'ng'
    p = race(1, hm(10), exhibit=True, absent=(3,), p_absent=True)
    left = site(tmp_path / 'c', {1: p}, pages={1: page() + 'absent-tag'})
    assert '予想の％' in check(M.evaluate(left, NOW), 'absent')['detail']


def test_publish_interval_outside_only(tmp_path):
    src = site(tmp_path, {1: race(1, hm(10))}, freshness=(NOW - timedelta(minutes=21)).strftime('%Y-%m-%dT%H:%M'))
    assert check(M.evaluate(src, NOW), 'publish_interval')['state'] == 'ng'
    assert check(M.evaluate(src, NOW - timedelta(minutes=8)), 'publish_interval')['state'] == 'warn'
    assert check(M.evaluate(src, NOW, run={'requests': 1}), 'publish_interval')['state'] == 'skip'


def test_run_checks(tmp_path, monkeypatch):
    mon = tmp_path / 'mon'
    mon.mkdir()
    monkeypatch.setattr(M, 'MONITOR_DIR', mon)
    (mon / 'run-near.json').write_text(json.dumps({'requests': 40, 'errors': 2, 'exhausted': False, 'status_ok': True}))
    (mon / 'run-rest.json').write_text(json.dumps({'requests': 60, 'errors': 9, 'exhausted': True}))
    (mon / 'deploy.json').write_text(json.dumps({'total': 19600, 'leftovers': 0, 'dropped_leftovers': 0}))
    started = int(NOW.timestamp()) - 13 * 60
    env = {'UPDATE_STARTED': str(started), 'CHECKOUT_DONE': str(started + 250), 'CHECKOUT_RETRY': 'failure', 'NEAR_OUTCOME': 'success'}
    run = M.run_record(env, NOW)
    assert run['requests'] == 100 and run['errors'] == 11 and run['checkout_seconds'] == 250 and run['checkout_retry'] is True
    rep = M.evaluate(site(tmp_path, {1: race(1, hm(30))}), NOW, run=run)
    assert check(rep, 'fetch_errors')['state'] == 'ng'
    assert check(rep, 'file_count')['state'] == 'ng'
    assert check(rep, 'checkout')['state'] == 'ng'
    assert check(rep, 'run_duration')['state'] == 'warn'
    calm = M.evaluate(site(tmp_path / 'b', {1: race(1, hm(30))}), NOW,
                      run={'requests': 80, 'errors': 0, 'deploy': {'total': 12000}, 'checkout_seconds': 41, 'update_started': int(NOW.timestamp()) - 300})
    assert all(check(calm, c)['state'] == 'ok' for c in ('fetch_errors', 'file_count', 'checkout', 'run_duration'))


@pytest.mark.parametrize('at,pub,want', [('09:00', False, 'ok'), ('10:00', True, 'ok'), ('10:00', False, 'warn'), ('11:00', False, 'warn'), ('12:30', False, 'ng'), ('12:30', True, 'ok')])
def test_premium_freshness(tmp_path, at, pub, want):
    now = datetime(2026, 12, 30, int(at[:2]), int(at[3:]), tzinfo=JST)
    rep = M.evaluate(site(tmp_path, {}), now, run={'premium_published': pub, 'premium_day': '20261229'})
    assert check(rep, 'premium')['state'] == want


def test_annotations_and_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(M, 'MONITOR_DIR', tmp_path / 'none')
    src = site(tmp_path, {1: race(1, hm(-31), exhibit=True), 2: race(2, hm(4))})
    lines = M.annotate(M.evaluate(src, NOW))
    assert lines[0].startswith('delay-monitor:')
    assert any(l.startswith('::error title=遅れの見張り：結果（異常）::') for l in lines)
    assert any(l.startswith('::warning title=遅れの見張り：展示（注意）::') for l in lines)
    out = tmp_path / 'dist' / 'monitor.json'
    monkeypatch.setenv('GITHUB_TOKEN', 'never-print-this')
    monkeypatch.delenv('GITHUB_REPOSITORY', raising=False)
    assert M.main(['--site', str(tmp_path / 'site'), '--out', str(out), '--annotate', '--now', NOW.strftime('%Y-%m-%dT%H:%M'), '--no-official']) == 0
    rep = json.loads(out.read_text(encoding='utf-8'))
    assert rep['schema'] == 1 and rep['racing'] is True and {c['id'] for c in rep['checks']} == set(M.LABELS)
    text = out.read_text(encoding='utf-8') + capsys.readouterr().out
    assert 'never-print-this' not in text


def test_broken_data_never_raises(tmp_path):
    r = race(1, hm(5), exhibit=True, odds_at='bad')
    r['prediction'] = None
    src = site(tmp_path, {1: r}, pages={1: '<html>'})
    rep = M.evaluate(src, NOW)
    assert {c['id'] for c in rep['checks']} == set(M.LABELS)
    assert M.main(['--site', str(tmp_path / 'nothing'), '--annotate', '--no-official']) == 0


def test_notification_rule_matches_watchdog_cases():
    """通知の決まり：update-watchdog/src/delay.mjs と同じ場面（delay-cases.json）で同じ結果"""
    cases = json.loads((Path(__file__).resolve().parent.parent / 'update-watchdog' / 'delay-cases.json').read_text(encoding='utf-8'))['cases']
    assert len(cases) >= 6
    for c in cases:
        mem, out = None, []
        for e in c['events']:
            mem, msg = M.step(mem, e['obs'], e['t'] * 60000, 'd1')
            if msg:
                out.append({'t': e['t'], 'kind': msg['kind'], 'ids': msg['ids'], **({'suppressed': True} if msg.get('suppressed') else {})})
        assert out == c['expect'], c['name']


def test_state_file_logs_only_on_change(tmp_path, capsys, monkeypatch):
    src_dir = tmp_path
    site(src_dir, {1: race(1, hm(-31), exhibit=True)})
    state = tmp_path / 'state.json'
    args = ['--site', str(tmp_path / 'site'), '--state', str(state), '--no-official']
    lines = []
    for m in (0, 1, 2):
        M.main(args + ['--now', (NOW + timedelta(minutes=m)).strftime('%Y-%m-%dT%H:%M')])
        lines.append(json.loads(capsys.readouterr().out.strip().splitlines()[-1]))
    assert 'message' not in lines[0] and '異常' in lines[1]['message'] and 'message' not in lines[2]


def test_summary_strip_rechecks_once_from_outside(tmp_path):
    """外から読むときは、食い違ったら数秒おいて1回だけ読み直す（公開の切り替わり・Cloudflare の前の版。12/31 の ng 4回）"""
    r = race(1, hm(10), exhibit=True)
    base = site(tmp_path, {1: r}, pages={1: page('直前')})

    class Flip(M.Local):
        recheck_wait, recheck_max = 0.001, 3

        def __init__(self, site_dir, stale_reads):
            super().__init__(site_dir)
            self.stale_reads, self.reads = stale_reads, 0

        def race(self, d, jcd, rno):
            data = super().race(d, jcd, rno)
            self.reads += 1
            if data and self.reads <= self.stale_reads:                      # 最初の読みは、切り替わる前の古いデータ
                data = dict(data, prediction=dict(data['prediction'], stage='事前'))
            return data
    once = Flip(base.site, stale_reads=1)
    assert check(M.evaluate(once, NOW), 'summary_strip')['state'] == 'ok'   # 読み直したら一致
    always = Flip(base.site, stale_reads=99)
    c = check(M.evaluate(always, NOW), 'summary_strip')
    assert c['state'] == 'ng' and 'データ 事前・ページ 直前' in c['detail']     # 読み直しても違う → 異常
    assert M.Local.recheck_wait == 0 and M.Live.recheck_wait == 5            # 更新の中（同じファイル）は読み直さない


def table_race(rno, dl, order=True, start=True, cancelled=False):
    r = race(rno, dl, exhibit=True, result=True)
    r['result'].update({'order': [{'place': '1', 'frame': 1}] if order else [], 'start': [{'course': 1, 'st': 0.1}] if start else []})
    if cancelled:
        r['result']['cancelled'] = True
    return r


def test_result_table_empty_is_caught(tmp_path):
    """わざと壊す：払戻金は出たのに着順・ST が空（12/30 昼〜12/31 の本番で、終わったレースの多くがこうだった）"""
    ok = check(M.evaluate(site(tmp_path / 'a', {1: table_race(1, hm(-50)), 2: table_race(2, hm(-30))}), NOW), 'result_table')
    assert ok['state'] == 'ok' and '2レース' in ok['detail']
    c = check(M.evaluate(site(tmp_path / 'b', {1: table_race(1, hm(-30), order=False)}), NOW), 'result_table')
    assert c['state'] == 'warn' and '三国1R（締切+30分）' in c['detail']                 # 締切+25分〜：注意
    c = check(M.evaluate(site(tmp_path / 'c', {1: table_race(1, hm(-50), start=False)}), NOW), 'result_table')
    assert c['state'] == 'ng' and c['keys'] == [f'{D}-10-01']                         # 締切+45分：1レースでも異常
    assert check(M.evaluate(site(tmp_path / 'd', {1: table_race(1, hm(-20), order=False)}), NOW), 'result_table')['state'] == 'skip'   # まだ早い
    assert check(M.evaluate(site(tmp_path / 'e', {1: table_race(1, hm(-200), order=False)}), NOW), 'result_table')['state'] == 'skip'  # 3時間より前は見ない
    assert check(M.evaluate(site(tmp_path / 'f', {1: table_race(1, hm(-60), order=False, cancelled=True)}), NOW), 'result_table')['state'] == 'skip'


def test_result_table_from_outside_reads_only_a_few_races(tmp_path):
    races = {n: table_race(n, hm(-50 - n), order=False) for n in range(1, 11)}
    base = site(tmp_path, races)

    class Few(M.Local):
        extra_reads = 3
    c = check(M.evaluate(Few(base.site), NOW), 'result_table')
    assert c['state'] == 'ng' and c['value'] == 3                                     # 外からは新しい3レースだけ読む
    assert M.Live.extra_reads == 6 and M.Local.extra_reads >= 1000
def test_live_feed_stopped_is_caught(tmp_path):
    """わざと止める：展示の出たレースが3つあるのに、homesv の送り手の記録がどれにもない"""
    races = {n: race(n, hm(5 + n), exhibit=True) for n in (1, 2, 3)}
    src = site(tmp_path, races)
    keys = [f'{D}-10-{n:02d}' for n in (1, 2, 3)]
    assert check(M.evaluate(src, NOW, official={}), 'live_feed')['state'] == 'ng'
    assert check(M.evaluate(src, NOW, official={keys[0]: NOW}), 'live_feed')['state'] == 'warn'
    assert check(M.evaluate(src, NOW, official={k: NOW for k in keys}), 'live_feed')['state'] == 'ok'
    assert check(M.evaluate(src, NOW, official=None), 'live_feed')['state'] == 'skip'         # 読めないときは決めない
    two = site(tmp_path / 'b', {n: race(n, hm(5 + n), exhibit=True) for n in (1, 2)})
    assert check(M.evaluate(two, NOW, official={}), 'live_feed')['state'] == 'skip'          # 2レースでは決めない
