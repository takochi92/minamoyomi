"""速い経路（2026-12-30・本人指示「とにかく迅速なデータ取り込み」）。update の中で、締切が近いレースを約1.5〜2.5分おきに取得・公開する。

今まで（update 1回 約8.5分・回の間隔 中央値9分）：締切が近いレースは1回に1度しか取らず（先の取得）、残りの取得（約4分）の間は
公開が止まっていた。展示・オッズ・結果が公式から見えるまで 4〜11分。

この道具（1つの手順の中で繰り返す）
  1. 取得：python -m scraper.run --phase fast（締切が近い順。--budget 秒で打ち切り、残りは次の周）
  2. 公開：sitegen（作り直しの時間に上限）→ deploy_site（送るフォルダ・2万ファイルの確認）→ delay_monitor（monitor.json）
          → wrangler pages deploy
  - 周 k の公開と、周 k+1 の取得を同時に走らせる（取得は公式までの往復が長く、公開はこちらの計算なので、重ねても取り合わない）。
    データは置き換えで書く（scraper.run の _save）ので、生成が書きかけのファイルを読むことはない。
    公開の始めに、今日のレースのデータと index.json をハードリンクで固める（.cache/fast/publish-data・2026-12-31）。
    生成（sitegen）も送るフォルダ（deploy_site）も、固めたデータを使う（PUBLISH_DATA_SNAPSHOT）。今までは生成の 34〜104秒の間に
    次の取得がデータを書き換え、送るデータだけ新しく、ページは1回分古いことがあった（見張りの要約帯の異常）。
    取得どうし・公開どうしは重ねない。コミット（git pull を含む）は、どちらも止まっている間だけ。
  - 最後は取得で終わる。そのデータは、このあとの update の手順（研究券の集計 → コミット → 生成 → 公開）で出る。
    取ったデータはその回のうちに必ずコミットする（締切後は予想・オッズを取り直さないので、コミットしないと失われる）。
  - 回の長さ：最後の取得は起動から FAST_LOOP_MINUTES 分まで。回全体は FAST_JOB_LIMIT_MINUTES 分に収める
    （Cloudflare の update-watchdog は、実行が50分を超えると「止まった」と通知する）。
    回を長くした（12分 → 40分・2027-01-01）。回の切れ目（このあとの手順 → 次の回の準備 → 最初の取得）の約5分は、
    公式を読まず、新しいデータも出ない。15分の回では切れ目が15分に1回あり、オッズが8分より古くなったのはほとんどここだった。
  - 回が長いので、ほかのワークフローの定期実行の起動（schedule_kick）も、途中で FAST_KICK_EVERY 秒おきに呼ぶ
    （15分おきの節間データが、回の終わりまで待たされないように）。
  - 締切まわりのレースがない時間（朝・夜）は何もせず、今までの手順（先の取得・残りの取得）に任せる（mode=legacy）。
  - 1回も公開できなかったとき（wrangler を入れられない等）は終了コード1。update は今までの手順で続ける。

  - 待たされた回（前の回が走っている間に起動された回）は、待った分だけ短くする（下の UPDATE_QUEUED）。
    update-watchdog は「実行の開始（GitHub が受け付けた時刻）」から50分で「止まった」とみなすため（2026-12-30 11:59 に
    起動された回は8分待って15分走り、23分になった）。時間が足りないときも取得は1回して、今までの長い手順は動かさない。

出力（GITHUB_OUTPUT）：mode=fast|legacy、cycles=公開した周の数、cache_changed=true|false
環境（GITHUB_ENV へ）：FAST_CYCLE_STARTED（最後の取得の開始。最後の見張りが「1周の長さ」に使う）、
  UPDATE_QUEUED（GitHub が実行を受け付けた時刻。待たされていなければ書かない。--rebuild-budget も使う）
記録：.cache/monitor/fast.json（周ごとの時刻と秒数）。最後に ::notice 1行（注記は権限なしで API から読める）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
STATE = ROOT / '.cache' / 'fast'
DATA = ROOT / 'site' / 'data'
RECORD = ROOT / '.cache' / 'monitor' / 'fast.json'
# 取得（scraper.run --phase fast）が書く、公式への読みの回数と失敗（scraper.run.monitor_record）
FETCH_RECORD = ROOT / '.cache' / 'monitor' / 'run-fast.json'
# 1回の取得で、公式への読みがほとんど失敗したら（この runner が公式に断られている）、この回は早めに終える。
# 12/31 16:54 の回：最後まで読み 47回が全部失敗し、16:56〜17:08 の12分間、展示もオッズも新しくならなかった
# （同じ時刻に homesv からは読めた。前後の12回は失敗0）。早く終えれば、次の回が別の runner で始まる
BLOCKED_MIN_ERRORS = 10
BLOCKED_RATIO = 0.8
WRANGLER_DIR = ROOT / '.cache' / 'wrangler'
WRANGLER_VERSION = '3'   # 今の公開（cloudflare/wrangler-action@v3）と同じ系統

DEFAULTS = {
    'FAST_LOOP_MINUTES': 40.0,       # 最後の取得を始めてよいのは、起動からこの分まで（12分 → 40分・2027-01-01）
    'FAST_JOB_LIMIT_MINUTES': 45.5,  # 回全体（このあとの手順を含む）の上限の目安。watchdog の50分より前
    'FAST_FINAL_MINUTES': 2.5,       # このあとの手順（研究券・コミット・生成・公開・保存・次の起動）にとっておく分
    # 1周の取得の時間の上限（秒）。公式は1ページ約10秒かかる（2026-12-30 に手元・GitHub の両方で実測）。上限に達したあと、
    # 読みかけの分と公式トップ（遅延・中止）で約20秒のびるので、取得は約80秒＝1回の公開（約70秒）と同じくらいになる
    'FAST_FETCH_BUDGET': 60.0,
    'FAST_MAX_REQUESTS': 160,        # 1周の取得の回数の上限
    'FAST_REBUILD_CAP': 120.0,       # 1周の生成で、入力が変わったページの作り直しに使ってよい秒数
    'FAST_MIN_PERIOD': 80.0,         # 取得の開始どうしは、少なくともこの秒数あける（公式への負担を今と同じくらいに）
    'FAST_COMMIT_EVERY': 300.0,      # 途中のコミットの間隔（秒）。回の途中で止まっても、取ったデータを失いにくくする
    'FAST_PUBLISH_GUESS': 100.0,     # まだ1度も公開していないときの、1回の公開（生成〜Cloudflare）の見込み（秒）
    'FAST_KICK_EVERY': 900.0,        # 途中の schedule_kick の間隔（秒）。回の最後の手順でも呼ぶ（今までは15分の回の最後だけ）
}
def snapshot_data(data: Path, dest: Path, days) -> int:
    """取得が書くデータ（その日のレースのファイル・index.json）を、今の中身のままハードリンクで dest に並べる。
    取得は一時ファイル → 置き換えで書く（scraper.run の _save）ので、あとで書き換わっても、ここのリンクは元の中身のまま。
    同じディスクでなければコピー。並べたファイルの数を返す"""
    shutil.rmtree(dest, ignore_errors=True)
    files = [data / 'index.json'] + [p for d in days for p in sorted((data / 'races' / d).glob('*.json'))]
    n = 0
    for src in files:
        out = dest / src.relative_to(data)
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, out)
        except FileNotFoundError:
            continue
        except OSError:
            try:
                shutil.copy2(src, out)
            except FileNotFoundError:
                continue
        n += 1
    return n


NEAR_BEFORE_MIN = 40   # このあと締切がこの分以内に来るレースがあれば速い経路を使う（scraper.run の near は35分前から）
NEAR_AFTER_MIN = 30    # 締切からこの分以内で、まだ結果のないレースがあるときも使う


def setting(env, name):
    try:
        return type(DEFAULTS[name])(env.get(name) or DEFAULTS[name])
    except (TypeError, ValueError):
        return DEFAULTS[name]


def racing_now(index: dict, now: datetime, loop_minutes: float) -> bool:
    """締切まわり（締切の40分＋回の長さ 前〜締切30分後で、まだ結果も中止もない）のレースがあるか"""
    date = (index or {}).get('date')
    if not date:
        return False
    for v in index.get('venues', []):
        if v.get('cancelled'):
            continue
        for r in v.get('races', []):
            try:
                hh, mm = map(int, str(r.get('deadline', '')).split(':'))
                dl = datetime(int(date[:4]), int(date[4:6]), int(date[6:8]), hh, mm, tzinfo=JST)
            except (ValueError, TypeError):
                continue
            if r.get('cancelled') or r.get('result'):
                continue
            if dl - timedelta(minutes=NEAR_BEFORE_MIN + loop_minutes) <= now <= dl + timedelta(minutes=NEAR_AFTER_MIN):
                return True
    return False


def _pipe(proc, label):
    """子の出力に印をつけて流す。GitHub の注記（:: で始まる行）は印をつけない（行頭でないと注記にならない）"""
    for raw in proc.stdout:
        line = raw.decode('utf-8', 'replace').rstrip('\n')
        print(line if line.startswith('::') else f'[{label}] {line}', flush=True)


def run_cmd(cmd, label, env=None, timeout=None) -> tuple[int, float]:
    """子を動かして (終了コード, 秒) を返す。時間切れは 124"""
    t = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    reader = threading.Thread(target=_pipe, args=(proc, label), daemon=True)
    reader.start()
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        rc = 124
    reader.join(timeout=5)
    return rc, round(time.monotonic() - t, 1)


class Loop:
    def __init__(self, env=None, clock=time.time, runner=run_cmd, sleep=time.sleep, probe=None):
        self.env = dict(os.environ if env is None else env)
        self.clock, self.runner, self.sleep = clock, runner, sleep
        self.probe = probe or egress_info
        s = lambda k: setting(self.env, k)
        self.started = float(self.env['UPDATE_STARTED']) if str(self.env.get('UPDATE_STARTED', '')).isdigit() else clock()
        # 回の長さは、GitHub が実行を受け付けた時刻から数える（待たされた回は、待った分だけ短くする）
        self.origin = run_origin(self.env, self.started)
        self.loop_until = self.origin + s('FAST_LOOP_MINUTES') * 60
        self.job_limit = self.origin + s('FAST_JOB_LIMIT_MINUTES') * 60
        self.final = s('FAST_FINAL_MINUTES') * 60
        self.fetch_budget, self.max_requests = s('FAST_FETCH_BUDGET'), s('FAST_MAX_REQUESTS')
        self.rebuild_cap, self.min_period, self.commit_every = s('FAST_REBUILD_CAP'), s('FAST_MIN_PERIOD'), s('FAST_COMMIT_EVERY')
        self.publish_guess = s('FAST_PUBLISH_GUESS')
        self.cycles = []          # 公開した周
        self.fetches = []         # 取得
        self.errors = []
        self.cache_changed = False
        self.pending_rebuild = 0.0   # 前の版のまま出しているページの、作り直しの見込み秒数
        self.wrangler = None
        self.last_commit = self.clock()
        self.kick_every = s('FAST_KICK_EVERY')
        self.last_kick = self.clock()   # 前の回の最後の手順で呼んだばかり

    # ---------------------------------------------------------------- 部品
    def child_env(self, **extra):
        env = dict(self.env)
        env.pop('GITHUB_OUTPUT', None)   # 子の出力（sitegen の cache_changed など）は、この道具がまとめて書く
        env['PYTHONUNBUFFERED'] = '1'    # 子のログを、ためずにすぐ流す（GitHub のログで周ごとの進み具合が見える）
        # 同時に読む本数（scraper/fetch.py の FETCH_WORKERS。ふだんは6）。リポジトリの変数 FAST_FETCH_WORKERS で変えられる
        workers = str(self.env.get('FAST_FETCH_WORKERS') or '').strip()
        if workers.isdigit() and 1 <= int(workers) <= 12:
            env['FETCH_WORKERS'] = workers
        env.update({k: str(v) for k, v in extra.items()})
        return env

    def install_wrangler(self) -> bool:
        exe = WRANGLER_DIR / 'node_modules' / '.bin' / 'wrangler'
        if not exe.exists():
            rc, sec = self.runner(['npm', 'install', '--no-save', '--no-audit', '--no-fund', '--loglevel=error',
                                   '--prefix', str(WRANGLER_DIR), f'wrangler@{WRANGLER_VERSION}'], 'wrangler',
                                  env=self.child_env(), timeout=240)
            print(f'wrangler install rc={rc} in {sec}s', flush=True)
            if rc != 0:
                return False
        self.wrangler = str(exe)
        return True

    def fetch(self) -> dict:
        t = self.clock()
        since = time.time()
        rc, sec = self.runner([sys.executable, '-m', 'scraper.run', '--phase', 'fast', '--budget', str(self.fetch_budget),
                               '--max-requests', str(self.max_requests)], f'fetch {len(self.fetches) + 1}',
                              env=self.child_env(), timeout=self.fetch_budget + 120)
        row = {'at': t, 'rc': rc, 'seconds': sec, 'blocked': fetch_blocked(FETCH_RECORD, since)}
        self.fetches.append(row)
        if rc != 0:
            self.errors.append(f'fetch rc={rc}')
        if row['blocked']:
            self.errors.append(f"fetch blocked: {row['blocked']}")
            print(f"::warning title=速い経路::公式への読みがほとんど失敗しました（{row['blocked']}・{self.probe()}）。"
                  "この回は早めに終えて、次の回（別の runner）に任せます", flush=True)
        return row

    def freeze(self):
        """公開の始めのデータを固める（次の取得が書き換える前に、本体の流れの中で呼ぶ）。固めたフォルダ、なければ None"""
        days = {datetime.now(JST).strftime('%Y%m%d')}
        try:
            days.add(str(json.loads((DATA / 'index.json').read_text(encoding='utf-8'))['date']))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        dest = STATE / 'publish-data'
        return dest if snapshot_data(DATA, dest, sorted(days)) else None

    def publish(self, data_at: float, snap=None) -> dict:
        """生成 → 送るフォルダ → 見張り → Cloudflare Pages。data_at：載せるデータの取得の開始。
        snap：公開の始めに固めたデータ（freeze）。生成も送るフォルダも、そのデータを使う"""
        n = len(self.cycles) + 1
        frozen = {'PUBLISH_DATA_SNAPSHOT': snap} if snap else {}
        row = {'n': n, 'data_at': data_at, 'start': self.clock()}
        budget = max(0.0, min(self.rebuild_cap, self.job_limit - self.final - self.clock() - 90))
        summary = STATE / 'sitegen-summary.json'
        out = STATE / f'sitegen-output-{n}.txt'
        STATE.mkdir(parents=True, exist_ok=True)
        summary.unlink(missing_ok=True)
        out.unlink(missing_ok=True)
        env = self.child_env(SITEGEN_REBUILD_BUDGET=round(budget), SITEGEN_CACHE_SUMMARY=summary, GITHUB_OUTPUT=out, **frozen)
        rc, row['generate'] = self.runner([sys.executable, '-m', 'scraper.sitegen', '--cache-dir', '.cache/sitegen'],
                                          f'publish {n}', env=env, timeout=budget + 300)
        try:
            if 'cache_changed=true' in out.read_text(encoding='utf-8'):
                self.cache_changed = True
        except OSError:
            pass
        try:
            self.pending_rebuild = float(json.loads(summary.read_text(encoding='utf-8')).get('stale_seconds') or 0)
        except (OSError, ValueError):
            pass
        if rc != 0:
            self.errors.append(f'sitegen rc={rc}')
            row['ok'] = False
            return row
        rc, row['dist'] = self.runner([sys.executable, 'tools/deploy_site.py', 'site', 'dist'], f'publish {n}',
                                      env=self.child_env(**frozen), timeout=120)
        if rc != 0:
            self.errors.append(f'deploy_site rc={rc}')
            row['ok'] = False
            return row
        # 見張り（monitor.json だけ。注記は最後の手順で出す）。送るフォルダ（dist）を読む。失敗しても公開は止めない
        self.runner([sys.executable, '-m', 'tools.delay_monitor', '--site', 'dist', '--out', 'dist/monitor.json'], f'publish {n}',
                    env=self.child_env(FAST_CYCLE_STARTED=int(data_at)), timeout=60)
        project = self.env.get('CF_PROJECT_NAME', '')
        rc, row['deploy'] = self.runner([self.wrangler, 'pages', 'deploy', 'dist', f'--project-name={project}', '--branch=main',
                                         '--commit-dirty=true'], f'publish {n}', env=self.child_env(), timeout=180)
        row['end'] = self.clock()
        row['ok'] = rc == 0
        if rc != 0:
            self.errors.append(f'wrangler rc={rc}')
            return row
        self.cycles.append(row)
        return row

    def commit(self) -> bool:
        """取ったデータを途中でコミットする（update の「データをコミット」と同じやり方）。どちらの子も止まっている間だけ呼ぶ"""
        script = ('git config user.name "github-actions[bot]" && '
                  'git config user.email "41898282+github-actions[bot]@users.noreply.github.com" && git add site/data && '
                  '(git diff --cached --quiet || (git commit -q -m "data $(TZ=Asia/Tokyo date +%m/%d-%H:%M)" && '
                  '(for i in 1 2 3; do git pull -q --rebase -X theirs && git push -q && exit 0; '
                  'git rebase --abort 2>/dev/null || true; sleep 5; done; exit 1)))')
        rc, sec = self.runner(['bash', '-c', script], 'commit', env=self.child_env(), timeout=150)
        self.last_commit = self.clock()
        if rc != 0:
            self.errors.append(f'commit rc={rc}')
        return rc == 0

    def kick(self) -> bool:
        """ほかのワークフローの定期実行を起動する（update の最後の手順「予定を過ぎた定期の仕事を起動」と同じ道具）。
        main の回で、トークンがあり、リポジトリの変数 SCHEDULE_KICK が off でないときだけ。どちらの子も止まっている間だけ呼ぶ"""
        self.last_kick = self.clock()
        if (not self.env.get('GITHUB_TOKEN') or self.env.get('SCHEDULE_KICK') == 'off'
                or self.env.get('GITHUB_REF') != 'refs/heads/main'):
            return False
        rc, sec = self.runner([sys.executable, 'tools/schedule_kick.py'], 'kick', env=self.child_env(), timeout=120)
        if rc != 0:
            self.errors.append(f'schedule_kick rc={rc}')
        return rc == 0

    # ---------------------------------------------------------------- 本体
    def estimate_publish(self) -> float:
        done = [c['end'] - c['start'] for c in self.cycles if 'end' in c]
        return max(done[-3:]) if done else self.publish_guess

    def estimate_fetch(self) -> float:
        done = [f['seconds'] for f in self.fetches]
        return max(done[-3:]) if done else self.fetch_budget

    def last_fetch_by(self) -> float:
        """最後の取得を始めてよい時刻。前の版のまま出しているページがあれば、最後の生成で作り直す時間を残して早めに終える"""
        until = self.loop_until
        if self.pending_rebuild > self.rebuild_cap:
            until = min(until, self.job_limit - self.final - self.pending_rebuild * 1.2 - self.estimate_fetch())
            until = max(until, min(self.loop_until, self.started + 4 * 60))
        return until

    def run(self) -> int:
        """取得 → [公開 k ‖ 取得 k+1] → … → 取得（最後）。最後の取得のデータは、このあとの update の手順が出す"""
        installer = threading.Thread(target=lambda: setattr(self, '_wrangler_ok', self.install_wrangler()), daemon=True)
        installer.start()
        last = self.fetch()
        installer.join()
        if last.get('blocked'):
            return 0 if last['rc'] == 0 else 1
        if not getattr(self, '_wrangler_ok', False):
            print('::warning title=速い経路::wrangler を入れられなかったので、この回は取得1回だけにします（公開はこのあとの手順）', flush=True)
            return 0 if last['rc'] == 0 else 1
        while True:
            now = self.clock()
            next_start = max(now, last['at'] + self.min_period)
            if next_start > self.last_fetch_by():
                break   # 次の取得はしない：最後の取得のデータは、このあとの手順（コミット → 生成 → 公開）で出る
            if next_start + max(self.estimate_fetch(), self.estimate_publish()) > self.job_limit - self.final:
                break
            holder = {}
            snap = self.safe(self.freeze)   # 次の取得を始める前に、この公開に載せるデータを固める
            pub = threading.Thread(target=lambda snap=snap: holder.update(row=self.safe(self.publish, last['at'], snap)), daemon=True)
            pub.start()
            if next_start > self.clock():
                self.sleep(next_start - self.clock())
            nxt = self.safe(self.fetch)
            pub.join()
            if not nxt:
                break
            last = nxt
            if nxt.get('blocked'):
                break
            if self.clock() - self.last_commit >= self.commit_every:
                self.safe(self.commit)
            if self.clock() - self.last_kick >= self.kick_every:
                self.safe(self.kick)
        shutil.rmtree(STATE / 'publish-data', ignore_errors=True)   # このあとの手順は、いつものデータ（site/data）で作る
        return 0 if any(f['rc'] == 0 for f in self.fetches) else 1

    def safe(self, fn, *a):
        try:
            return fn(*a)
        except Exception as e:   # 1周の失敗で回を止めない（最後のコミット・公開は update の手順が必ずやる）
            self.errors.append(f'{fn.__name__}: {type(e).__name__}: {e}'[:200])
            print(f'::warning title=速い経路::{fn.__name__} で止まりました（{type(e).__name__}）', flush=True)
            return None

    def report(self, mode: str) -> dict:
        hm = lambda t: datetime.fromtimestamp(t, JST).strftime('%H:%M:%S')
        rec = {'mode': mode, 'started': hm(self.started), 'cycles': [
            {'n': c['n'], 'data_at': hm(c['data_at']), 'published': hm(c['end']), 'generate': c.get('generate'),
             'dist': c.get('dist'), 'deploy': c.get('deploy'), 'age_at_publish': round(c['end'] - c['data_at'])}
            for c in self.cycles], 'fetches': [{'at': hm(f['at']), 'seconds': f['seconds'], 'rc': f['rc']} for f in self.fetches],
            'errors': self.errors[-10:], 'pending_rebuild': round(self.pending_rebuild)}
        try:
            RECORD.parent.mkdir(parents=True, exist_ok=True)
            RECORD.write_text(json.dumps(rec, ensure_ascii=False), encoding='utf-8')
        except OSError:
            pass
        return rec


def fetch_blocked(path: Path, since: float) -> str | None:
    """この取得（since 以後に書かれた記録）で、公式への読みがほとんど失敗したか。理由の文、なければ None。
    requests は試した回数（失敗した読みは2回試す）、errors は2回とも失敗した読みの数"""
    try:
        if path.stat().st_mtime < since - 1:
            return None
        d = json.loads(path.read_text(encoding='utf-8'))
        req, err = int(d.get('requests', 0)), int(d.get('errors', 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    ok = max(0, req - 2 * err)
    if err >= BLOCKED_MIN_ERRORS and err >= BLOCKED_RATIO * (err + ok):
        kinds = d.get('error_kinds') or {}
        top = '・'.join(f'{k}×{n}' for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])[:3])
        return f'公式への読み {req}回・失敗 {err}回' + (f'（{top}）' if top else '')
    return None


def egress_info(timeout: float = 5) -> str:
    """この runner の外向きの IP と、公式の名前解決の結果（断られる IP に決まりがあるかを見る。2026-12-31）。失敗しても止めない"""
    import socket
    import urllib.request
    parts = []
    try:
        addrs = sorted({a[4][0] for a in socket.getaddrinfo('www.boatrace.jp', 443, proto=socket.IPPROTO_TCP)})
        parts.append('公式の名前解決 ' + ','.join(addrs[:3]))
    except Exception as e:
        parts.append(f'公式の名前解決に失敗（{type(e).__name__}）')
    try:
        with urllib.request.urlopen('https://www.cloudflare.com/cdn-cgi/trace', timeout=timeout) as r:
            kv = dict(line.split('=', 1) for line in r.read().decode().splitlines() if '=' in line)
        parts.append(f"runner の IP {kv.get('ip', '?')}（{kv.get('colo', '?')}）")
    except Exception as e:
        parts.append(f'runner の IP は読めず（{type(e).__name__}）')
    return '・'.join(parts)


def write_github(path, rows):
    if path:
        with open(path, 'a', encoding='utf-8') as f:
            for k, v in rows.items():
                f.write(f'{k}={v}\n')


def run_origin(env, started: float) -> float:
    """回の長さを数える起点。UPDATE_QUEUED（GitHub が実行を受け付けた時刻）が開始より前なら、そちら"""
    q = str(env.get('UPDATE_QUEUED', ''))
    return min(started, float(q)) if q.isdigit() else started


def queued_at(env, request=None) -> float | None:
    """GitHub がこの実行を受け付けた時刻（run_started_at・UNIX 秒）。読めなければ None（そのときは今までどおり開始から数える）"""
    repo, run_id, token = env.get('GITHUB_REPOSITORY'), env.get('GITHUB_RUN_ID'), env.get('GITHUB_TOKEN')
    if not (repo and run_id and token):
        return None
    try:
        if request is None:
            import urllib.request
            req = urllib.request.Request(f'https://api.github.com/repos/{repo}/actions/runs/{run_id}', headers={
                'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28', 'Authorization': 'Bearer ' + token})
            with urllib.request.urlopen(req, timeout=10) as r:
                run = json.loads(r.read())
        else:
            run = request(repo, run_id)
        at = run.get('run_started_at') or run.get('created_at')
        return datetime.fromisoformat(at.replace('Z', '+00:00')).timestamp()
    except Exception:
        return None


REBUILD_MAX = 720


def rebuild_budget(env, now=None, reserve=150.0) -> int:
    """update の生成の手順に渡す、作り直しに使ってよい秒数（回全体を FAST_JOB_LIMIT_MINUTES 分に収める）。
    回の早いうち（先の公開）なら大きく、終わりのほう（最後の公開）なら小さい。足りない分は前の版のまま出して、次の回に作り直す。
    12/30 09:08 の回は、コミットで取り込んだマージのために最後の生成が 451秒かかり、回が16分になった。
    待たされた回は、GitHub が受け付けた時刻（UPDATE_QUEUED）から数える"""
    started = float(env['UPDATE_STARTED']) if str(env.get('UPDATE_STARTED', '')).isdigit() else None
    if started is None:
        return 900
    started = run_origin(env, started)
    now = time.time() if now is None else now
    # 上限 REBUILD_MAX：回を40分にしたあとも、生成の手順の打ち切り（13分・15分）より前に終える（今までの回の早いうちと同じくらい）
    return max(30, min(REBUILD_MAX, int(started + setting(env, 'FAST_JOB_LIMIT_MINUTES') * 60 - now - reserve)))


def main(env=None) -> int:
    env = dict(os.environ if env is None else env)
    if '--rebuild-budget' in sys.argv[1:]:
        print(rebuild_budget(env))
        return 0
    try:
        index = json.loads((ROOT / 'site' / 'data' / 'index.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        index = {}
    now = datetime.now(JST)
    if not env.get('CLOUDFLARE_API_TOKEN') or not env.get('CF_PROJECT_NAME'):
        print('速い経路：Cloudflare の設定がないので、今までの手順にします', flush=True)
        write_github(env.get('GITHUB_OUTPUT'), {'mode': 'legacy', 'cycles': 0})
        return 0
    if not racing_now(index, now, setting(env, 'FAST_LOOP_MINUTES')):
        print('速い経路：締切まわりのレースがないので、今までの手順にします', flush=True)
        write_github(env.get('GITHUB_OUTPUT'), {'mode': 'legacy', 'cycles': 0})
        return 0
    started = float(env['UPDATE_STARTED']) if str(env.get('UPDATE_STARTED', '')).isdigit() else time.time()
    q = queued_at(env)
    if q is not None and q < started - 30:
        env['UPDATE_QUEUED'] = str(int(q))
        write_github(env.get('GITHUB_ENV'), {'UPDATE_QUEUED': int(q)})
        print(f'速い経路：この実行は {round((started - q) / 60, 1)}分待たされたので、その分だけ短くします', flush=True)
    loop = Loop(env)
    rc = loop.run()
    mode = 'fast' if rc == 0 else 'failed'
    rec = loop.report(mode)
    if loop.fetches:
        write_github(env.get('GITHUB_ENV'), {'FAST_CYCLE_STARTED': int(loop.fetches[-1]['at'])})
    write_github(env.get('GITHUB_OUTPUT'), {'mode': mode, 'cycles': len(loop.cycles),
                                           'cache_changed': str(loop.cache_changed).lower()})
    pubs = ','.join(c['published'][:5] + f"({c['age_at_publish']}s)" for c in rec['cycles'])
    print(f"::notice title=速い経路::{len(rec['cycles'])}周 公開 {pubs or 'なし'}／取得 "
          f"{'/'.join(str(round(f['seconds'])) for f in rec['fetches'])}秒"
          + (f"／前の版のまま {rec['pending_rebuild']}秒分" if rec['pending_rebuild'] else '')
          + (f"／エラー {len(loop.errors)}件" if loop.errors else ''), flush=True)
    return rc


if __name__ == '__main__':
    sys.exit(main())
