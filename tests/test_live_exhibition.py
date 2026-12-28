"""展示の速報（2026-12-25）：homesv の常駐（tools/live_exhibition_poller.py）と、ページの差し込み口（sitegen）。
速報は表示だけ。静的の取得・予想・買い目・バフは変えない。静的に展示があるページ・過去・結果後のページには何も足さない。"""
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import fixtures as fx  # noqa: E402
import live_exhibition_poller as L  # noqa: E402
from scraper import parse, predict as P, run, sitegen  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
JST = L.JST
INDEX = {'date': '20261225', 'venues': [
    {'jcd': '09', 'name': '津', 'cancelled': False, 'races': [
        {'rno': 5, 'deadline': '12:27', 'result': '1-2-3'},            # 終わったレースは読まない
        {'rno': 6, 'deadline': '13:00'}, {'rno': 7, 'deadline': '13:30'}]},
    {'jcd': '17', 'name': '宮島', 'cancelled': True, 'races': [{'rno': 1, 'deadline': '13:00'}]},   # 中止の場は読まない
    {'jcd': '08', 'name': '常滑', 'cancelled': False, 'races': [{'rno': 6, 'deadline': '13:10'}, {'rno': 7, 'deadline': 'x'}]}]}


def at(hm, s=0):
    return datetime.strptime('20261225' + hm, '%Y%m%d%H:%M').replace(tzinfo=JST) + timedelta(seconds=s)


def test_schedule_keeps_only_open_races_of_the_day():
    races = L.schedule(INDEX)
    assert [r['key'] for r in races] == ['20261225-09-06', '20261225-08-06', '20261225-09-07']
    assert races[0]['deadline'] == at('13:00')
    assert L.schedule({'date': 'x'}) == [] and L.schedule({}) == []
    race = races[0]
    assert not L.in_window(race, at('12:34')) and L.in_window(race, at('12:35'))   # 締切25分前から
    assert L.in_window(race, at('13:02')) and not L.in_window(race, at('13:02', 1))   # 締切2分後まで


def test_payload_sends_only_numbers_and_waits_until_official_has_times():
    race = L.schedule(INDEX)[0]
    pending = parse.parse_beforeinfo(fx.beforeinfo_html(exhibited=False))
    assert L.payload(race, pending, at('12:40')) is None and not L.complete(pending)
    bi = parse.parse_beforeinfo(fx.beforeinfo_html())
    body = L.payload(race, bi, at('12:45', 7))
    assert body['race_key'] == '20261225-09-06' and body['official_seen_at'] == '2026-12-25T12:45:07+09:00'
    assert [b['frame'] for b in body['boats']] == [1, 2, 3, 4, 5, 6]
    assert set(body['boats'][0]) == {'frame', 'exhibit_time', 'tilt'}                 # 名前・体重・部品は送らない
    assert len(body['start_exhibition']) == 6 and set(body['start_exhibition'][0]) == {'course', 'frame', 'st', 'flag'}
    assert body['weather']['as_of'] and 'wind_dir' not in body['weather']
    assert 'name' not in json.dumps(body, ensure_ascii=False) and L.complete(bi)
    bi['boats'][5]['absent'] = True; bi['boats'][5]['exhibit_time'] = None              # 欠場の艇は待たない
    bi['start_exhibition'] = bi['start_exhibition'][:5]
    assert L.complete(bi)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def make(exhibited_from, post_status=204):
    """exhibited_from より後に読むと展示が出ている公式。読んだ回数・送った中身を記録する"""
    log = {'reads': [], 'posts': [], 'index': 0, 'sleeps': []}
    clock = Clock(at('12:30'))

    def get(url, params):
        if url == L.INDEX_URL:
            log['index'] += 1
            return json.dumps(INDEX)
        log['reads'].append((params['jcd'], params['rno'], clock()))
        return fx.beforeinfo_html(exhibited=clock() >= exhibited_from)

    def post(body):
        log['posts'].append(body)
        return post_status if not callable(post_status) else post_status()
    p = L.Poller(get, post, clock=clock, sleep=lambda s: log['sleeps'].append(s), log=lambda *_: None)
    return p, clock, log


