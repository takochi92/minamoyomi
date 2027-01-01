"""速いデータ取り込み（2026-12-30・delay-audit-1229 の次工程）
① 速い経路（tools/fast_loop.py）② 結果を締切5分後から ③（test_tenji_speed.py）④ 全ページ生成が長い回の対策（build_cache）"""
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from scraper import build_cache, run
from scraper.build_cache import BuildCache
from tools import delay_monitor as M
from tools import fast_loop as F

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))


def site(root):
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(output_root=root, files={}, bins={}, _streamed=set(), racers={})


# ---------------------------------------------------------------- ④ 作り直しの時間の上限（前の版のまま出す）
def _archive(s, text):
    p = s.output_root / 'data/players/1.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name('1.json.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(p)   # 書き出しは置き換え（race_archive._replace と同じ）
    return ['data/players/1.json']


def test_rebuild_budget_keeps_previous_version_and_retries_later(tmp_path):
    out = site(tmp_path / 'out')
    BuildCache(tmp_path / 'c', 'rev-1').phase(out, 'archive-players', [], lambda: time.sleep(0.3) or _archive(out, 'old'), archive=True)
    manifest = json.loads((tmp_path / 'c/archive-players/manifest.json').read_text())
    assert manifest['seconds'] >= 0.2                                            # 作り直しにかかった時間を残す
    # 入力が変わったが、この回の上限（0秒）では作り直せない：前の版を出し、鍵は書き換えない
    fast = BuildCache(tmp_path / 'c', 'rev-2', rebuild_budget=0)
    s2 = site(tmp_path / 'out2')
    fast.phase(s2, 'archive-players', [], lambda: pytest.fail('must not rebuild within budget 0'), archive=True)
    assert fast.stale == 1 and fast.hits == 0 and not fast.changed
    assert (s2.output_root / 'data/players/1.json').read_text() == 'old'
    assert json.loads((tmp_path / 'c/archive-players/manifest.json').read_text())['key'] == manifest['key']
    # 上限が足りる回（上限なし＝今まで通り）は作り直す
    full = BuildCache(tmp_path / 'c', 'rev-2')
    s3 = site(tmp_path / 'out3')
    full.phase(s3, 'archive-players', [], lambda: _archive(s3, 'new'), archive=True)
    assert full.misses == 1 and full.changed and (s3.output_root / 'data/players/1.json').read_text() == 'new'


def test_rebuild_budget_rebuilds_when_estimate_fits_and_spends_budget(tmp_path):
    out = site(tmp_path / 'out')
    BuildCache(tmp_path / 'c', 'rev-1').phase(out, 'p', [], lambda: _archive(out, 'old'), archive=True)
    cache = BuildCache(tmp_path / 'c', 'rev-2', rebuild_budget=60)
    s2 = site(tmp_path / 'o2')
    cache.phase(s2, 'p', [], lambda: _archive(s2, 'new'), archive=True)
    assert cache.misses == 1 and cache.budget < 60                          # 見込み（前の時間）が上限の内なら作り直す


def test_missing_entry_is_built_even_with_zero_budget(tmp_path):
    cache = BuildCache(tmp_path / 'c', 'rev', rebuild_budget=0)
    out = site(tmp_path / 'out')
    cache.phase(out, 'p', [], lambda: _archive(out, 'x'), archive=True)
    assert cache.misses == 1                                                # 使い回せる前の版がなければ作る


def test_archive_outputs_are_hardlinked_not_copied(tmp_path):
    out = site(tmp_path / 'out')
    BuildCache(tmp_path / 'c', 'r').phase(out, 'p', [], lambda: _archive(out, 'x'), archive=True)
    assert os.path.samefile(tmp_path / 'c/p/files/data/players/1.json', out.output_root / 'data/players/1.json')


