"""update の手順が止まっても、数分で打ち切って次へ進む（2026-12-28 の結果遅れ）。

12/28 19:49 開始の回で、checkout（ふだん約40秒）が24分止まった。25分の上限で取り消されるまで、取得・公開が31分止まり、
大村10R（締切19:40）の結果が締切38分後まで出なかった。手順ごとに上限を決め、checkout は止まったら1回やり直す。
"""
import re
from pathlib import Path

from scraper.build_cache import BuildCache
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / '.github' / 'workflows' / 'update.yml'

# ふだんの最長（秒）。12/27〜12/28 の実測：日付切替の回（00:06・01:39）と、全部作り直しの回（14:49 マージ直後）を含む
LONGEST = {
    'リポジトリを取得': 50,
    '締切が近いレースを先に取得': 102,
    '締切が近いレースを先に公開（全ページを生成）': 491,
    '公式サイトから取得して予想を更新': 284,
    '最新レースを優先して全ページを生成': 556,
    'Cloudflare Pages へ公開': 92,
}


def steps():
    """steps を手で区切る（テストの環境に PyYAML を足さない）。"""
    text = WF.read_text(encoding='utf-8')
    body = text[text.index('    steps:\n'):]
    out = []
    for chunk in re.split(r'\n(?=      - )', body)[1:]:
        lines = [ln for ln in chunk.split('\n') if not ln.strip().startswith('#')]
        block = '\n'.join(lines)
        name = re.search(r'name: (.+)', block)
        uses = re.search(r'uses: (\S+)', block)
        run = re.search(r'run: (.+)', block)
        t = re.search(r'\n        timeout-minutes: (\d+)', block)
        out.append({'name': name.group(1).strip() if name else (uses.group(1) if uses else run.group(1)),
                    'uses': uses.group(1) if uses else '', 'block': block,
                    'timeout': int(t.group(1)) if t else None,
                    'coe': '\n        continue-on-error: true' in block})
    return out


def find(prefix):
    hit = [s for s in steps() if s['name'].startswith(prefix)]
    assert hit, prefix
    return hit[0]


def test_every_step_that_can_hang_has_its_own_limit():
    all_steps = steps()
    assert len(all_steps) >= 18
    for s in all_steps:
        if s['name'].startswith('開始時刻を記録'):
            continue   # echo だけ
        assert s['timeout'] is not None, f"{s['name']} に timeout-minutes がない（止まると55分の上限まで全部止まる）"
        if s['name'].startswith('速い経路'):
            continue   # 回そのもの（40分）。下で見る
        assert s['timeout'] < 25, s['name']
    job = WF.read_text(encoding='utf-8')
    assert re.search(r'\n    timeout-minutes: 55\n', job)   # 速い経路の回（40分）＋このあとの手順。日付切替と全部作り直しが重なる回も収まる


def test_fast_loop_step_limit_fits_the_run_length_and_the_watchdog():
    from tools import fast_loop as F
    fast = find('速い経路')
    job_limit = F.DEFAULTS['FAST_JOB_LIMIT_MINUTES']
    assert F.DEFAULTS['FAST_LOOP_MINUTES'] + 3 <= job_limit <= fast['timeout'] < 50   # 手順の打ち切りは回の上限のあと・watchdog の50分より前
    wd = (ROOT / 'update-watchdog' / 'src' / 'index.mjs').read_text(encoding='utf-8')
    assert 'now.getTime() - oldest > 50 * 60_000' in wd


def test_limits_are_about_twice_the_longest_normal_run():
    for prefix, sec in LONGEST.items():
        s = find(prefix)
        assert s['timeout'] * 60 >= sec * 1.5, f'{prefix}：ふだんの最長 {sec}秒 に対して上限 {s["timeout"]}分 は短すぎる'
    # checkout は約40秒。24分止まった12/28 のようなときに、4分で打ち切ってやり直す
    assert find('リポジトリを取得')['timeout'] <= 4


def test_checkout_is_retried_once_and_git_gives_up_on_a_stalled_connection():
    first = find('リポジトリを取得')
    retry = find('リポジトリを取得（やり直し')
    assert first['uses'] == retry['uses'] == 'actions/checkout@v4'
    assert first['coe'] and 'id: checkout' in first['block']                  # 1回目が失敗・打ち切りでも次へ
    assert "if: steps.checkout.outcome == 'failure'" in retry['block'] and not retry['coe']   # やり直しは1回だけ。失敗なら止める
    with_ = lambda b: b[b.index('with:'):]
    assert with_(first['block']) == with_(retry['block'])                    # 同じ取り方（sparse-checkout の除外も同じ）
    for s in (first, retry):
        # git は 1KB/秒未満が60秒続いたら打ち切る（actions/checkout は process.env を git に渡す）。checkout の中のやり直しが効く
        assert "GIT_HTTP_LOW_SPEED_LIMIT: '1000'" in s['block'] and "GIT_HTTP_LOW_SPEED_TIME: '60'" in s['block']
    names = [s['name'] for s in steps()]
    assert names.index('リポジトリを取得') + 1 == names.index(retry['name'])
    assert sum(1 for s in steps() if s['uses'] == 'actions/checkout@v4') == 2


def test_next_update_still_starts_after_a_step_gives_up():
    chain = find('次の更新を起動')
    assert "if: ${{ !cancelled()" in chain['block']   # 打ち切り（失敗）の回でも次を起動する。取り消し（25分）だけは動かない
    # 公開のあとの保存は、失敗しても止めない
    assert find('次回の更新に使う公開ページを保存')['coe']


def test_cache_restore_can_fail_because_a_partial_cache_is_never_used(tmp_path):
    """再利用データの取得が途中で打ち切られても、build_cache は中身を確かめて使わない（全部作り直す）。"""
    assert find('変更のない公開ページの再利用データを取得')['coe']
    out = SimpleNamespace(output_root=tmp_path / 'out', files={}, bins={}, _streamed=set(), racers={})
    out.output_root.mkdir()

    def produce():
        out.files['race/a.html'] = 'a'
        out.files['race/b.html'] = 'b'

    BuildCache(tmp_path / 'cache', 'src').phase(out, 'races-x', [], produce)
    (tmp_path / 'cache' / 'races-x' / 'files' / 'race' / 'b.html').unlink()   # 途中まで展開された形
    again = SimpleNamespace(output_root=tmp_path / 'out2', files={}, bins={}, _streamed=set(), racers={})
    again.output_root.mkdir()
    calls = []
    cache = BuildCache(tmp_path / 'cache', 'src')
    cache.phase(again, 'races-x', [], lambda: calls.append(1))
    assert calls == [1] and cache.misses == 1 and 'race/a.html' not in again.files   # 半分だけ戻すことはしない
