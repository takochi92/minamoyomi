"""結果の着順・スタート（ST）の表の読み直し（2026-12-31）。
速い経路は締切5分後から毎周読むので、公式の表が出る前に読み直し3回を使い切り、12/30・12/31 の多くのレースで着順・スタートが空のまま残った。"""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from scraper import run  # noqa: E402
from test_tenji_speed import CountingFetcher, go, race  # noqa: E402

EARLY = fx.RESULT.split('<div class="table1"><table class="is-w495"><thead><tr><th>着</th>')[0] + '</main>'   # 払戻金だけ（表はまだ）


class ResultFetcher(CountingFetcher):
    def __init__(self):
        super().__init__()
        self.mode = 'early'   # early：払戻金だけ / full：表もある / fail：読めない

    def result(self, jcd, rno, hd):
        self.calls.append(('result', jcd, rno))
        self.count += 1
        if self.mode == 'fail':
            raise ConnectionError('refused')
        return EARLY if self.mode == 'early' else fx.RESULT


def results(fake, key=('01', 1)):
    return [c for c in fake.calls if c[0] == 'result' and (c[1], c[2]) == key]


def test_early_result_is_reread_every_five_minutes_until_the_table_is_out(tmp_path, monkeypatch):
    from scraper import parse
    assert parse.parse_result(EARLY)['finished'] and not parse.parse_result(EARLY)['order']
    fake = ResultFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:27', '--phase', 'fast')      # 1R 15:21 の締切6分後：払戻金だけ出た
    r = race(tmp_path, '0101')
    assert r['result']['finished'] and not r['result']['order'] and r['start_checked_at'].startswith('2026-09-25T15:27')
    assert len(results(fake)) == 1                                              # 同じ回にすぐ読み直さない
    fake.calls.clear()
    for t in ('15:28', '15:29', '15:31'):                                       # 5分たつまでは読まない（前の決まりは毎周で3回を使い切った）
        go(monkeypatch, tmp_path, fake, f'2026-09-25T{t}', '--phase', 'fast')
    assert results(fake) == []
    fake.mode = 'fail'
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:32', '--phase', 'fast')      # 5分たった：読めなかった → 数えない
    assert len(results(fake)) == 1 and race(tmp_path, '0101').get('start_reads', 0) == 0
    fake.mode = 'early'
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:37', '--phase', 'fast')      # 読めたが、表はまだ → 1回
    assert race(tmp_path, '0101')['start_reads'] == 1
    fake.mode = 'full'
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:42', '--phase', 'fast')      # 表が出た → 埋まる
    r = race(tmp_path, '0101')['result']
    assert len(r['order']) == 3 and len(r['start']) == 6 and r['kimarite'] == '逃げ'
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:48', '--phase', 'fast')      # 埋まったら、もう読まない
    assert results(fake) == []


def test_reads_stop_after_the_limit_and_old_tries_do_not_block(tmp_path, monkeypatch):
    fake = ResultFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:27', '--phase', 'fast')
    p = tmp_path / 'data' / 'races' / '20260925' / '0101.json'
    d = json.loads(p.read_text())
    d['start_tries'] = 3                                                       # 前の決まりで3回を使い切ったレース（12/30・12/31）
    d.pop('start_checked_at')
    p.write_text(json.dumps(d, ensure_ascii=False))
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:28', '--phase', 'fast')
    assert len(results(fake)) == 1                                             # 前の決まりの回数では止めない
    d = json.loads(p.read_text())
    d['start_reads'] = run.START_MAX_READS
    d.pop('start_checked_at')
    p.write_text(json.dumps(d, ensure_ascii=False))
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:50', '--phase', 'fast')
    assert results(fake) == []                                                 # 8回読んで表が出なければ、あきらめる


def test_refills_per_run_are_capped(monkeypatch):
    monkeypatch.setattr(run, '_REFILL', {'n': 0})
    assert [run.take_refill() for _ in range(run.START_REFILL_PER_RUN + 2)].count(True) == run.START_REFILL_PER_RUN


def test_previous_day_empty_tables_are_refilled_by_late_results(tmp_path, monkeypatch):
    fake = ResultFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:27', '--phase', 'fast')     # 払戻金だけ
    (tmp_path / 'data' / 'day-index').mkdir(parents=True, exist_ok=True)
    idx = json.loads((tmp_path / 'data' / 'index.json').read_text())
    (tmp_path / 'data' / 'day-index' / '20260925.json').write_text(json.dumps(idx, ensure_ascii=False))
    fake.mode = 'full'
    fake.calls.clear()
    monkeypatch.setattr(run, '_REFILL', {'n': 0})

    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            t = datetime(2026, 9, 26, 9, 0, tzinfo=run.JST)
            return t.astimezone(zone) if zone else t
    monkeypatch.setattr(run, 'datetime', Clock)
    n = run.late_results(fake, '20260926', Clock.now(run.JST))                 # 翌朝：前の日の空の表を読み直す
    assert n >= 1 and results(fake)
    assert len(race(tmp_path, '0101')['result']['order']) == 3
