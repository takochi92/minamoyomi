"""予定を過ぎた定期の仕事を update-races から起動する（2026-12-31）。
GitHub の schedule が4〜7時間遅れ、15分おきの節間データは1日2〜3回しか起動していなかった。"""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools import schedule_kick as K

ROOT = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))


def jst(text):
    return datetime.fromisoformat(text).replace(tzinfo=JST)


def run(status, created, title='', event='schedule'):
    return {'status': status, 'created_at': jst(created).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
            'display_title': title, 'event': event}


def job(workflow, inputs=None):
    return next(j for j in K.JOBS if j.workflow == workflow and (inputs is None or j.inputs == inputs))


HISTORY, DATABASE, MEETINGS = job('history.yml'), job('database.yml'), job('meetings.yml')
MORNING, EVENING = job('daily-x.yml', {'slot': 'morning'}), job('daily-x.yml', {'slot': 'evening'})


def test_daily_job_waits_five_minutes_then_runs_once():
    assert K.last_slot(HISTORY, jst('2026-12-31T06:19')) is None            # 予定 6:15 から5分は schedule を待つ
    assert K.decide(HISTORY, jst('2026-12-31T06:19'), []) == 'skip-hours'
    now = jst('2026-12-31T07:02')                                           # update-races が動き始めるのは 7:00
    assert K.last_slot(HISTORY, now) == jst('2026-12-31T06:15')
    assert K.decide(HISTORY, now, []) == 'dispatch'
    assert K.decide(HISTORY, now, [run('completed', '2026-12-30T10:40')]) == 'dispatch'      # きのうの遅れた回は数えない
    assert K.decide(HISTORY, now, [run('completed', '2026-12-31T06:40')]) == 'skip-done'     # schedule が間に合った
    assert K.decide(HISTORY, now, [run('in_progress', '2026-12-31T05:00')]) == 'skip-busy'
    assert K.decide(HISTORY, now, [run('queued', '2026-12-31T06:50')]) == 'skip-busy'
    assert K.decide(HISTORY, now, [run('queued', '2026-12-31T05:50')]) == 'dispatch'         # 1時間以上始まらない待ちは数えない
    assert K.decide(HISTORY, jst('2026-12-31T14:14'), []) == 'dispatch'
    assert K.decide(HISTORY, jst('2026-12-31T14:16'), []) == 'skip-hours'                    # 予定から8時間を過ぎた


def test_slot_across_midnight():
    tenkai = job('tenkai-forward.yml')
    assert K.last_slot(tenkai, jst('2027-01-01T00:30')) == jst('2026-12-31T22:47')
    assert K.decide(tenkai, jst('2027-01-01T00:30'), [run('completed', '2026-12-31T22:50')]) == 'skip-done'


def test_database_waits_for_history():
    now = jst('2026-12-31T07:05')
    assert K.decide(DATABASE, now, [], []) == 'skip-after'                                   # 成績の取り込みがまだ
    assert K.decide(DATABASE, now, [], [run('in_progress', '2026-12-31T07:01')]) == 'skip-after'
    assert K.decide(DATABASE, jst('2026-12-31T07:30'), [], [run('completed', '2026-12-31T07:01')]) == 'dispatch'
    assert K.decide(DATABASE, jst('2026-12-31T07:30'), [], [run('completed', '2026-12-30T10:40')]) == 'skip-after'
    # 13:45 は予備（schedule だけ）。ここからは起動しない
    assert K.decide(DATABASE, jst('2026-12-31T13:52'), [run('completed', '2026-12-31T07:30')],
                    [run('completed', '2026-12-31T07:01')]) == 'skip-done'


def test_daily_x_morning_and_evening_are_told_apart_by_run_name():
    morning_run = run('completed', '2026-12-31T08:20', 'Daily X post morning', 'workflow_dispatch')
    evening_run = run('completed', '2026-12-31T04:52', 'Daily X post evening')               # きのうの夜の回が遅れて動いた
    assert K.decide(MORNING, jst('2026-12-31T08:19'), [evening_run]) == 'dispatch'
    assert K.decide(MORNING, jst('2026-12-31T08:30'), [morning_run, evening_run]) == 'skip-done'
    assert K.decide(EVENING, jst('2026-12-31T21:50'), [morning_run]) == 'dispatch'          # 朝の回は夜の分に数えない
    assert K.decide(EVENING, jst('2026-12-31T21:50'), [run('completed', '2026-12-31T21:44', 'Daily X post feature', 'workflow_dispatch')]) == 'dispatch'
    assert K.decide(EVENING, jst('2026-12-31T21:55'), [run('completed', '2026-12-31T21:50', 'Daily X post evening', 'workflow_dispatch')]) == 'skip-done'


