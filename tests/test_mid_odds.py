"""速い経路：締切25〜13分前のレースの3連単オッズを、3分おきに周の一番先で読む（2026-12-31 本人指示）。
12/31 昼、レース場が多い時間は締切35〜13分前のレースまで周の時間が届かず、締切12分前ごろまでオッズが1度も読まれなかった。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scraper import run  # noqa: E402
from test_tenji_speed import CountingFetcher, go, race  # noqa: E402

DAY = '20260925'


class TightFetcher(CountingFetcher):
    """公式への読みが limit 回に達したら、その周は打ち切り（周の時間を使い切った）"""
    def __init__(self, limit=10 ** 6):
        super().__init__()
        self.limit = limit

    @property
    def exhausted(self):
        return self.count >= self.limit

    @exhausted.setter
    def exhausted(self, value):
        pass

    def odds3t(self, jcd, rno, hd):
        self.calls.append(('odds3t', jcd, rno))
        return super(CountingFetcher, self).odds3t(jcd, rno, hd)

    def odds2tf(self, jcd, rno, hd):
        self.calls.append(('odds2tf', jcd, rno))
        return super().odds2tf(jcd, rno, hd)

    def oddstf(self, jcd, rno, hd):
        self.calls.append(('oddstf', jcd, rno))
        return super().oddstf(jcd, rno, hd)


def index(tmp_path):
    return json.loads((tmp_path / 'data' / 'index.json').read_text())


def test_mid_races_get_odds_first_even_when_the_cycle_runs_out(tmp_path, monkeypatch):
    fake = TightFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')                      # 朝：出走表と事前予想
    assert 'odds_pre' not in race(tmp_path, '0101')
    fake.calls.clear()
    fake.limit = fake.count + 4                                              # この周は4回しか読めない（2場の1R で使い切る）
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:02', '--phase', 'fast')   # 1R 15:21 は締切19分前
    first = fake.calls[:4]
    assert sorted(c[0] for c in first) == ['odds2tf', 'odds2tf', 'odds3t', 'odds3t']   # 先読み：3連単（＋まだない2連単）だけ
    assert not [c for c in first if c[0] in ('beforeinfo', 'oddstf')]
    for key in ('0101', '1101'):
        r = race(tmp_path, key)
        assert r['odds_pre']['at'] == '15:02' and r['odds_pre']['ex']          # 周を使い切っても、オッズは入った
        assert r['value']['at'] == '15:02' and r['reco']['at'] == '15:02'      # 期待値・おすすめも同じオッズで作り直す
        assert 'before' not in r                                               # 直前情報は、ふつうの順番で読む
    assert index(tmp_path)['venues'][0]['races'][0]['rno'] == 1


def at(monkeypatch, t):
    """run の時計を t（その日の HH:MM）にする"""
    fixed = run._dl(DAY, t)
    monkeypatch.setattr(run, 'datetime', type('Clock', (run.datetime,), {'now': classmethod(lambda cls, zone=None: fixed)}))
    return fixed


def test_mid_odds_every_three_minutes_and_only_in_the_window(tmp_path, monkeypatch):
    fake = TightFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:02', '--phase', 'fast')   # 1R（締切 15:21）のオッズを 15:02 に読んだ
    idx = index(tmp_path)
    keys = lambda t: [(v['jcd'], r['rno']) for v, r in run.mid_odds_jobs(DAY, idx, at(monkeypatch, t))]
    assert keys('15:03') == []                                               # 読んだばかり
    assert keys('15:05') == [('01', 1), ('11', 1)]                           # 3分たった
    assert keys('15:07') == [('01', 1), ('11', 1)]                           # 締切14分前
    assert keys('15:08') == []                                               # 締切13分前からは、ふつうの順番（毎周読む所）
    assert keys('14:55') == []                                               # 締切26分前は先読みしない
    assert run.mid_odds_jobs(DAY, idx, at(monkeypatch, '15:05'), done={'01-1'}) and \
        [(v['jcd'], r['rno']) for v, r in run.mid_odds_jobs(DAY, idx, at(monkeypatch, '15:05'), done={'01-1'})] == [('11', 1)]


def test_odds_only_reads_only_the_trifecta_when_side_odds_exist(tmp_path, monkeypatch):
    fake = TightFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:00', '--phase', 'fast')   # ふつうに全部読んだ（2連単もある）
    before = race(tmp_path, '0101')['before']
    v = next(v for v in index(tmp_path)['venues'] if v['jcd'] == '01')
    r = next(r for r in v['races'] if r['rno'] == 1)
    fake.calls.clear()
    monkeypatch.setattr(run, 'datetime', type('Clock', (run.datetime,), {'now': classmethod(lambda cls, zone=None: run._dl(DAY, '15:04'))}))
    out = run.process_race(fake, DAY, v, r, run._dl(DAY, '15:04'), far_refresh=True, odds_only=True)
    assert fake.calls == [('odds3t', '01', 1)]                               # 1レース1回
    assert out['odds_pre']['at'] == '15:04' and out['odds_pre']['ex_at'] == '15:00' and out['before'] == before


def test_legacy_steps_have_no_mid_pass(tmp_path, monkeypatch, capsys):
    fake = TightFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    capsys.readouterr()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:02', '--phase', 'near')   # 今までの手順は先読みしない
    assert 'mid odds' not in capsys.readouterr().out
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:06', '--phase', 'fast')   # 速い経路・前の読みから4分
    assert 'mid odds: 2 race(s)' in capsys.readouterr().out