def test_validated_marker_skips_rehash_only_within_the_same_run(tmp_path, monkeypatch):
    out = site(tmp_path / 'out')
    BuildCache(tmp_path / 'c', 'r').phase(out, 'p', [], lambda: _archive(out, 'abc'), archive=True)
    monkeypatch.setenv('GITHUB_RUN_ID', '77')
    BuildCache(tmp_path / 'c', 'r').phase(out, 'p', [], lambda: pytest.fail('hit'), archive=True)
    key = json.loads((tmp_path / 'c/p/manifest.json').read_text())['key']
    assert (tmp_path / 'c/p/validated').read_text() == key + ':77-1'
    cached = tmp_path / 'c/p/files/data/players/1.json'
    cached.write_text('xyz', encoding='utf-8')                               # 同じ長さで中身が壊れた（出力とも同じファイル）
    monkeypatch.setenv('GITHUB_RUN_ID', '78')                                # 別の実行：印は使えない → 中身を確かめて作り直す
    calls = []
    o2 = site(tmp_path / 'o2')
    BuildCache(tmp_path / 'c', 'r').phase(o2, 'p', [], lambda: calls.append(1) or _archive(o2, 'abc'), archive=True)
    assert calls == [1]


def test_rebuild_removes_validated_marker_before_producing(tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_RUN_ID', '5')
    out = site(tmp_path / 'out')
    BuildCache(tmp_path / 'c', 'r1').phase(out, 'p', [], lambda: _archive(out, 'a'), archive=True)
    BuildCache(tmp_path / 'c', 'r1').phase(out, 'p', [], lambda: None, archive=True)
    assert (tmp_path / 'c/p/validated').exists()
    seen = []

    def produce():
        seen.append((tmp_path / 'c/p/validated').exists())
        return _archive(out, 'b')
    BuildCache(tmp_path / 'c', 'r2').phase(out, 'p', [], produce, archive=True)
    assert seen == [False]                                                  # 作り直しの間は印がない（途中で落ちても次は確かめる）


def test_finish_removes_unused_archive_entries(tmp_path):
    (tmp_path / 'c/archive-assets/files').mkdir(parents=True)               # 前の1つの入れ物
    (tmp_path / 'c/archive-races-202001/files').mkdir(parents=True)
    (tmp_path / 'c/racers').mkdir(parents=True)
    cache = BuildCache(tmp_path / 'c', 'r')
    out = site(tmp_path / 'out')
    cache.phase(out, 'archive-players', [], lambda: _archive(out, 'a'), archive=True)
    cache.finish()
    assert sorted(p.name for p in (tmp_path / 'c').iterdir()) == ['archive-players', 'racers']


def _git(cwd, *a):
    subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True)


def test_archive_revisions_follow_only_their_own_inputs(tmp_path):
    for name in ('history/202611.jsonl.gz', 'history/202612.jsonl.gz', 'scraper/database/races/202612.jsonl.gz',
                 'scraper/database/player_history/4001.json.gz', 'scraper/race_archive.py', 'scraper/sitegen.py',
                 'scraper/model_report.json', 'scraper/motor.json.gz'):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(name)
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x')
    a = build_cache.archive_revisions(tmp_path)
    base = (a['players'], a['month']('202611'), a['month']('202612'))
    # 書き出しに関係のない変更（オッズの後埋め・コース別成績のモーター・ほかのページのコード）では変わらない
    for name in ('scraper/model_report.json', 'scraper/motor.json.gz', 'scraper/sitegen.py'):
        (tmp_path / name).write_text('changed')
    b = build_cache.archive_revisions(tmp_path)
    assert (b['players'], b['month']('202611'), b['month']('202612')) == base
    # 今月の結果が変わったら今月だけ
    (tmp_path / 'history/202612.jsonl.gz').write_text('new month')
    c = build_cache.archive_revisions(tmp_path)
    assert c['players'] == base[0] and c['month']('202611') == base[1] and c['month']('202612') != base[2]
    # 書き出しのコードが変わったら全部
    (tmp_path / 'scraper/race_archive.py').write_text('new code')
    d = build_cache.archive_revisions(tmp_path)
    assert d['players'] != base[0] and d['month']('202611') != base[1]


