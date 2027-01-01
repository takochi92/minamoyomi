"""天候などによる締切の遅れ・中止（2026-12-28 オーナー指摘「雨風で遅延・中止になっても通知がない」）。

- 公式トップ（race/index）の各場の行：「8R以降 発売中」などの状態・次のレース番号・その締切予定時刻
- 直前情報の「締切予定時刻」の表（before.deadlines）は取るたびにその場の全レースぶん入る → 追加の取得なしで遅れが分かる
"""
import json
from datetime import datetime
from pathlib import Path

from scraper import race_status as RS
from scraper import run

JST = run.JST


def _row(jcd, status, nxt, tm):
    # 公式トップの1場ぶん（2026-12-28 の本物の並びをまねた最小の形）
    return (f'<tbody><tr><td class="is-arrow1"><img alt="場"></td><td>{status}</td><td>{nxt}</td><td><a href="/owpc/VoteConfirm.xhtml">投票</a></td>'
            f'<td class="is-ippan"></td><td class="is-alignL"><a href="/owpc/pc/race/raceindex?jcd={jcd}&hd=20261228">タイトル</a></td>'
            f'<td>12/27-12/31 ２日目</td><td><a href="/owpc/pc/race/racelist?rno=1&jcd={jcd}&hd=20261228">出走表</a></td><td>{tm}</td></tr></tbody>')


def _index_html(*rows):
    return '<html><body><div class="table1"><table>' + ''.join(rows) + '</table></div></body></html>'


def test_parse_index_status_reads_status_next_race_and_deadline():
    st = RS.parse_index_status(_index_html(_row('03', '4R以降 発売中', '4R', '12:21'), _row('15', '9R以降 中止', '9R', '19:14'),
                                           _row('24', '中止順延', '', '')))
    assert st['03'] == {'text': '4R以降 発売中', 'from': 4, 'stopped': False, 'label': '', 'next_rno': 4, 'next_deadline': '12:21'}
    assert st['15']['stopped'] and st['15']['label'] == '中止' and st['15']['from'] == 9
    assert st['24']['stopped'] and st['24']['from'] is None   # 1日まるごと
    assert st['24']['label'] == '中止'   # 「中止順延」は中止として出す（中止が先）


def _write(day, jcd, rno, **kw):
    p = day / f'{jcd}{rno:02d}.json'
    race = {'date': '20261228', 'jcd': jcd, 'rno': rno, 'deadline': kw.pop('deadline'), **kw}
    p.write_text(json.dumps(race, ensure_ascii=False), encoding='utf-8')
    return p


def _venue(jcd, name, races):
    return {'jcd': jcd, 'name': name, 'races': [dict(rno=n, deadline=t, **x) for n, t, x in races]}


def test_apply_takes_the_newest_official_deadline_and_keeps_the_schedule(tmp_path):
    day = tmp_path / 'races' / '20261228'
    day.mkdir(parents=True)
    sched = {'1': '15:21', '2': '15:48', '9': '19:09', '10': '19:40'}
    # 出走表（夜中に取った予定）と、19:06 に取った直前情報（9R 以降が遅れた表）
    _write(day, '15', 1, deadline='15:21', racelist={'deadlines': sched}, research_fetched_at={'racelist': '2026-12-28T00:10:00+09:00'})
    _write(day, '15', 9, deadline='19:09', racelist={'deadlines': sched}, research_fetched_at={'racelist': '2026-12-28T00:11:00+09:00', 'before': '2026-12-28T19:06:00+09:00'},
           before={'deadlines': {'1': '15:21', '2': '15:48', '9': '19:14', '10': '19:47'}})
    _write(day, '15', 10, deadline='19:40')
    idx = {'date': '20261228', 'venues': [_venue('15', '丸亀', [(1, '15:21', {'result': '1-2-3'}), (9, '19:09', {}), (10, '19:40', {})])]}
    # 公式トップ（19:08 に読んだ）：次は 9R、締切 19:15（直前情報より新しい）
    st = {'15': {'text': '9R以降 発売中', 'from': 9, 'stopped': False, 'label': '', 'next_rno': 9, 'next_deadline': '19:15'}}
    changed = RS.apply(idx, day, st, datetime(2026, 12, 28, 19, 8, tzinfo=JST))
    races = {r['rno']: r for r in idx['venues'][0]['races']}
    assert races[9]['deadline'] == '19:15' and races[9]['sched'] == '19:09'   # 公式トップの値がいちばん新しい
    assert races[10]['deadline'] == '19:47' and races[10]['sched'] == '19:40'   # 直前情報の表から
    assert 'sched' not in races[1]
    assert set(changed) == {('15', 9), ('15', 10)}
    f9 = json.loads((day / '1509.json').read_text(encoding='utf-8'))
    assert f9['deadline'] == '19:15' and f9['deadline_sched'] == '19:09'   # レースのファイルにも入る（ページの締切の表示・数え方）
    assert RS.delay_min(races[9]) == 6
    # もう一度当てても変わらない
    assert RS.apply(idx, day, st, datetime(2026, 12, 28, 19, 9, tzinfo=JST)) == []


