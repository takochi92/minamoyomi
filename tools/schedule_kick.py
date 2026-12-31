"""update-races の中から、ほかのワークフローの定期実行を起動する（GitHub の schedule の遅れ対策）。

このリポジトリでは GitHub の schedule が大きく遅れる（2026-12-24〜31 の調べ）。
- 1日1〜2回の仕事は、予定より4〜7時間遅れて起動していた（朝 6:15 の成績取り込みが 10:20 ごろ、朝 8:13 の X 原稿が 12:00 ごろ）。
- 15分おきの節間データ（meetings）は、1日2〜3回しか起動しなかった（予定は1日61回）。
- 朝の仕事が昼のレース中にコミットするので、update-races が全ページを作り直し、公開が止まる時間ができていた。

update-races は自分で次をつなぐので、日本時間 7:00〜22:59 と 0:00〜1:59 は確実に動く。その中から、予定の時刻を
過ぎてもまだ起動していない仕事を起動する。schedule はそのまま残す（予備）。

- 1日○回の仕事：予定の時刻から5分たって、その時刻より後に起動した回がなければ起動する（予定から8時間まで）
- 15分おきの仕事：前の回の起動から15分たっていたら起動する
- その仕事の回が待ち・実行中なら起動しない（二重に起動しない）
- 選手データベース（database）は、成績の取り込み（history）が終わってから
- コミットで全ページの作り直しになる仕事（history・database・championships・odds-backfill）は、schedule の回が遅れて
  動いたとき、ここから起動した回がもう済んでいれば何もしないで終わる（--guard。各ワークフローの最初のジョブ）

環境変数：GITHUB_TOKEN（actions: write）、GITHUB_REPOSITORY
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

try:
    from tools.update_chain import api, parse
except ImportError:  # python tools/schedule_kick.py で動かしたとき
    from update_chain import api, parse

JST = timezone(timedelta(hours=9))
GRACE = 5 * 60            # 予定の時刻から5分は schedule を待つ
LATEST = 8 * 3600         # 予定から8時間を過ぎたら、その回はあきらめる（次の予定にまかせる）
STALE_WAIT = 60 * 60      # 1時間以上始まらない「待ち」は数えない（ゴースト）
WAITING = ('queued', 'pending', 'waiting', 'requested')


@dataclass(frozen=True)
class Job:
    workflow: str
    at: tuple[str, ...] = ()            # 日本時間の予定の時刻（1日○回の仕事）
    every: int = 0                      # 分（○分おきの仕事）
    hours: tuple[int, int] = (0, 24)    # ○分おきの仕事を動かす時間（日本時間・終わりは含まない）
    inputs: dict = field(default_factory=dict)
    after: str = ''                     # 同じ日に先に終わっているべき仕事
    fallback: tuple[str, ...] = ()      # 予備の時刻（ここからは起動しない。schedule の回は、その日の最初の回が済んでいれば止める）
    guard: bool = False                 # schedule の回が遅れて動いたとき、ここから起動した回が済んでいれば止める（コミットで全ページの作り直しになる仕事）


# 予定の時刻は各ワークフローの cron と同じ（tests/test_schedule_kick.py で突き合わせる）
JOBS = (
    Job('odds-backfill.yml', at=('01:00',), guard=True),
    Job('next-meetings.yml', at=('03:23', '15:23')),
    Job('history.yml', at=('06:15',), guard=True),
    Job('database.yml', at=('06:45',), fallback=('13:45',), after='history.yml', guard=True),
    Job('championships.yml', at=('07:20',), guard=True),
    Job('daily-x.yml', at=('08:13',), inputs={'slot': 'morning'}),
    Job('daily-x.yml', at=('21:43',), inputs={'slot': 'evening'}),
    Job('tenkai-forward.yml', at=('13:47', '22:47')),
    Job('meetings.yml', every=15, hours=(7, 23)),
)


def last_slot(job: Job, now: datetime) -> datetime | None:
    """いま起動を考える予定の時刻（予定から5分〜8時間のうち、一番新しいもの）。なければ None"""
    t = now.astimezone(JST)
    best = None
    for day in (t.date() - timedelta(days=1), t.date()):
        for hm in job.at:
            h, m = map(int, hm.split(':'))
            slot = datetime(day.year, day.month, day.day, h, m, tzinfo=JST)
            if GRACE <= (t - slot).total_seconds() < LATEST and (best is None or slot > best):
                best = slot
    return best


def busy(runs: list[dict], now: datetime) -> bool:
    for run in runs:
        status = run.get('status')
        if status == 'in_progress':
            return True
        if status in WAITING and now.timestamp() - parse(run['created_at']) < STALE_WAIT:
            return True
    return False


def slot_of(run: dict) -> str | None:
    """daily-x の回が朝・夜のどちらか。一覧には入力が出ないので、回の名前（run-name）で見分ける"""
    words = (run.get('display_title') or '').split()
    return next((w for w in ('morning', 'evening', 'feature') if w in words), None)


def started_since(runs: list[dict], since: datetime, inputs: dict) -> bool:
    """その時刻より後に起動した回があるか。slot のある仕事（daily-x）は、同じ slot の回だけ数える"""
    for run in runs:
        if parse(run['created_at']) < since.timestamp():
            continue
        if not inputs.get('slot') or slot_of(run) == inputs['slot']:
            return True
    return False


def decide(job: Job, now: datetime, runs: list[dict], before: list[dict] | None = None) -> str:
    """'dispatch' か 'skip-…'。runs はその仕事の最近の回（新しい順）、before は after の仕事の最近の回"""
    if job.every:
        if not job.hours[0] <= now.astimezone(JST).hour < job.hours[1]:
            return 'skip-hours'
        if busy(runs, now):
            return 'skip-busy'
        if any(now.timestamp() - parse(r['created_at']) < job.every * 60 - 30 for r in runs):
            return 'skip-recent'
        return 'dispatch'
    slot = last_slot(job, now)
    if slot is None:
        return 'skip-hours'
    if busy(runs, now):
        return 'skip-busy'
    if started_since(runs, slot, job.inputs):
        return 'skip-done'
    if before is not None:
        first = next((j for j in JOBS if j.workflow == job.after), None)
        first_slot = last_slot(first, now) if first else None
        if first_slot is not None and first_slot <= slot:
            if busy(before, now) or not any(r.get('status') == 'completed' and parse(r['created_at']) >= first_slot.timestamp() for r in before):
                return 'skip-after'
    return 'dispatch'


def guard(workflow: str, now: datetime, runs: list[dict], run_id: str) -> bool:
    """schedule で起動した回を止めるか。その回の予定の時刻（database は、その日の最初の予定）より後に、
    ほかの回が起動して成功していれば止める"""
    jobs = [j for j in JOBS if j.workflow == workflow and j.guard]
    if not jobs:
        return False
    t = now.astimezone(JST)
    slots = []
    for day in (t.date() - timedelta(days=1), t.date()):
        for j in jobs:
            times = sorted(j.at + j.fallback)
            for hm in times:
                h, m = map(int, hm.split(':'))
                slot = datetime(day.year, day.month, day.day, h, m, tzinfo=JST)
                if slot <= t:
                    first = times[0].split(':')
                    slots.append((slot, datetime(day.year, day.month, day.day, int(first[0]), int(first[1]), tzinfo=JST)))
    if not slots:
        return False
    _, since = max(slots)
    for run in runs:
        if str(run.get('id')) == str(run_id) or parse(run['created_at']) < since.timestamp():
            continue
        if run.get('conclusion') == 'success':          # 同じワークフローの回は順番待ちになるので、実行中の回とは重ならない
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    now = datetime.now(timezone.utc)
    if argv[:1] == ['--guard']:
        # schedule の回だけ調べる。読めなければ止めない（今までどおり動く）
        workflow, skip = argv[1], False
        if os.environ.get('GITHUB_EVENT_NAME') == 'schedule':
            try:
                runs = api(f'/actions/workflows/{workflow}/runs?per_page=15')['workflow_runs']
                skip = guard(workflow, now, runs, os.environ.get('GITHUB_RUN_ID', ''))
            except Exception as error:
                print('schedule-guard: error', type(error).__name__, file=sys.stderr)
        print(f'skip={"true" if skip else "false"}')
        print('schedule-guard:', workflow, 'skip' if skip else 'run', file=sys.stderr)
        return 0
    cache: dict[str, list[dict]] = {}

    def runs_of(workflow: str) -> list[dict]:
        if workflow not in cache:
            cache[workflow] = api(f'/actions/workflows/{workflow}/runs?per_page=15')['workflow_runs']
        return cache[workflow]

    for job in JOBS:
        name = job.workflow + (f' {job.inputs}' if job.inputs else '')
        if not job.every and last_slot(job, now) is None:
            continue
        if job.every and not job.hours[0] <= now.astimezone(JST).hour < job.hours[1]:
            continue
        try:
            decision = decide(job, now, runs_of(job.workflow), runs_of(job.after) if job.after else None)
            if decision == 'dispatch':
                body = {'ref': 'main', **({'inputs': job.inputs} if job.inputs else {})}
                api(f'/actions/workflows/{job.workflow}/dispatches', 'POST', body)
                cache.pop(job.workflow, None)
            print('schedule-kick:', name, decision)
        except Exception as error:  # 1つ失敗しても、ほかの仕事は続ける
            print('schedule-kick:', name, 'error', type(error).__name__)
    return 0


if __name__ == '__main__':
    sys.exit(main())