def test_meetings_every_fifteen_minutes_in_racing_hours():
    assert K.decide(MEETINGS, jst('2026-12-31T06:59'), []) == 'skip-hours'
    assert K.decide(MEETINGS, jst('2026-12-31T07:00'), []) == 'dispatch'
    assert K.decide(MEETINGS, jst('2026-12-31T12:00'), [run('completed', '2026-12-31T11:50')]) == 'skip-recent'
    assert K.decide(MEETINGS, jst('2026-12-31T12:05'), [run('completed', '2026-12-31T11:50')]) == 'dispatch'
    assert K.decide(MEETINGS, jst('2026-12-31T12:05'), [run('in_progress', '2026-12-31T11:58')]) == 'skip-busy'
    assert K.decide(MEETINGS, jst('2026-12-31T23:00'), []) == 'skip-hours'


# ワークフローは文字のまま読む（CI は requirements.txt と pytest だけ入れるので、PyYAML は使えない。12/31 #169 で CI が止まった）
def text(workflow):
    return (ROOT / '.github/workflows' / workflow).read_text(encoding='utf-8')


def block(src, header):
    """header の行（例 '  guard:'）の下の、それより深い字下げの行だけを返す"""
    lines = src.splitlines()
    start = next(i for i, line in enumerate(lines) if line.rstrip() == header)
    depth = len(header) - len(header.lstrip())
    out = []
    for line in lines[start + 1:]:
        if line.strip() and not line.lstrip().startswith('#') and len(line) - len(line.lstrip()) <= depth:
            break
        out.append(line)
    return '\n'.join(out)


def cron_times(workflow):
    """ワークフローの cron（UTC）を、日本時間の (時, 分) の集合にする"""
    out = set()
    for cron in re.findall(r"""^\s*-\s*cron:\s*['"]([^'"]+)['"]""", text(workflow), re.M):
        minute, hour = cron.split()[:2]
        def expand(f):
            vals = set()
            for part in f.split(','):
                a, _, b = part.partition('-')
                vals |= set(range(int(a), int(b or a) + 1))
            return vals
        for h in expand(hour):
            for m in expand(minute):
                out.add(((h + 9) % 24, m))
    return out


def test_slots_match_each_workflows_cron():
    by_workflow = {}
    for j in K.JOBS:
        by_workflow.setdefault(j.workflow, []).append(j)
    for workflow, jobs in by_workflow.items():
        dispatch = block(text(workflow), '  workflow_dispatch:')
        for j in jobs:
            for key in j.inputs:
                assert re.search(rf'^      {key}:\s*$', block(dispatch, '    inputs:'), re.M), (workflow, key)
        crons = cron_times(workflow)
        if any(j.every for j in jobs):
            (j,) = jobs
            assert {m for _, m in crons} == set(range(7, 60, j.every))
            assert {h for h, _ in crons} == set(range(*j.hours))
        else:
            slots = {tuple(map(int, t.split(':'))) for j in jobs for t in j.at + j.fallback}
            assert slots == crons, workflow


def test_workflows_are_wired():
    update = (ROOT / '.github/workflows/update.yml').read_text(encoding='utf-8')
    step = update[update.index('予定を過ぎた定期の仕事を起動'):update.index('python tools/schedule_kick.py')]
    assert 'continue-on-error: true' in step and 'timeout-minutes: 2' in step       # 失敗しても更新は止めない
    assert "vars.SCHEDULE_KICK != 'off'" in step                                   # 止める変数
    assert update.index('python tools/schedule_kick.py') < update.index('python tools/update_chain.py')
    daily = (ROOT / '.github/workflows/daily-x.yml').read_text(encoding='utf-8')
    name = re.search(r'^run-name: (.+)$', daily, re.M).group(1)
    assert "inputs.slot" in name and "'43 12 * * *' && 'evening'" in name and "|| 'morning'" in name
    assert '"43 12 * * *"' in daily                                                  # run-name の夜の cron と同じ


