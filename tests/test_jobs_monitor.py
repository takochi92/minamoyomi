"""見張りの「定期の仕事」（2026-12-31 本人指示）。
GitHub の schedule が4〜7時間遅れ、15分おきの仕事が1日2〜3回しか動いていなかったのに、2か月だれも気づけなかった。
PR #169 のあと main のテストが赤のままだったのも、見張りでは見えなかった。"""
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tools import delay_monitor as M  # noqa: E402
from tools import schedule_kick as K  # noqa: E402
from test_delay_monitor import NOW, check, race, site, hm  # noqa: E402

JST = timezone(timedelta(hours=9))


def jst(text):
    return datetime.fromisoformat(text).replace(tzinfo=JST)


def run(created, conclusion='success', title='', event='workflow_dispatch', status='completed', branch='main', sha='abc1234def'):
    return {'created_at': jst(created).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'), 'conclusion': conclusion,
            'status': status, 'display_title': title, 'event': event, 'head_branch': branch, 'head_sha': sha}


def job(workflow, slot=None):
    return next(j for j in K.JOBS if j.workflow == workflow and (slot is None or j.inputs.get('slot') == slot))


def test_daily_job_is_late_after_one_hour_and_ng_after_two():
    ch = job('championships.yml')                                            # 7:20
    assert K.job_state(ch, jst('2026-12-31T08:00'), [])[0] == 'ok'            # まだ起動して動いている時間
    state, why = K.job_state(ch, jst('2026-12-31T08:25'), [])
    assert state == 'warn' and '07:20 の分' in why
    assert K.job_state(ch, jst('2026-12-31T09:25'), [])[0] == 'ng'
    assert K.job_state(ch, jst('2026-12-31T09:25'), [run('2026-12-31T07:26')])[0] == 'ok'
    assert K.job_state(ch, jst('2026-12-31T09:25'), [run('2026-12-30T07:26')])[0] == 'ng'   # きのうの成功は数えない
    assert K.job_state(ch, jst('2026-12-31T09:25'), [run('2026-12-31T07:26', status='in_progress', conclusion=None)])[0] == 'ng'
    h = job('history.yml')                                                   # 6:15 は update-races が動き出す 7:00 から数える
    assert K.job_state(h, jst('2026-12-31T07:30'), [])[0] == 'ok'
    assert K.job_state(h, jst('2026-12-31T08:05'), [])[0] == 'warn'


def test_slots_while_updates_sleep_are_due_at_seven():
    nm = job('next-meetings.yml')                                            # 3:23 → update-races が動き出す 7:00 から
    assert K.due_of(jst('2026-12-31T03:23')) == jst('2026-12-31T07:00')
    assert K.due_of(jst('2026-12-31T01:00')) == jst('2026-12-31T01:00')      # 0:00〜1:59 は update-races が動いている
    assert K.job_state(nm, jst('2026-12-31T07:30'), [])[0] == 'ok'
    assert K.job_state(nm, jst('2026-12-31T08:05'), [])[0] == 'warn'
    assert K.job_state(nm, jst('2026-12-31T09:05'), [])[0] == 'ng'
    ob = job('odds-backfill.yml')                                            # 1:00 の分が 7:00 になっても無い → すぐ ng
    assert K.job_state(ob, jst('2026-12-31T07:05'), [])[0] == 'ng'


def test_daily_x_morning_and_evening_are_separate():
    m, e = job('daily-x.yml', 'morning'), job('daily-x.yml', 'evening')
    evening_run = run('2026-12-31T08:30', title='Daily X post evening')
    assert K.job_state(m, jst('2026-12-31T09:30'), [evening_run])[0] == 'warn'   # 夜の回は朝の分に数えない
    assert K.job_state(m, jst('2026-12-31T09:30'), [run('2026-12-31T08:20', title='Daily X post morning')])[0] == 'ok'
    assert K.job_state(e, jst('2026-12-31T22:00'), [])[0] == 'ok'
    assert K.job_state(e, jst('2027-01-01T00:10'), [])[0] == 'ng'           # 21:43 の分が日をまたいでも無い
    assert K.job_state(e, jst('2027-01-01T09:00'), [run('2027-01-01T04:52', title='Daily X post', event='schedule')])[0] == 'ok'   # 名前に slot が無い前の回


def test_failures():
    ch = job('championships.yml')
    ok_run = run('2026-12-31T07:25')
    state, why = K.job_state(ch, jst('2026-12-31T12:00'), [run('2026-12-31T11:50', 'failure'), ok_run])
    assert state == 'warn' and '直近の回が失敗' in why                         # 朝の分は成功している
    assert K.job_state(ch, jst('2026-12-31T12:00'), [run('2026-12-31T11:50', 'failure'), run('2026-12-31T07:25', 'failure')])[0] == 'ng'
    assert K.job_state(ch, jst('2026-12-31T12:00'), [run('2026-12-31T11:50', 'cancelled'), ok_run])[0] == 'ok'   # 取り消しは数えない
    assert K.job_state(ch, jst('2026-12-31T12:00'), [run('2026-12-31T11:50', 'timed_out'), run('2026-12-31T11:00', 'failure')])[0] == 'ng'


def test_meetings_every_fifteen_minutes():
    mt = job('meetings.yml')
    assert K.job_state(mt, jst('2026-12-31T07:30'), [])[0] == 'ok'          # 7時台はまだ見ない（動き出したばかり）
    assert K.job_state(mt, jst('2026-12-31T12:00'), [run('2026-12-31T11:30')])[0] == 'ok'
    state, why = K.job_state(mt, jst('2026-12-31T12:00'), [run('2026-12-31T11:10')])
    assert state == 'warn' and '50分' in why
    assert K.job_state(mt, jst('2026-12-31T12:00'), [run('2026-12-31T09:50')])[0] == 'ng'
    assert K.job_state(mt, jst('2026-12-31T12:00'), [])[0] == 'ng'
    assert K.job_state(mt, jst('2026-12-31T23:30'), [])[0] == 'ok'          # 夜は見ない