def test_race_archive_writes_by_replacing(tmp_path):
    import gzip
    from scraper import race_archive
    base = tmp_path / 'db'
    (base / 'player_history').mkdir(parents=True)
    with gzip.open(base / 'player_history/4001.json.gz', 'wt') as f:
        f.write('[1]')
    out = tmp_path / 'out'
    (out / 'data/players').mkdir(parents=True)
    old = out / 'data/players/4001.json'
    old.write_text('old')
    link = tmp_path / 'cache-copy'
    os.link(old, link)                                                       # 前の生成の再利用データとハードリンク
    assert race_archive.write_players(out, base) == ['data/players/4001.json']
    assert old.read_text() == '[1]' and link.read_text() == 'old'           # その場で書き換えない（再利用データを壊さない）


# ---------------------------------------------------------------- ② 結果・詳細展示
class Fetch:
    def __init__(self):
        self.calls, self.exhausted, self.count = [], False, 0

    def __getattr__(self, name):
        def call(*a, **k):
            self.calls.append(name)
            return ''
        return call


def test_result_window_starts_five_minutes_after_deadline():
    assert run.RESULT_AFTER_MIN == 5 and run.RESULT_MAX_TRIES >= 20         # 公式は締切の5.2〜6.3分後。速い経路で読み直しが短い間隔になった


def test_previous_day_retry_limit_matches_premium():
    from scraper import premium_motor
    assert run.LATE_MAX_TRIES == premium_motor.RESULT_TRIES_LIMIT == 12      # 夜の集計が「そろった」とみなす回数と同じ


def test_complete_oriten_is_not_read_again(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'DATA', tmp_path)
    boats = [{'frame': i, 'toban': str(4000 + i), 'name': f'選手{i}'} for i in range(1, 7)]
    p = tmp_path / 'races/20261230/1701.json'
    p.parent.mkdir(parents=True)
    oriten = {'items': ['一周'], 'rows': {str(i): [36.0] for i in range(1, 7)}}
    p.write_text(json.dumps({'date': '20261230', 'jcd': '17', 'venue': '宮島', 'rno': 1, 'deadline': '12:00',
                             'racelist': {'boats': boats}, 'oriten': oriten}, ensure_ascii=False), encoding='utf-8')
    bi = {'boats': [{'frame': i, 'exhibit_time': 6.7} for i in range(1, 7)], 'exhibition_done': True}
    f = Fetch()
    monkeypatch.setattr(run, 'predict', lambda *a, **k: {'stage': '直前', 'bets': {'main': [], 'sub': []}, 'p3': [],
                                                        'confidence': {'label': '-', 'level': 0}})
    try:
        run.process_race(f, '20261230', {'jcd': '17', 'name': '宮島'}, {'rno': 1, 'deadline': '12:00'},
                         datetime(2026, 12, 30, 11, 50, tzinfo=JST), before_info=bi)
    except Exception:
        pass   # この試しでは予想より後（オッズなど）は見ない
    assert 'oriten' not in f.calls and 'beforeinfo' not in f.calls          # 6艇そろった詳細展示・もう読んだ直前情報は読まない


# ---------------------------------------------------------------- ① 速い経路
def idx(*deadlines, result=False):
    return {'date': '20261230', 'venues': [{'jcd': '17', 'races': [{'rno': i + 1, 'deadline': d, **({'result': '1-2-3'} if result else {})}
                                                                for i, d in enumerate(deadlines)]}]}


def test_racing_now_window():
    now = datetime(2026, 12, 30, 12, 0, tzinfo=JST)
    assert F.racing_now(idx('12:30'), now, 12)
    assert F.racing_now(idx('11:40'), now, 12)                              # 締切20分後・結果まだ
    assert not F.racing_now(idx('11:40', result=True), now, 12)
    assert not F.racing_now(idx('14:00'), now, 12)                          # 2時間先だけ
    assert not F.racing_now({}, now, 12)