def test_apply_stops_later_races_and_keeps_it_when_the_index_cannot_be_read(tmp_path):
    day = tmp_path / 'races' / '20261228'
    day.mkdir(parents=True)
    for n, t in ((4, '16:55'), (5, '17:22'), (6, '17:51')):
        _write(day, '24', n, deadline=t)
    idx = {'date': '20261228', 'venues': [_venue('24', '大村', [(4, '16:55', {'result': '1-2-3'}), (5, '17:22', {}), (6, '17:51', {})])]}
    st = {'24': {'text': '5R以降 中止', 'from': 5, 'stopped': True, 'label': '中止', 'next_rno': 5, 'next_deadline': ''}}
    RS.apply(idx, day, st, datetime(2026, 12, 28, 17, 10, tzinfo=JST))
    v = idx['venues'][0]
    assert v['stop']['from'] == 5 and v['stop']['label'] == '中止'
    races = {r['rno']: r for r in v['races']}
    assert 'cancelled' not in races[4] and races[5]['cancelled'] == '中止' and races[6]['cancelled'] == '中止'
    assert json.loads((day / '2406.json').read_text(encoding='utf-8'))['stopped'] == '中止'
    # 公式トップが読めなかった回（None）は、中止のまま
    RS.apply(idx, day, None, datetime(2026, 12, 28, 17, 20, tzinfo=JST))
    assert idx['venues'][0]['stop']['from'] == 5 and races[6]['cancelled'] == '中止'
    # 帯：その場の「5R以降 中止」
    a = RS.alerts(idx, datetime(2026, 12, 28, 17, 20, tzinfo=JST))
    assert a == [{'jcd': '24', 'name': '大村', 'kind': '中止', 'text': '5R以降 中止'}]


def test_alerts_show_only_delays_of_5_minutes_or_more_before_the_deadline():
    idx = {'venues': [_venue('03', '江戸川', [(4, '12:21', {'sched': '12:17'}), (5, '12:48', {'sched': '12:43'})]),
                      _venue('04', '平和島', [(4, '12:14', {'sched': '12:13'})])]}
    a = RS.alerts(idx, datetime(2026, 12, 28, 12, 0, tzinfo=JST))
    assert [x['jcd'] for x in a] == ['03']   # 平和島の1分はふだんの変更なので帯に出さない
    assert a[0]['kind'] == '遅延' and a[0]['rno'] == 5 and '予定 12:43・5分遅れ' in a[0]['text']
    assert RS.alerts(idx, datetime(2026, 12, 28, 12, 50, tzinfo=JST)) == []   # 締切を過ぎたら出さない


def test_summarize_carries_cancel_and_schedule():
    race = {'rno': 9, 'deadline': '19:15', 'deadline_sched': '19:09', 'result': {'finished': False, 'cancelled': True}}
    s = run.summarize(race)
    assert s['cancelled'] == '中止' and s['sched'] == '19:09'
    assert 'cancelled' not in run.summarize({'rno': 1, 'deadline': '10:00'})


