"""速い経路で1周に読み切れない分を減らす（2026-12-30）：締切25分より先のレースは、直前情報とオッズを3分おきに読む（速い経路だけ）。
締切5分を過ぎて結果がないレースは、速い経路の1周の一番先に読む。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scraper import run  # noqa: E402
from test_tenji_speed import CountingFetcher, go, race  # noqa: E402


def reads(fake, jcd='01', rno=1):
    return [c[0] for c in fake.calls if c[1] == jcd and c[2] == rno]


def test_far_races_are_read_every_few_minutes_and_near_races_every_time(tmp_path, monkeypatch):
    fake = CountingFetcher(exhibited=False)                                  # 展示がまだのレースは、締切25分以内なら毎回読む
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')                      # 朝：出走表と事前予想
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:50', '--phase', 'fast')    # 1R 15:21 は締切31分前：初めて読む
    assert reads(fake).count('beforeinfo') == 1 and reads(fake).count('odds3t') == 1
    first = race(tmp_path, '0101')['odds_pre']['at']
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:52', '--phase', 'fast')    # 2分後：締切29分前・読んだばかり → 読まない
    assert reads(fake) == []
    assert race(tmp_path, '0101')['odds_pre']['at'] == first
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:54', '--phase', 'fast')    # 4分後：3分たった → 読む
    assert reads(fake).count('beforeinfo') == 1 and reads(fake).count('odds3t') == 1
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:57', '--phase', 'fast')    # 締切24分前 → 毎回読む（早い展示は25分前に出た）
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:58', '--phase', 'fast')    # 1分後でも読む
    assert reads(fake).count('beforeinfo') == 1 and reads(fake).count('odds3t') == 1
    assert race(tmp_path, '0101')['odds_pre']['at'] == '14:58'


def test_legacy_steps_read_every_time(tmp_path, monkeypatch):
    fake = CountingFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:50', '--phase', 'near')
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:51', '--phase', 'near')   # 今までの手順は、遠いレースでも毎回読む
    assert reads(fake).count('beforeinfo') == 1


def test_missing_results_come_first_in_the_fast_cycle():
    from datetime import datetime
    now = datetime(2026, 12, 30, 14, 40, tzinfo=run.JST)
    rows = [{'rno': 3, 'deadline': '11:28'}, {'rno': 9, 'deadline': '14:50'}, {'rno': 2, 'deadline': '11:00', 'result': '1-2-3'},
            {'rno': 8, 'deadline': '14:36'}, {'rno': 4, 'deadline': '11:56', 'cancelled': '中止'}]
    order = [r['rno'] for r in sorted(rows, key=lambda r: run.fetch_order('20261230', r['deadline'], now, 'fast', r))]
    assert order[0] == 3                                                     # 締切から3時間・結果なし → 一番先
    assert order.index(8) < order.index(2)                                   # 締切4分後（まだ結果を読む前）は近い順のまま
    plain = [r['rno'] for r in sorted(rows, key=lambda r: run.fetch_order('20261230', r['deadline'], now, 'all', r))]
    assert plain[0] == 8                                                     # 今までの手順は締切の近い順のまま


def test_far_race_is_read_when_prediction_must_be_remade(tmp_path, monkeypatch):
    fake = CountingFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:50', '--phase', 'fast')
    p = tmp_path / 'data' / 'races' / '20260925' / '0101.json'
    d = json.loads(p.read_text())
    d['prediction']['version'] = 'old'                                       # 予想の版が変わった → 作り直してオッズで絞る所まで
    p.write_text(json.dumps(d, ensure_ascii=False))
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T14:51', '--phase', 'fast')
    assert reads(fake).count('odds3t') == 1
    assert race(tmp_path, '0101')['prediction']['version'] != 'old'


def test_recently_fetched_reads_the_completion_time():
    from datetime import datetime, timedelta
    now = datetime.now(run.JST)
    assert run.recently_fetched({'research_fetched_at': {'before': (now - timedelta(minutes=1)).isoformat()}}, 'before', 3)
    assert not run.recently_fetched({'research_fetched_at': {'before': (now - timedelta(minutes=4)).isoformat()}}, 'before', 3)
    assert not run.recently_fetched({}, 'before', 3) and not run.recently_fetched({'research_fetched_at': {'before': 'x'}}, 'before', 3)


def test_side_odds_are_read_every_few_minutes_until_eight_minutes_before(tmp_path, monkeypatch):
    fake = CountingFetcher()
    calls = []
    orig = fake.odds2tf
    def odds2tf(jcd, rno, hd):
        calls.append((jcd, rno))
        return orig(jcd, rno, hd)
    fake.odds2tf = odds2tf
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:00', '--phase', 'fast')    # 締切21分前：3連単と2連単
    calls.clear(); fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:01', '--phase', 'fast')    # 1分後：3連単は読む・2連単は読まない
    assert reads(fake).count('odds3t') == 1 and ('01', 1) not in calls
    r = race(tmp_path, '0101')
    assert r['odds_pre']['at'] == '15:01' and r['odds_pre']['ex'] and r['odds_pre']['ex_at'] == '15:00'
    calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:04', '--phase', 'fast')    # 3分たった → 2連単も読む
    assert ('01', 1) in calls
    calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:14', '--phase', 'fast')    # 締切7分前
    calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:15', '--phase', 'fast')    # 締切6分前 → 毎周全部
    assert ('01', 1) in calls and race(tmp_path, '0101')['odds_pre']['ex_at'] == '15:15'
    calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:16', '--phase', 'near')    # 今までの手順は毎回全部
    assert ('01', 1) in calls


def test_settled_exhibition_is_reread_every_three_minutes(tmp_path, monkeypatch):
    """展示が取れたレースの直前情報は3分おき（締切3分前からは毎周）。オッズは毎周（2026-12-31：桐生2R が9分読まれなかった）"""
    fake = CountingFetcher()                                                 # 展示あり
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:09', '--phase', 'fast')    # 1R 15:21 は締切12分前：展示を取った
    assert race(tmp_path, '0101')['before']['exhibition_done']
    made = race(tmp_path, '0101')['prediction']['made_at']
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:10', '--phase', 'fast')    # 1分後：直前情報は読まない・オッズは読む
    assert reads(fake).count('beforeinfo') == 0 and reads(fake).count('odds3t') == 1
    r = race(tmp_path, '0101')
    assert r['odds_pre']['at'] == '15:10' and r['value']['at'] == '15:10' and r['prediction']['made_at'] == made   # 予想はそのまま
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:12', '--phase', 'fast')    # 3分たった → 直前情報も読む
    assert reads(fake).count('beforeinfo') == 1
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:18', '--phase', 'fast')    # 締切3分前
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:19', '--phase', 'fast')    # 締切2分前：毎周読む
    assert reads(fake).count('beforeinfo') == 1 and reads(fake).count('odds3t') == 1
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T15:20', '--phase', 'near')    # 今までの手順は毎回読む
    assert reads(fake).count('beforeinfo') == 1