def test_rebuild_budget_keeps_the_job_short():
    started = 1_000_000
    env = {'UPDATE_STARTED': str(started)}
    assert F.rebuild_budget(env, now=started + 38 * 60) > F.rebuild_budget(env, now=started + 42 * 60)   # 回の終わりに近いほど小さい
    assert F.rebuild_budget(env, now=started + 45 * 60) == 30                # 終わりのほうは最小だけ
    assert F.rebuild_budget(env, now=started + 60) == F.REBUILD_MAX <= 13 * 60 - 60   # 回が長くても、生成の手順の打ち切りより前
    assert F.rebuild_budget({}, now=started) == 900                          # 回の外（手元）は今まで通り


def test_main_uses_legacy_steps_without_racing_or_cloudflare(tmp_path, monkeypatch):
    out = tmp_path / 'out'
    monkeypatch.setattr(F, 'ROOT', tmp_path)
    (tmp_path / 'site/data').mkdir(parents=True)
    (tmp_path / 'site/data/index.json').write_text(json.dumps(idx('03:00')))
    assert F.main({'GITHUB_OUTPUT': str(out), 'CLOUDFLARE_API_TOKEN': 'x', 'CF_PROJECT_NAME': 'p'}) == 0
    assert 'mode=legacy' in out.read_text()
    out.unlink()
    assert F.main({'GITHUB_OUTPUT': str(out)}) == 0
    assert 'mode=legacy' in out.read_text()


class FakeRunner:
    """子の代わり。種類ごとに少しだけ待つ（取得と公開が重なるかを、本物の時計で見る）"""
    def __init__(self, fetch=0.12, generate=0.06, deploy=0.03, wrangler_rc=0):
        self.log, self.lock = [], __import__('threading').Lock()
        self.fetch, self.generate, self.deploy, self.wrangler_rc = fetch, generate, deploy, wrangler_rc
        self.active = set()
        self.overlap = 0

    def __call__(self, cmd, label, env=None, timeout=None):
        kind = ('npm' if cmd[0] == 'npm' else 'fetch' if 'scraper.run' in cmd else 'sitegen' if 'scraper.sitegen' in cmd
                else 'dist' if 'tools/deploy_site.py' in cmd else 'monitor' if 'tools.delay_monitor' in cmd
                else 'commit' if cmd[0] == 'bash' else 'kick' if 'tools/schedule_kick.py' in cmd else 'wrangler')
        with self.lock:
            self.log.append((kind, time.time(), env or {}))
            if kind == 'fetch' and 'publish' in self.active or kind == 'sitegen' and 'fetch' in self.active:
                self.overlap += 1
            self.active.add('fetch' if kind == 'fetch' else 'publish')
        time.sleep({'fetch': self.fetch, 'sitegen': self.generate, 'wrangler': self.deploy}.get(kind, 0.005))
        with self.lock:
            self.active.discard('fetch' if kind == 'fetch' else 'publish')
        if kind == 'npm':
            return 0, 0.0
        if kind == 'wrangler':
            return self.wrangler_rc, self.deploy
        return 0, 0.1


def loop_env(**kw):
    env = {'UPDATE_STARTED': str(int(time.time())), 'FAST_LOOP_MINUTES': '0.04', 'FAST_JOB_LIMIT_MINUTES': '0.08',
           'FAST_FINAL_MINUTES': '0.004', 'FAST_MIN_PERIOD': '0.15', 'FAST_COMMIT_EVERY': '0.3', 'FAST_FETCH_BUDGET': '1',
           'FAST_PUBLISH_GUESS': '0.3',
           'CF_PROJECT_NAME': 'teilog', 'GITHUB_OUTPUT': '/dev/null'}
    env.update(kw)
    return env


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(F, 'STATE', tmp_path / 'state')
    monkeypatch.setattr(F, 'RECORD', tmp_path / 'monitor/fast.json')
    monkeypatch.setattr(F, 'WRANGLER_DIR', tmp_path / 'wrangler')
    monkeypatch.setattr(F, 'DATA', tmp_path / 'site' / 'data')   # 公開の始めに固めるデータ（本物の site/data は使わない）