def run_until(p, clock, end, step=1):
    while clock.t < end:
        p.tick()
        clock.t += timedelta(seconds=step)


def test_poller_reads_close_races_every_20s_and_stops_once_sent():
    p, clock, log = make(exhibited_from=at('12:45'))
    run_until(p, clock, at('12:50'))
    tsu6 = [t for j, r, t in log['reads'] if (j, r) == ('09', 6)]
    assert tsu6[0] == at('12:35')                                                     # 締切25分前から
    assert all((b - a).total_seconds() >= 20 for a, b in zip(tsu6, tsu6[1:]))         # 20秒より詰めて読まない
    assert tsu6[-1] < at('12:45', 21)                                                  # 出たら、もう読まない
    assert [b['race_key'] for b in log['posts']] == ['20261225-09-06', '20261225-08-06']   # 1レース1回だけ送る
    assert not [1 for j, r, t in log['reads'] if (j, r) == ('09', 7)]                  # 7R（13:30）はまだ窓の外
    assert not [1 for j, r, t in log['reads'] if j == '17']                            # 中止の場
    assert log['index'] == 4                                                           # 予定は5分おき（12:30・35・40・45）
    assert all(s == L.REQUEST_GAP for s in log['sleeps'])                              # 公式への読みは間を空ける


def test_poller_keeps_trying_when_sending_fails_and_gives_up_after_deadline():
    calls = {'n': 0}

    def flaky():
        calls['n'] += 1
        return 503 if calls['n'] <= 2 else 204
    p, clock, log = make(exhibited_from=at('12:45'), post_status=flaky)
    run_until(p, clock, at('12:47'))
    sent = [b for b in log['posts'] if b['race_key'] == '20261225-09-06']
    assert len(sent) >= 2 and p.state['20261225-09-06']['done']                       # 失敗したら次の読みで送り直す
    p2, clock2, log2 = make(exhibited_from=at('23:00'))                                # 締切までに出ない
    run_until(p2, clock2, at('13:05'))
    assert p2.state['20261225-09-06']['done'] and not log2['posts']
    assert max(t for j, r, t in log2['reads'] if (j, r) == ('09', 6)) <= at('13:02')


def test_poller_survives_errors():
    p, clock, log = make(exhibited_from=at('12:45'))
    p.get = lambda url, params: (_ for _ in ()).throw(OSError('offline'))
    run_until(p, clock, at('12:31'))
    assert p.races == [] and p.stats['errors'] >= 1                                   # 予定が読めなくても止まらない