def test_ci_on_main():
    assert K.ci_state([run('2026-12-31T14:39', 'failure', event='push', sha='50cd4014abc')]) == ('ng', '直近の main のテストが失敗（50cd401）')
    assert K.ci_state([run('2026-12-31T15:00', 'success', event='push'), run('2026-12-31T14:39', 'failure', event='push')])[0] == 'ok'
    assert K.ci_state([run('2026-12-31T15:00', 'failure', event='pull_request', branch='claude/x'),
                       run('2026-12-31T14:00', 'failure', event='push', branch='claude/x')])[0] == 'ok'   # PR・ほかのブランチは見ない
    assert K.ci_state([run('2026-12-31T15:00', None, event='push', status='in_progress'),
                       run('2026-12-31T14:39', 'failure', event='push')])[0] == 'ng'   # 走っている回は、終わるまで前の結果


def test_jobs_status_keeps_going_when_one_list_fails():
    now = jst('2026-12-31T12:00')
    good = [run('2026-12-31T11:55'), run('2026-12-31T07:30', title='Daily X post morning')]

    def runs_of(wf):
        if wf == 'championships.yml':
            raise OSError('down')
        if wf == K.CI_WORKFLOW:
            return [run('2026-12-31T11:00', event='push')]
        return [dict(r, created_at=r['created_at']) for r in good] + [run('2026-12-31T08:30', title='Daily X post morning')]
    items = K.jobs_status(now, runs_of)
    assert len(items) == len(K.JOBS) + 1 and items[-1]['job'] == 'main のテスト'
    by = {x['job']: x for x in items}
    assert by['タイトル記録']['state'] == 'warn' and '読めません' in by['タイトル記録']['detail']
    assert by['節間データ']['state'] == 'ok' and by['X の原稿（朝）']['state'] == 'ok'


def test_monitor_check_and_watchdog_label(tmp_path):
    src = site(tmp_path, {1: race(1, hm(20), exhibit=False, odds_at=hm(-1))})
    assert check(M.evaluate(src, NOW), 'jobs')['state'] == 'skip'           # 外から（鍵なし）は見ない
    items = [{'job': '成績の取り込み', 'state': 'ng', 'detail': '06:15 の分がまだ成功していない（130分）'},
             {'job': '節間データ', 'state': 'warn', 'detail': '最後の成功から50分'}, {'job': 'main のテスト', 'state': 'ok', 'detail': ''}]
    c = check(M.evaluate(src, NOW, run={'jobs': items}), 'jobs')
    assert c['state'] == 'ng' and '成績の取り込み（06:15 の分' in c['detail'] and '節間データ' in c['detail']
    assert check(M.evaluate(src, NOW, run={'jobs': items[1:]}), 'jobs')['state'] == 'warn'
    assert check(M.evaluate(src, NOW, run={'jobs': items[2:]}), 'jobs')['state'] == 'ok'
    js = (ROOT / 'update-watchdog/src/delay.mjs').read_text(encoding='utf-8')
    labels = dict(re.findall(r"(\w+):'([^']+)'", js[js.index('export const LABELS'):js.index('};', js.index('export const LABELS'))]))
    for cid, name in M.LABELS.items():
        assert labels.get(cid) == name, cid                                  # 外の見張りが通知に使う名前（無い項目は通知しない）


def test_jobs_record_is_cached_for_ten_minutes(tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'MONITOR_DIR', tmp_path)
    sys.path.insert(0, str(ROOT / 'tools'))
    import update_chain
    calls = []

    def fake_api(path, method='GET', body=None):
        calls.append(path)
        return {'workflow_runs': []}
    monkeypatch.setattr(update_chain, 'api', fake_api)
    now = jst('2026-12-31T12:00')
    first = M.jobs_record(now)
    assert len(first) == len(K.JOBS) + 1 and len(calls) == len({j.workflow for j in K.JOBS}) + 1   # 同じワークフローは1回だけ読む…
    n = len(calls)
    assert M.jobs_record(now) == first and len(calls) == n                   # 10分以内は読み直さない
    d = json.loads((tmp_path / 'jobs.json').read_text())
    d['at'] = time.time() - 700
    (tmp_path / 'jobs.json').write_text(json.dumps(d))
    M.jobs_record(now)
    assert len(calls) > n
    monkeypatch.setattr(update_chain, 'api', lambda *a, **k: (_ for _ in ()).throw(OSError('down')))
    (tmp_path / 'jobs.json').unlink()
    items = M.jobs_record(now)                                               # 一覧が読めなくても、判定は「読めません」で返る
    assert items and all(x['state'] == 'warn' for x in items)


def test_jobs_record_stops_reading_after_the_time_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'MONITOR_DIR', tmp_path)
    monkeypatch.setattr(M, 'JOBS_READ_SEC', -1)                              # もう時間切れ
    sys.path.insert(0, str(ROOT / 'tools'))
    import update_chain
    calls = []
    monkeypatch.setattr(update_chain, 'api', lambda path, *a, **k: calls.append(path) or {'workflow_runs': []})
    items = M.jobs_record(jst('2026-12-31T12:00'))
    assert calls == [] and all(x['state'] == 'warn' and '読めません' in x['detail'] for x in items)