def test_loop_overlaps_publish_with_next_fetch_and_ends_with_a_fetch(quiet):
    fake = FakeRunner()
    loop = F.Loop(loop_env(), runner=fake)
    assert loop.run() == 0
    kinds = [k for k, _, _ in fake.log if k not in ('npm', 'monitor', 'dist', 'commit')]
    assert kinds[0] == 'fetch'
    # 最後は取得（そのデータはこのあとの手順で出る）：取得は公開より1回多く、最後の取得は最後の生成より後に始まる
    assert kinds.count('fetch') == kinds.count('sitegen') + 1 == len(loop.cycles) + 1
    assert max(t for k, t, _ in fake.log if k == 'fetch') > max(t for k, t, _ in fake.log if k == 'sitegen')
    assert len(loop.cycles) >= 2 and fake.overlap >= 1                       # 公開と次の取得を重ねた
    fetch_starts = [t for k, t, _ in fake.log if k == 'fetch']
    assert all(b - a >= 0.14 for a, b in zip(fetch_starts, fetch_starts[1:]))   # 取得の開始どうしは最短の間隔をあける
    assert fetch_starts[-1] <= loop.loop_until + 0.05                        # 最後の取得は回の目安まで
    assert max(t for _, t, _ in fake.log) <= loop.job_limit - loop.final + 0.2
    gens = [e for k, _, e in fake.log if k == 'sitegen']
    assert all('SITEGEN_REBUILD_BUDGET' in e and 'GITHUB_OUTPUT' in e for e in gens)   # 作り直しの上限を渡す
    monitors = [e for k, _, e in fake.log if k == 'monitor']
    assert all(e.get('FAST_CYCLE_STARTED') for e in monitors)                # 見張りは1周の長さで見る
    assert all(c['data_at'] <= c['start'] for c in loop.cycles)
    assert [k for k, _, _ in fake.log].count('commit') >= 1                  # 途中のコミット（取得も公開も止まっている間）
    rec = loop.report('fast')
    assert rec['cycles'] and rec['fetches'] and F.RECORD.exists()


def test_loop_kicks_scheduled_jobs_during_a_long_run(quiet):
    # 回を40分にしたので、15分おきの仕事（節間データ）の起動を回の終わりまで待たせない。main の回・トークンあり・止めていないときだけ
    main = dict(GITHUB_TOKEN='t', GITHUB_REF='refs/heads/main', FAST_KICK_EVERY='0.1')
    fake = FakeRunner()
    loop = F.Loop(loop_env(**main), runner=fake)
    assert loop.run() == 0
    kicks = [t for k, t, _ in fake.log if k == 'kick']
    assert kicks and all(b - a >= 0.1 for a, b in zip(kicks, kicks[1:]))
    assert kicks[0] - [t for k, t, _ in fake.log if k == 'fetch'][0] >= 0.09   # 前の回の最後で呼んだばかりなので、すぐには呼ばない
    for off in (dict(main, SCHEDULE_KICK='off'), dict(main, GITHUB_REF='refs/heads/x'), dict(main, GITHUB_TOKEN='')):
        fake = FakeRunner()
        F.Loop(loop_env(**off), runner=fake).run()
        assert not [k for k, _, _ in fake.log if k == 'kick']


def test_loop_without_wrangler_fetches_once_and_leaves_publishing_to_the_job(quiet):
    fake = FakeRunner()

    def no_npm(cmd, label, env=None, timeout=None):
        if cmd[0] == 'npm':
            return 1, 0.0
        return fake(cmd, label, env, timeout)
    loop = F.Loop(loop_env(), runner=no_npm)
    assert loop.run() == 0 and len(loop.fetches) == 1 and not loop.cycles


def test_failed_deploy_does_not_stop_the_loop(quiet):
    fake = FakeRunner(wrangler_rc=1)
    loop = F.Loop(loop_env(), runner=fake)
    assert loop.run() == 0                                                  # 取得はできた：このあとの手順が出す
    assert not loop.cycles and any('wrangler' in e for e in loop.errors)


