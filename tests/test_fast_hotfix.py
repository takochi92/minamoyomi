"""速い経路の本番で見つかったこと（2026-12-30 11:38 マージ後）への手当て。
- 待たされた回（前の回の途中で起動された回）が、起動された時点の古いデータで始まり、コミットの「git pull -X theirs」で
  新しい一覧を上書きした（11:59 に起動 → 12:07 に開始。7レースの結果が一覧から2時間消えた）
  → checkout は始まった時点の main を取る／一覧の行はレースのデータから作り直す
- 速い経路の1周（60秒）は、締切35分より先のレースの表示用オッズで使い切り、締切30分を過ぎて結果がまだのレースに届かなかった
  → 速い経路では、締切35分前より先のレースを最後に回す
- 待たされた回は、受け付けの時刻から20分で update-watchdog が「止まった」とみなす → 待った分だけ速い経路を短くする"""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scraper import run  # noqa: E402
from tools import fast_loop as F  # noqa: E402
from test_tenji_speed import CountingFetcher, go  # noqa: E402
from test_fast_ingest import FakeRunner, loop_env, quiet  # noqa: E402,F401

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))


def row(tmp_path, jcd, rno):
    idx = json.loads((tmp_path / 'data' / 'index.json').read_text())
    v = next(x for x in idx['venues'] if x['jcd'] == jcd)
    return next(r for r in v['races'] if r['rno'] == rno)


def test_fast_phase_reads_missing_results_before_far_future_odds():
    now = datetime(2026, 12, 30, 13, 30, tzinfo=JST)
    deadlines = ['11:28', '14:40', '13:50', '12:00', '15:30']
    fast = sorted(deadlines, key=lambda d: run.fetch_order('20261230', d, now, 'fast'))
    assert fast == ['13:50', '12:00', '11:28', '14:40', '15:30']            # 締切35分前より先（表示用オッズだけ）は最後
    plain = sorted(deadlines, key=lambda d: run.fetch_order('20261230', d, now, 'all'))
    assert plain == ['13:50', '14:40', '12:00', '15:30', '11:28']           # 今までの手順は締切の近い順のまま


def test_index_rows_of_unread_races_are_rebuilt_from_race_files(tmp_path, monkeypatch):
    fake = CountingFetcher()
    go(monkeypatch, tmp_path, fake, '2026-09-25T13:30')
    p = tmp_path / 'data' / 'races' / '20260925' / '0101.json'
    d = json.loads(p.read_text())
    d['result'] = {'finished': True, 'trifecta': '1-2-3', 'trifecta_payout': 1230, 'trifecta_ninki': 4}
    p.write_text(json.dumps(d, ensure_ascii=False))                          # 新しい回が結果を入れたのに、一覧の行は古いまま
    assert 'result' not in row(tmp_path, '01', 1)
    fake.exhausted = True                                                    # この周は1レースも読めない（上限で打ち切り）
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, '2026-09-25T16:00', '--phase', 'fast', '--budget', '60')
    assert not fake.calls
    r = row(tmp_path, '01', 1)
    assert r['result'] == '1-2-3' and r['payout'] == 1230 and r['deadline'] == '15:21'


def test_summary_from_file_keeps_status_fields_from_the_index(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    p = run.race_path('20261230', '17', 3)
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({'rno': 3, 'deadline': '12:00', 'deadline_sched': '11:50',
                             'result': {'finished': True, 'trifecta': '2-1-3', 'trifecta_payout': 990}}))
    r = run.summary_from_file('20261230', '17', {'rno': 3, 'deadline': '12:10', 'sched': '11:50', 'cancelled': '中止'})
    assert r['result'] == '2-1-3' and r['deadline'] == '12:10' and r['sched'] == '11:50' and r['cancelled'] == '中止'
    r = run.summary_from_file('20261230', '17', {'rno': 3, 'deadline': '12:00'})
    assert 'sched' not in r                                                  # 遅れの表示は refresh_status が決める
    keep = {'rno': 4, 'deadline': '12:30'}
    assert run.summary_from_file('20261230', '17', keep) is keep             # データがないレースは一覧のまま


