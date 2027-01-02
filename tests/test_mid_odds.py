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
    def __init__(self, limit=10 ** 6, exhibited=True):
        super().__init__(exhibited=exhibited)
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
    fake = TightFetcher(exhibited=False)                                     # 展示はまだ
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')                      # 朝：出走表と事前予想
    assert 'odds_pre' not in race(tmp_path, '0101')
    fake.calls.clear()
    fake.limit = fake.count + 6                                              # この周は6回しか読めない（2場の1R で使い切る）
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:02', '--phase', 'fast')   # 1R 15:21 は締切19分前
    assert sorted(c[0] for c in fake.calls) == ['beforeinfo', 'beforeinfo', 'odds2tf', 'odds2tf', 'odds3t', 'odds3t']
    assert {(c[1], c[2]) for c in fake.calls} == {('01', 1), ('11', 1)}       # ほかのレースには届かない（周を使い切った）
    for key in ('0101', '1101'):
        r = race(tmp_path, key)
        assert r['odds_pre']['at'] == '15:02' and r['odds_pre']['ex']          # 周を使い切っても、オッズは入った
        assert r['value']['at'] == '15:02' and r['reco']['at'] == '15:02'      # 期待値・おすすめも同じオッズで作り直す
        assert r['before']['exhibition_done'] is False and r['prediction']['stage'] == '事前'   # 展示はまだ


def test_exhibition_in_the_mid_window_remakes_the_prediction_at_once(tmp_path, monkeypatch):
    fake = TightFetcher(exhibited=False)
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:02', '--phase', 'fast')   # 15:02：展示はまだ
    fake.exhibited = True                                                     # 公式に展示が出た
    fake.calls.clear()
    fake.limit = fake.count + 6                                               # この周も使い切る
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:05', '--phase', 'fast')    # 締切16分前・前の読みから3分
    assert [c for c in fake.calls if c[0] == 'beforeinfo'][:2] and {(c[1], c[2]) for c in fake.calls} == {('01', 1), ('11', 1)}
    for key in ('0101', '1101'):
        r = race(tmp_path, key)
        assert r['before']['exhibition_done'] and r['prediction']['stage'] == '直前' and r['prediction']['made_at'] == '15:05'
        assert r['odds_pre']['at'] == '15:05' and r['reco']['stage'] == '直前'   # 作り直した予想で、オッズの判定まで
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:08', '--phase', 'fast')    # 締切13分前：もう先読みの窓の外
    fake.limit = 10 ** 6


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


def test_win_odds_for_every_race_near_the_deadline_and_with_the_early_odds(tmp_path, monkeypatch):
    # 2027-01-01 本人指示（Search Console の「単勝オッズ」）：単勝を全レースに。今まではB級のコース巧者がいるレースだけだった。
    # 締切35分前より前は表示用のオッズと一緒に、締切35分前からは5分おき（2027-01-02：35〜15分前の空白で単勝だけ22分前になっていた）
    fake = TightFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')                      # 朝：出走表・表示用のオッズ
    for key in ('0101', '1101'):
        p = tmp_path / 'data' / 'races' / DAY / f'{key}.json'
        r = json.loads(p.read_text())
        assert r['win_odds']['at'] == '13:30' and r['win_odds']['v'][:2] == [1.8, 4.5]   # 表示用のオッズと一緒に読んだ
        r['prediction']['specialists'] = []                                    # コース巧者なし（全レースの決まりだけを見る）
        p.write_text(json.dumps(r, ensure_ascii=False))
    win = lambda: [(c[1], c[2]) for c in fake.calls if c[0] == 'oddstf' and c[2] == 1]
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:02', '--phase', 'fast')   # 1R 15:21：締切19分前 → 読む（35分前から5分おき）
    assert sorted(win()) == [('01', 1), ('11', 1)] and race(tmp_path, '0101')['win_odds']['at'] == '15:02'
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:08', '--phase', 'fast')   # 締切13分前 → 読む
    assert sorted(win()) == [('01', 1), ('11', 1)] and race(tmp_path, '0101')['win_odds']['at'] == '15:08'
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:11', '--phase', 'fast')   # 3分後 → 読まない（5分おき）
    assert win() == []
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:13', '--phase', 'fast')   # 5分後 → 読む
    assert sorted(win()) == [('01', 1), ('11', 1)] and race(tmp_path, '1101')['win_odds']['at'] == '15:13'


def test_win_odds_before_sale_are_not_stored():
    class F:
        def oddstf(self, jcd, rno, hd):
            return ''.join(f'<td class="oddsPoint">{o}</td>' for o in ('0.0',) * 6)
    r = {}
    assert run.read_win_odds(F(), r, '01', 1, DAY, run.datetime(2026, 9, 25, 9, 0, tzinfo=run.JST)) is False and 'win_odds' not in r


def test_win_odds_failure_does_not_stop_the_race():
    class F:
        def oddstf(self, jcd, rno, hd):
            raise RuntimeError('HTTP 403')
    r = {'odds_pre': {'at': '15:08'}}
    assert run.read_win_odds(F(), r, '01', 1, DAY, run.datetime(2026, 9, 25, 15, 8, tzinfo=run.JST)) is False
    assert r == {'odds_pre': {'at': '15:08'}}
