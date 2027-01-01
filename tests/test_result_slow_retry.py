"""20回読んでも結果が出なかったレースは、その日のうちは10分おきに読み直す（2027-01-01 常滑4R：公式に結果が出たあとも
締切+447分まで結果なしのままだった）。"""
import json
from datetime import datetime, timedelta, timezone

from scraper import run
from tests.test_result_sooner import Fetch

JST = timezone(timedelta(hours=9))
V, R = {'jcd': '08', 'name': '常滑'}, {'rno': 4, 'deadline': '11:41'}
DL = datetime(2027, 1, 1, 11, 41, tzinfo=JST)


def _gave_up(data, **extra):
    p = data / 'races' / '20270101' / '0804.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    boats = [{'frame': i, 'toban': str(4000 + i), 'name': f'選手{i}'} for i in range(1, 7)]
    empty = {'trifecta': None, 'order': [], 'start': [], 'refunded': [], 'finished': False}
    p.write_text(json.dumps({'date': '20270101', 'jcd': '08', 'venue': '常滑', 'rno': 4, 'deadline': '11:41',
                             'racelist': {'boats': boats}, 'result': empty, 'result_tries': run.RESULT_MAX_TRIES, **extra},
                            ensure_ascii=False), encoding='utf-8')
    return p


def test_result_is_read_again_after_the_tries_run_out(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    p = _gave_up(tmp_path)
    late = DL + timedelta(minutes=447)
    f = Fetch()
    run.process_race(f, '20270101', V, R, late)
    assert f.calls.count(('result', '08', 4)) == 1
    race = json.loads(p.read_text(encoding='utf-8'))
    assert race['result']['finished'] and race['result_tries'] == run.RESULT_MAX_TRIES + 1


def test_slow_reads_are_spaced_out(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    at = DL + timedelta(minutes=60)
    race = {'result': {'finished': False}, 'result_tries': run.RESULT_MAX_TRIES, 'result_checked_at': at.isoformat()}
    assert not run.result_due(race, DL, at + timedelta(minutes=run.RESULT_SLOW_EVERY) - timedelta(seconds=1))
    assert run.result_due(race, DL, at + timedelta(minutes=run.RESULT_SLOW_EVERY))
    # 上限までは毎回（これまでどおり）
    assert run.result_due({'result': {}, 'result_tries': 3, 'result_checked_at': at.isoformat()}, DL, at + timedelta(seconds=30))
    # 結果が出た・中止のレースは読まない
    assert not run.result_due({'result': {'finished': True}, 'result_tries': 25}, DL, at + timedelta(hours=1))
    assert not run.result_due({'result': {'cancelled': True}, 'result_tries': 25}, DL, at + timedelta(hours=1))
    # 公式トップで中止になったレース（2027-01-01 三国4R：結果のページは中止と出ず、20回読んで止まっていた）
    assert not run.result_due({'result': {'finished': False}, 'result_tries': 20, 'stopped': '中止'}, DL, at + timedelta(hours=1))


def test_previous_day_stays_with_late_results(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    race = {'result': {'finished': False}, 'result_tries': run.RESULT_MAX_TRIES}
    assert run.result_due(race, DL, DL.replace(hour=23, minute=50))
    assert not run.result_due(race, DL, DL + timedelta(days=1))


def test_rest_estimate_counts_the_slow_read(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    _gave_up(tmp_path, result_checked_at=(DL + timedelta(minutes=100)).isoformat())
    idx = {'venues': [{'jcd': '08', 'races': [{'rno': 4, 'deadline': '11:41'}]}]}
    assert run.rest_estimate('20270101', idx, DL + timedelta(minutes=105), set()) == 0
    assert run.rest_estimate('20270101', idx, DL + timedelta(minutes=110), set()) == 2