def test_pending_rebuild_ends_the_loop_early_to_leave_room():
    loop = F.Loop({'UPDATE_STARTED': '1000000'}, clock=lambda: 1_000_000 + 200)
    normal = loop.last_fetch_by()
    loop.pending_rebuild = 300
    assert loop.last_fetch_by() < normal                                    # 最後の生成で作り直す時間を残す
    assert loop.last_fetch_by() >= loop.started + 240


# ---------------------------------------------------------------- 見張り
def test_monitor_measures_fast_cycle_not_whole_job(tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'MONITOR_DIR', tmp_path)
    (tmp_path / 'run-fast.json').write_text(json.dumps({'requests': 50, 'errors': 0, 'exhausted': True}))
    now = datetime(2026, 12, 30, 12, 0, tzinfo=JST)
    env = {'UPDATE_STARTED': str(int(now.timestamp()) - 14 * 60), 'FAST_CYCLE_STARTED': str(int(now.timestamp()) - 150)}
    rec = M.run_record(env, now)
    assert rec['requests'] == 50 and rec['cycle_started']
    (tmp_path / 'site/data').mkdir(parents=True)
    (tmp_path / 'site/data/index.json').write_text(json.dumps({'date': '20261230', 'venues': []}))
    rep = M.evaluate(M.Local(tmp_path / 'site'), now, run=rec)
    c = next(x for x in rep['checks'] if x['id'] == 'run_duration')
    assert c['state'] == 'ok' and '速い経路' in c['detail']                   # 回全体は14分でも、1周は2.5分


def test_update_workflow_runs_fast_loop_with_fallback():
    y = (ROOT / '.github/workflows/update.yml').read_text(encoding='utf-8')
    assert "vars.FAST_LOOP != 'off'" in y                                    # 止めるスイッチ
    assert y.count("steps.fast.outputs.mode != 'fast'") >= 5                 # 使わなかった回は今までの手順
    assert y.count('SITEGEN_REBUILD_BUDGET=$(python tools/fast_loop.py --rebuild-budget)') == 2
    assert "steps.fast.outputs.cache_changed == 'true'" in y
    i = y.index('tools/fast_loop.py')
    assert y.index('actions/cache/restore@v4') < i < y.index('データをコミット') < y.index('scraper.sitegen --cache-dir .cache/sitegen\n', y.index('データをコミット'))


def test_archive_month_list_comes_from_git_even_when_sparse(tmp_path, monkeypatch):
    """GitHub の checkout は scraper/database/races/ を外している。月の一覧をファイルから作ると古い月が抜ける"""
    for name in ('history/202611.jsonl.gz', 'scraper/database/races/200501.jsonl.gz', 'scraper/database/races/202611.jsonl.gz',
                 'scraper/database/player_history/4001.json.gz', 'scraper/race_archive.py'):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(name)
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x')
    subprocess.run(['git', 'sparse-checkout', 'set', '--no-cone', '--stdin'], cwd=tmp_path, check=True, capture_output=True,
                   input=b'/*\n!/scraper/database/player_history/\n!/scraper/database/races/\n')
    assert not (tmp_path / 'scraper/database/races/200501.jsonl.gz').exists()
    assert build_cache.archive_revisions(tmp_path)['months'] == ['202611', '200501']


def test_hydrate_runs_once_per_folder_in_one_generation(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setenv('SITEGEN_SPARSE', '1')
    monkeypatch.setattr(build_cache, '_HYDRATED', set())
    monkeypatch.setattr(build_cache.subprocess, 'run', lambda cmd, **k: calls.append(cmd[3:]))
    for _ in range(3):
        build_cache.hydrate(tmp_path, 'scraper/database/races')            # 作り直す月ごとに呼ばれる
    build_cache.hydrate(tmp_path, 'scraper/database/races', 'scraper/database/player_history')
    assert calls == [['/scraper/database/races/'], ['/scraper/database/player_history/']]
