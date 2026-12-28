"""結果は締切の RESULT_AFTER_MIN 分後から取りに行く（2026-12-28：以前は12分後から。公式は締切の5.2〜6.3分後に出た）。"""
import json
from datetime import datetime, timedelta, timezone

from scraper import run
from tests.fixtures import RESULT

JST = timezone(timedelta(hours=9))


class Fetch:
    """呼ばれた取得を記録するだけのにせもの。結果ページだけ本物の形を返す"""
    def __init__(self):
        self.calls = []
        self.exhausted = False
        self.count = 0

    def result(self, jcd, rno, date):
        self.calls.append(('result', jcd, rno))
        return RESULT

    def __getattr__(self, name):
        def call(*args, **kw):
            self.calls.append((name,) + args[:2])
            return ''
        return call


def _race(data):
    p = data / 'races' / '20261228' / '1705.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    boats = [{'frame': i, 'toban': str(4000 + i), 'name': f'選手{i}'} for i in range(1, 7)]
    p.write_text(json.dumps({'date': '20261228', 'jcd': '17', 'venue': '宮島', 'rno': 5, 'deadline': '12:00',
                             'racelist': {'boats': boats}}, ensure_ascii=False), encoding='utf-8')
    return p


def test_result_is_read_from_result_after_min(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    assert run.RESULT_AFTER_MIN <= 7   # 12分待っていたのを短くした（公式は締切の5.2〜6.3分後に出た）
    p = _race(tmp_path)
    v, r = {'jcd': '17', 'name': '宮島'}, {'rno': 5, 'deadline': '12:00'}
    dl = datetime(2026, 12, 28, 12, 0, tzinfo=JST)
    f = Fetch()
    run.process_race(f, '20261228', v, r, dl + timedelta(minutes=run.RESULT_AFTER_MIN) - timedelta(seconds=30))
    assert ('result', '17', 5) not in f.calls   # まだ読まない
    run.process_race(f, '20261228', v, r, dl + timedelta(minutes=run.RESULT_AFTER_MIN))
    assert f.calls.count(('result', '17', 5)) == 1
    race = json.loads(p.read_text(encoding='utf-8'))
    assert race['result']['finished'] and race['result_tries'] == 1


def test_rest_estimate_counts_results_from_the_same_minute(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    _race(tmp_path)
    idx = {'venues': [{'jcd': '17', 'races': [{'rno': 5, 'deadline': '12:00'}]}]}
    dl = datetime(2026, 12, 28, 12, 0, tzinfo=JST)
    assert run.rest_estimate('20261228', idx, dl + timedelta(minutes=run.RESULT_AFTER_MIN) - timedelta(seconds=30), set()) == 0
    assert run.rest_estimate('20261228', idx, dl + timedelta(minutes=run.RESULT_AFTER_MIN), set()) == 2
