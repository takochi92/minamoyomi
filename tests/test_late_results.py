"""前日〜3日前で結果を取り損ねたレース（若松ミッドナイトの12R など）を取り直す（scraper.run.late_results）。"""
import json
from datetime import datetime, timedelta, timezone

from scraper import run
from tests.fixtures import RESULT

JST = timezone(timedelta(hours=9))


class Fetch:
    def __init__(self):
        self.calls = []
        self.exhausted = False

    def result(self, jcd, rno, date):
        self.calls.append((date, jcd, rno))
        return RESULT

    def odds3t(self, *args):
        return ''


def put(data, date, jcd, rno, **extra):
    p = data / 'races' / date / f'{jcd}{rno:02d}.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({'date': date, 'jcd': jcd, 'venue': '若松', 'rno': rno, 'deadline': '22:50', **extra}), encoding='utf-8')
    return p


def day_index(data, date, venues):
    p = data / 'day-index' / f'{date}.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({'date': date, 'venues': venues}), encoding='utf-8')


def test_missing_late_result_is_fetched_once_settled(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    day_index(tmp_path, '20261223', [{'jcd': '20', 'name': '若松'}, {'jcd': '02', 'name': '戸田', 'cancelled': True}])
    late = put(tmp_path, '20261223', '20', 12)
    # 結果も着順・ST の表もそろったレースは読み直さない（表が空のレースは読み直す：tests/test_result_refill.py。2026-12-31）
    done = put(tmp_path, '20261223', '20', 11, result={'finished': True, 'trifecta': '1-2-3',
                                                       'order': [{'place': '1', 'frame': 1}], 'start': [{'course': 1, 'st': 0.1}]})
    gave_up = put(tmp_path, '20261223', '20', 10, result={}, result_tries=12)
    cancelled_venue = put(tmp_path, '20261223', '02', 12)
    old = put(tmp_path, '20261220', '20', 12)  # 4日前は見ない（プレミアムが待つのは3日前まで）
    today = put(tmp_path, '20261224', '20', 12)  # 当日はふだんの処理にまかせる
    untouched = {p: p.read_text(encoding='utf-8') for p in (done, gave_up, cancelled_venue, old, today)}
    f = Fetch()
    n = run.late_results(f, '20261224', datetime(2026, 12, 24, 0, 5, tzinfo=JST))
    assert n == 1
    assert f.calls == [('20261223', '20', 12)]
    race = json.loads(late.read_text(encoding='utf-8'))
    assert race['result']['finished'] and race['result']['trifecta'] == '1-5-4'
    assert race['result_tries'] == 1
    assert all(p.read_text(encoding='utf-8') == text for p, text in untouched.items())
    # 次の回は取り直さない（結果が入った）
    assert run.late_results(f, '20261224', datetime(2026, 12, 24, 0, 15, tzinfo=JST)) == 0
    assert len(f.calls) == 1


def test_stops_when_request_budget_is_used(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    put(tmp_path, '20261223', '20', 12)
    f = Fetch()
    f.exhausted = True
    assert run.late_results(f, '20261224', datetime(2026, 12, 24, 0, 5, tzinfo=JST)) == 0
    assert f.calls == []