def _pending_site(tmp_path, d='20260925', finished=False, exhibited=False, before=True):
    rl = parse.parse_racelist(fx.racelist_html())
    bi = parse.parse_beforeinfo(fx.beforeinfo_html(exhibited=exhibited))
    race = {"date": d, "jcd": "01", "venue": "桐生", "rno": 12, "deadline": "20:35", "race_name": rl["race_name"],
            "racelist": {"boats": rl["boats"]}, "before": bi if before else {}, "prediction": P.predict("01", {"boats": rl["boats"]}, bi if exhibited else None)}
    if finished:
        race["result"] = parse.parse_result(fx.RESULT)
        assert race["result"].get("finished")
    data = tmp_path / "data"
    (data / "races" / d).mkdir(parents=True)
    (data / "races" / d / "0112.json").write_text(json.dumps(race, ensure_ascii=False), encoding="utf-8")
    idx = {"date": "20260925", "updated_at": "2026-09-25T20:00", "venues": [
        {"jcd": "01", "name": "桐生", "title": "t", "grade": "一般", "timezone": "", "day": "", "races": [run.summarize(race)]}]}
    (data / "index.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    sitegen.OUT, sitegen.DATA = tmp_path, data
    s = sitegen.Site(datetime(2026, 9, 25, 20, 0, tzinfo=sitegen.JST))
    s.build_cache, s.output_root, s._streamed, s.race_roster = None, sitegen.OUT, set(), {}
    s.day_races = {d: [race]}
    return s, race


def test_race_page_waits_for_live_exhibition_only_when_static_has_none(tmp_path):
    s, race = _pending_site(tmp_path)
    assert s.live_ex_on('20260925', race)
    s.race_page('20260925', '01', race)
    page = s.files['race/20260925/kiryu-12.html']
    meta = json.loads(re.search(r'window\.__RACE__=(\{.*?\});</script>', page).group(1))
    assert meta['live_ex'] is True and 'live-exhibition.js?v=' in page
    tenji = page[page.index('data-p="tenji"'):page.index('data-p="odds"')]
    assert '<p id="live-ex-status" class="ex-data-status" hidden></p>' in tenji           # 届くまでは見えない
    assert '展示の取得待ち' not in tenji                                                   # 直前情報は読めている（展示タイムだけ未掲載）
    slot = re.search(r'<div id="live-ex-slit" data-boats-root="([^"]+)" data-st-link="([^"]+)" hidden></div>', tenji)
    assert slot and slot.group(1) == '../../img/' and slot.group(2) == '/race/20260925/kiryu-12-st'
    assert 'img/slit-boat-6.svg' in s.bins                                               # 速報の図が使う艇の絵
    assert 'td class="r num " data-label="展示タイム"' in tenji                            # 埋める先の表（静的では「-」）
    for k in ('as_of', 'wind_speed', 'wave_cm', 'weather', 'air_temp', 'water_temp'):
        assert f'data-wx="{k}"' in page
    assert 'class="panel slit"' not in tenji                                             # 静的の図はまだ無い


def test_waiting_note_is_hidden_by_live_exhibition_when_nothing_was_read_yet(tmp_path):
    s, race = _pending_site(tmp_path, before=False)
    s.race_page('20260925', '01', race)
    page = s.files['race/20260925/kiryu-12.html']
    assert re.search(r'<div data-live-ex-wait><details class="more"><summary>くわしく</summary><p>展示の取得待ちです', page)


def test_no_live_hook_for_exhibited_finished_or_past_races(tmp_path):
    for i, kw in enumerate(({'exhibited': True}, {'finished': True}, {'d': '20260924'})):
        s, race = _pending_site(tmp_path / str(i), **kw)
        assert not s.live_ex_on(race['date'], race)
        s.race_page(race['date'], '01', race)
        page = s.files[f'race/{race["date"]}/kiryu-12.html']
        assert 'live-exhibition.js' not in page and '"live_ex"' not in page
        assert 'id="live-ex-status"' not in page and 'data-live-ex-wait' not in page and 'id="live-ex-slit"' not in page


def test_wiring_tests_and_deploy():
    test = (ROOT / '.github/workflows/test.yml').read_text(encoding='utf-8')
    for t in ('tests/test_live_exhibition.cjs', 'tests/test_live_exhibition_function.cjs', 'tests/test_live_exhibition_database.cjs'):
        assert t in test
    deploy = (ROOT / '.github/workflows/supabase-deploy.yml').read_text(encoding='utf-8')
    assert '"supabase/functions/live-exhibition/**"' in deploy and 'supabase functions deploy live-exhibition' in deploy
    assert '[functions.live-exhibition]\nverify_jwt = false' in (ROOT / 'supabase/config.toml').read_text(encoding='utf-8')
    unit = (ROOT / 'tools/systemd/teilog-live-exhibition.service').read_text(encoding='utf-8')
    assert 'live_exhibition_poller.py' in unit and 'EnvironmentFile=' in unit and 'TEILOG_LIVE_WRITE_KEY' not in unit.split('EnvironmentFile=')[1].splitlines()[0]
    poller = (ROOT / 'tools/live_exhibition_poller.py').read_text(encoding='utf-8')
    assert not re.search(r'[a-f0-9]{64}', poller)                                        # 合言葉の値は書かない