def test_queued_run_is_shortened_by_the_wait():
    start = 1_000_000
    plain = F.Loop({'UPDATE_STARTED': str(start)}, clock=lambda: start)
    queued = F.Loop({'UPDATE_STARTED': str(start), 'UPDATE_QUEUED': str(start - 480)}, clock=lambda: start)
    assert queued.loop_until == plain.loop_until - 480 and queued.job_limit == plain.job_limit - 480
    env = {'UPDATE_STARTED': str(start)}
    # 回の終わりに近いところ（生成の上限 REBUILD_MAX にかからないところ）で比べる
    late = start + 32 * 60
    assert F.rebuild_budget(env, now=late) < F.REBUILD_MAX
    assert F.rebuild_budget({**env, 'UPDATE_QUEUED': str(start - 480)}, now=late) == F.rebuild_budget(env, now=late) - 480
    assert F.rebuild_budget({**env, 'UPDATE_QUEUED': str(start + 60)}, now=late) == F.rebuild_budget(env, now=late)


def test_long_queued_run_fetches_once_and_leaves_the_rest_to_the_job(quiet):
    fake = FakeRunner()
    loop = F.Loop(loop_env(UPDATE_QUEUED=str(int(time.time()) - 600)), runner=fake)
    assert loop.run() == 0                                                   # mode=fast：今までの長い手順は動かさない
    assert len(loop.fetches) == 1 and not loop.cycles


def test_queued_at_reads_run_started_at():
    env = {'GITHUB_REPOSITORY': 'o/r', 'GITHUB_RUN_ID': '1', 'GITHUB_TOKEN': 't'}
    at = F.queued_at(env, request=lambda repo, rid: {'run_started_at': '2026-12-30T02:59:00Z'})
    assert at == datetime(2026, 12, 30, 11, 59, tzinfo=JST).timestamp()
    assert F.queued_at({}, request=lambda *a: {'run_started_at': '2026-12-30T02:59:00Z'}) is None
    assert F.queued_at(env, request=lambda *a: 1 / 0) is None                # 読めなければ今までどおり


def test_main_records_the_wait_for_later_steps(tmp_path, monkeypatch):
    monkeypatch.setattr(F, 'ROOT', tmp_path)
    (tmp_path / 'site/data').mkdir(parents=True)
    now = datetime.now(JST)
    soon = (now + timedelta(minutes=15)).strftime('%H:%M')
    (tmp_path / 'site/data/index.json').write_text(json.dumps({'date': now.strftime('%Y%m%d'), 'venues': [
        {'jcd': '17', 'races': [{'rno': 1, 'deadline': soon}]}]}))
    started = int(time.time())
    monkeypatch.setattr(F, 'queued_at', lambda env: started - 600)
    seen = {}

    class Stub:
        def __init__(self, env):
            seen.update(env)
            self.fetches, self.cycles, self.errors, self.cache_changed = [{'at': started, 'seconds': 60, 'rc': 0}], [], [], False

        def run(self):
            return 0

        def report(self, mode):
            return {'cycles': [], 'fetches': [{'seconds': 60}], 'pending_rebuild': 0}
    monkeypatch.setattr(F, 'Loop', Stub)
    genv, gout = tmp_path / 'env', tmp_path / 'out'
    if soon > now.strftime('%H:%M'):   # 日付をまたぐ時刻（23:45 以降）は、この試しでは見ない
        assert F.main({'UPDATE_STARTED': str(started), 'GITHUB_ENV': str(genv), 'GITHUB_OUTPUT': str(gout),
                       'CLOUDFLARE_API_TOKEN': 'x', 'CF_PROJECT_NAME': 'p'}) == 0
        assert f'UPDATE_QUEUED={started - 600}' in genv.read_text() and seen['UPDATE_QUEUED'] == str(started - 600)
        assert 'mode=fast' in gout.read_text()


def test_update_workflow_checks_out_the_latest_main():
    y = (ROOT / '.github/workflows/update.yml').read_text(encoding='utf-8')
    assert y.count('ref: ${{ github.ref }}') == 2                            # 1回目・やり直しの両方