def test_main_dispatches_due_jobs_and_survives_errors(monkeypatch):
    now = jst('2026-12-31T07:30')
    calls = []

    def fake_api(path, method='GET', body=None):
        calls.append((method, path, body))
        if method == 'POST':
            return None
        if 'championships' in path:
            raise OSError('boom')                                                    # 1つ読めなくても、ほかは続ける
        if 'history' in path:
            return {'workflow_runs': [run('completed', '2026-12-31T07:01')]}
        return {'workflow_runs': []}

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(K, 'api', fake_api)
    monkeypatch.setattr(K, 'datetime', FakeDatetime)
    assert K.main([]) == 0
    posts = [(p, b) for m, p, b in calls if m == 'POST']
    assert ('/actions/workflows/database.yml/dispatches', {'ref': 'main'}) in posts
    assert len([p for p, _ in posts if 'database' in p]) == 1
    assert ('/actions/workflows/meetings.yml/dispatches', {'ref': 'main'}) in posts
    assert ('/actions/workflows/next-meetings.yml/dispatches', {'ref': 'main'}) in posts     # 3:23 の分（7:00 から起動できる）
    assert not any('history' in p for p, _ in posts)                                     # 7:01 に起動ずみ
    assert not any('championships' in p for p, _ in posts)
    assert not any('daily-x' in p for p, _ in posts)                                     # 8:13 はまだ
    assert ('/actions/workflows/odds-backfill.yml/dispatches', {'ref': 'main'}) in posts   # 1:00 の分（夜中に起動できなかった）
    assert not any('tenkai' in p for p, _ in posts)                                       # きのう 22:47 の分は8時間を過ぎた


def done(created, conclusion='success', rid=1):
    return dict(run('completed', created), conclusion=conclusion, id=rid)


def test_guard_stops_a_late_schedule_run_after_the_kicked_run():
    kicked = done('2026-12-31T07:02', rid=10)
    assert K.guard('history.yml', jst('2026-12-31T10:40'), [kicked], '99')            # 6:15 の回が 10:40 に遅れて動いた
    assert not K.guard('history.yml', jst('2026-12-31T06:16'), [], '99')              # 時間どおりの回は動く
    assert not K.guard('history.yml', jst('2026-12-31T10:40'), [done('2026-12-31T07:02', 'failure')], '99')   # 起動した回が失敗 → 動く
    assert not K.guard('history.yml', jst('2026-12-31T10:40'), [done('2026-12-30T07:02')], '99')            # きのうの回は数えない
    assert not K.guard('history.yml', jst('2026-12-31T10:40'), [done('2026-12-31T10:40', rid=99)], '99')   # 自分は数えない
    # 選手DB：13:45 の予備の回は、その日の 6:45 より後に成功した回があれば止める
    assert K.guard('database.yml', jst('2026-12-31T21:00'), [done('2026-12-31T07:30')], '99')
    assert not K.guard('database.yml', jst('2026-12-31T21:00'), [done('2026-12-31T06:00')], '99')
    assert K.guard('database.yml', jst('2027-01-01T00:30'), [done('2026-12-31T07:30')], '99')               # 日をまたいで遅れた
    assert K.guard('odds-backfill.yml', jst('2026-12-31T05:56'), [done('2026-12-31T01:05')], '99')
    assert K.guard('championships.yml', jst('2026-12-31T11:50'), [done('2026-12-31T07:26')], '99')
    assert not K.guard('meetings.yml', jst('2026-12-31T11:50'), [done('2026-12-31T11:49')], '99')            # guard のない仕事は止めない


def test_guard_command_prints_the_output_line(monkeypatch, capsys):
    monkeypatch.setattr(K, 'api', lambda path, method='GET', body=None: {'workflow_runs': [done('2026-12-31T07:02', rid=10)]})
    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return jst('2026-12-31T10:40').astimezone(tz)
    monkeypatch.setattr(K, 'datetime', FakeDatetime)
    monkeypatch.setenv('GITHUB_RUN_ID', '99')
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'schedule')
    assert K.main(['--guard', 'history.yml']) == 0
    assert capsys.readouterr().out == 'skip=true\n'
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'workflow_dispatch')                       # 手動・update-races からの回は調べない
    K.main(['--guard', 'history.yml'])
    assert capsys.readouterr().out == 'skip=false\n'
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'schedule')
    def broken(*a, **k):
        raise OSError('down')
    monkeypatch.setattr(K, 'api', broken)                                                # 読めなければ今までどおり動く
    K.main(['--guard', 'history.yml'])
    assert capsys.readouterr().out == 'skip=false\n'


def test_heavy_workflows_have_the_guard_job():
    for j in K.JOBS:
        src = text(j.workflow)
        jobs_src = block(src, 'jobs:')
        names = re.findall(r'^  ([A-Za-z0-9_-]+):\s*$', jobs_src, re.M)
        if not j.guard:
            assert 'guard' not in names
            continue
        g = block(jobs_src, '  guard:')
        assert "    if: github.event_name == 'schedule'" in g
        step = g[g.index('id: guard'):]
        assert 'continue-on-error: true' in step and f'--guard {j.workflow} >> "$GITHUB_OUTPUT"' in step
        assert re.search(r'^  actions: (read|write)', block(src, 'permissions:'), re.M)
        (main_job,) = [n for n in names if n != 'guard']
        body = block(jobs_src, f'  {main_job}:')
        assert '    needs: guard' in body
        assert "    if: ${{ !cancelled() && needs.guard.outputs.skip != 'true' }}" in body