def test_refresh_status_reads_the_official_index_once(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    day = tmp_path / 'races' / '20261228'
    day.mkdir(parents=True)
    _write(day, '03', 4, deadline='12:17')

    class F:
        count = 0
        exhausted = False

        def index(self, hd):
            self.count += 1
            return _index_html(_row('03', '4R以降 発売中', '4R', '12:21'))
    f = F()
    idx = {'date': '20261228', 'venues': [_venue('03', '江戸川', [(4, '12:17', {})])]}
    assert run.refresh_status(f, '20261228', idx, datetime(2026, 12, 28, 12, 0, tzinfo=JST)) == [('03', 4)]
    assert f.count == 1 and idx['venues'][0]['races'][0]['deadline'] == '12:21'


def test_fast_lap_reads_the_status_before_the_budget_runs_out(tmp_path, monkeypatch):
    # 2027-01-01 三国「4R以降中止順延」：速い経路の周は時間の上限まで読むので、周の終わりでは公式トップを読めず、中止が出なかった
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_tenji_speed import CountingFetcher, go

    class Lap(CountingFetcher):
        def index(self, hd):
            self.calls.append(('index', '', 0))
            return _index_html(_row('01', '2R以降 中止', '2R', '15:47'))

        def beforeinfo(self, jcd, rno, hd):
            self.exhausted = True          # この周の時間を使い切る
            return super().beforeinfo(jcd, rno, hd)
    go(monkeypatch, tmp_path, CountingFetcher(), '2026-09-25T13:30')      # 朝：出走表と事前予想
    lap = Lap()
    go(monkeypatch, tmp_path, lap, '2026-09-25T15:00', '--phase', 'fast', '--budget', '60')
    assert lap.calls[0] == ('index', '', 0) and lap.exhausted             # 周の最初に1回だけ読む
    assert sum(c[0] == 'index' for c in lap.calls) == 1
    idx = json.loads((tmp_path / 'data' / 'index.json').read_text(encoding='utf-8'))
    v = next(x for x in idx['venues'] if x['jcd'] == '01')
    assert v['stop']['from'] == 2 and v['stop']['label'] == '中止'
    races = {r['rno']: r for r in v['races']}
    assert 'cancelled' not in races[1] and races[2]['cancelled'] == '中止' and races[12]['cancelled'] == '中止'


def test_pages_show_the_banner(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_sitegen as T
    from scraper import sitegen
    s, files = T._site(tmp_path)   # 桐生12R（締切 20:35、作るのは 20:00）
    idx = json.loads((tmp_path / 'data' / 'index.json').read_text(encoding='utf-8'))
    race = json.loads((tmp_path / 'data' / 'races' / '20260925' / '0112.json').read_text(encoding='utf-8'))
    # 遅れ：予定 20:35 → 20:45
    race.update(deadline='20:45', deadline_sched='20:35')
    idx['venues'][0]['races'][0].update(deadline='20:45', sched='20:35')
    (tmp_path / 'data' / 'races' / '20260925' / '0112.json').write_text(json.dumps(race, ensure_ascii=False), encoding='utf-8')
    (tmp_path / 'data' / 'index.json').write_text(json.dumps(idx, ensure_ascii=False), encoding='utf-8')
    files = sitegen.Site(datetime(2026, 9, 25, 20, 0, tzinfo=sitegen.JST)).build()
    top, venue, rp = files['index.html'], files['venue/kiryu.html'], files['race/20260925/kiryu-12.html']
    assert 'class="race-alert"' in top and '桐生' in top.split('class="race-alert"')[1][:400] and '10分遅れ' in top
    assert 'class="race-alert"' in venue and '12R 締切 20:45（予定 20:35・10分遅れ）' in venue
    assert '締切が遅れています' in rp and '締切 20:45（予定 20:35）' in rp and 'data-dl="20260925 20:45"' in rp
    soon = top.split('data-tap="soon"')[1].split('</section>')[0]
    assert '桐生 12R' in soon and '20:45' in soon and '>遅延</small>' in soon   # まもなく締切は新しい締切で、遅延の印つき
    # 中止：レースページに大きく、場の一覧は「中止」、まもなく締切からは外す
    race['stopped'] = '中止'
    idx['venues'][0]['races'][0]['cancelled'] = '中止'
    idx['venues'][0]['stop'] = {'from': 12, 'label': '中止', 'text': '12R以降 中止', 'at': '19:50'}
    (tmp_path / 'data' / 'races' / '20260925' / '0112.json').write_text(json.dumps(race, ensure_ascii=False), encoding='utf-8')
    (tmp_path / 'data' / 'index.json').write_text(json.dumps(idx, ensure_ascii=False), encoding='utf-8')
    files = sitegen.Site(datetime(2026, 9, 25, 20, 0, tzinfo=sitegen.JST)).build()
    top, venue, rp = files['index.html'], files['venue/kiryu.html'], files['race/20260925/kiryu-12.html']
    assert 'このレースは中止です' in rp
    assert '12R以降 中止' in top and '<span class="pill ra-pill">中止</span>' in venue
    assert 'data-tap="soon"' not in top   # 中止のレースは「まもなく締切」に出さない（このテストの日はこの1レースだけ）
