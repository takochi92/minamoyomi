"""展示を早く出す（2026-12-25）：締切が近いレースを先に取って公開する（--phase near / rest）と、
公開直前の展示の再確認。2026-12-30 から、再確認で展示が取れたらその場で通常の取得と同じ処理（予想の作り直し・オッズ・
期待値・研究記録）をする（本人指示「要約帯は再確認時に予想を作り直して遅れ0分」）。途中で止まったときだけ表示用（before_live）。"""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from scraper import run, sitegen  # noqa: E402
from test_all import FakeFetcher  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class CountingFetcher(FakeFetcher):
    """どのレースに何回取りに行ったかを数える。展示の有無を切り替えられる"""
    def __init__(self, exhibited=True):
        super().__init__(finished=False)
        self.exhibited = exhibited
        self.calls = []

    def beforeinfo(self, jcd, rno, hd):
        self.calls.append(("beforeinfo", jcd, rno))
        self.count += 1
        return fx.beforeinfo_html(exhibited=self.exhibited)

    def odds3t(self, jcd, rno, hd):
        self.calls.append(("odds3t", jcd, rno))
        return super().odds3t(jcd, rno, hd)


def go(monkeypatch, tmp_path, fake, timestamp, *args):
    fixed = datetime.fromisoformat(timestamp).replace(tzinfo=run.JST)

    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return fixed.astimezone(zone) if zone else fixed
    monkeypatch.setattr(run, "datetime", Clock)
    monkeypatch.setattr(run, "DATA", tmp_path / "data")
    monkeypatch.setattr(run, "PHASE_STATE", tmp_path / "cache" / "run_phase.json")
    monkeypatch.setattr(run, "Fetcher", lambda max_requests: fake)
    run.main(["--now", timestamp, *args])


def race(tmp_path, key):
    return json.loads((tmp_path / "data" / "races" / "20260925" / f"{key}.json").read_text())


def test_near_phase_takes_only_close_races_and_rest_does_not_take_them_again(tmp_path, monkeypatch):
    fake = CountingFetcher()
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")                      # 朝：出走表と事前予想（全部を1回で）
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:00", "--phase", "near")   # 1R 15:21 は締切21分前、2R 15:47 は47分前
    near = {(j, r) for _, j, r in fake.calls}
    assert near == {("01", 1), ("11", 1)}                                    # 締切35分以内だけ
    state = json.loads((tmp_path / "cache" / "run_phase.json").read_text())
    assert state["done"] == ["01-1", "11-1"] and state["count"] == fake.count
    assert "near_changed=true" in out.read_text() and "publish_early=true" in out.read_text()   # 残りが多い回は先に公開
    r1 = race(tmp_path, "0101")
    assert r1["prediction"]["stage"] == "直前" and r1["odds_pre"]["at"] == "15:00"   # 中身は通常の取得と同じ
    idx = json.loads((tmp_path / "data" / "index.json").read_text())
    assert idx["venues"][0]["races"][0]["stage"] == "直前"                   # トップの一覧にもすぐ出る
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:02", "--phase", "rest")
    assert not [c for c in fake.calls if c[2] == 1]                          # near で取った 1R は取り直さない
    assert not (tmp_path / "cache" / "run_phase.json").exists()              # 引き継ぎは1回限り
    assert race(tmp_path, "0101")["odds_pre"]["at"] == "15:00"


def test_near_phase_with_nothing_close_reports_no_change(tmp_path, monkeypatch):
    fake = CountingFetcher()
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    fake.calls.clear()
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:40", "--phase", "near")   # 1R 15:21 まで1時間41分：何もしない
    assert fake.calls == [] and "publish_early=false" in out.read_text()     # 先の公開は飛ばす


def test_short_rest_skips_early_publish(tmp_path, monkeypatch):
    """残りの取得が少ない回（締切35分より前のオッズを取り直さない回）は、すぐ通常の公開が来るので先の公開はしない"""
    fake = CountingFetcher()
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")
    go(monkeypatch, tmp_path, fake, "2026-09-25T14:55")                      # 先のレースのオッズを取ったばかり
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:00", "--phase", "near")
    text = out.read_text()
    assert "near_changed=true" in text and "publish_early=false" in text
    assert run.rest_estimate("20260925", json.loads((tmp_path / "data" / "index.json").read_text()),
                             datetime(2026, 9, 25, 15, 6, tzinfo=run.JST), {"01-1", "11-1"}) >= run.EARLY_PUBLISH_MIN_REST


def test_rest_ignores_stale_or_other_day_state(tmp_path, monkeypatch):
    fake = CountingFetcher()
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")
    state = tmp_path / "cache" / "run_phase.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    for stale in ({"date": "20260924", "now": "2026-09-24T15:00:00+09:00", "done": ["01-1"], "count": 0},
                  {"date": "20260925", "now": "2026-09-25T14:30:00+09:00", "done": ["01-1"], "count": 0}):
        state.write_text(json.dumps(stale))
        fake.calls.clear()
        go(monkeypatch, tmp_path, fake, "2026-09-25T15:00", "--phase", "rest")
        assert ("beforeinfo", "01", 1) in fake.calls                         # 古い引き継ぎでは飛ばさない


def test_recheck_repredicts_on_the_spot_so_the_summary_strip_has_no_lag(tmp_path, monkeypatch):
    fake = CountingFetcher(exhibited=False)
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:00")                      # 展示はまだ：事前予想
    before = race(tmp_path, "0101")
    assert before["prediction"]["stage"] == "事前" and not run.has_exhibit(before["before"])
    fake.exhibited = True                                                     # 公式に展示が出た
    fake.calls.clear()
    idx = json.loads((tmp_path / "data" / "index.json").read_text())
    rc = run.recheck_exhibition(fake, "20260925", idx, datetime(2026, 9, 25, 15, 5, tzinfo=run.JST))
    assert rc["read"] == 2 and rc["found"] == 2
    assert [(j, r, x["stage"]) for j, r, x in rc["repredicted"]] == [("01", 1, "直前"), ("11", 1, "直前")]
    # 直前情報は1レース1回だけ読む（作り直しで読み直さない）。締切25分以内・展示まだ だけ
    assert sorted((j, r) for c, j, r in fake.calls if c == "beforeinfo") == [("01", 1), ("11", 1)]
    after = race(tmp_path, "0101")
    assert run.has_exhibit(after["before"]) and after["prediction"]["stage"] == "直前"   # 要約帯がその場で「直前予想」になる
    assert after["reco"]["stage"] == "直前" and before["reco"]["stage"] == "事前"   # オッズ・期待値・おすすめも作り直した予想で
    assert "before_live" not in after                                          # 表示用の分は使わない
    fake.calls.clear()
    assert run.recheck_exhibition(fake, "20260925", idx, datetime(2026, 9, 25, 15, 6, tzinfo=run.JST))["read"] == 0
    assert fake.calls == []                                                   # 取れたら同じ回で取り直さない


def test_recheck_falls_back_to_display_only_when_reprediction_stops(tmp_path, monkeypatch):
    """作り直しが途中で止まったとき（取得の上限など）は、今まで通り表示用（before_live）に入れ、計算に使うものは変えない"""
    fake = CountingFetcher(exhibited=False)
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:00")
    before = race(tmp_path, "0101")
    fake.exhibited = True

    def stop(*a):
        raise RuntimeError("request budget exhausted")
    monkeypatch.setattr(fake, "odds3t", stop)
    idx = json.loads((tmp_path / "data" / "index.json").read_text())
    rc = run.recheck_exhibition(fake, "20260925", idx, datetime(2026, 9, 25, 15, 5, tzinfo=run.JST))
    assert rc["found"] == 2 and rc["repredicted"] == []
    after = race(tmp_path, "0101")
    assert run.has_exhibit(after["before_live"]) and after["before_live"]["fetched_at"]
    for k in ("before", "prediction", "odds_pre", "value", "reco", "research_snapshot", "primary_slip",
              "research_fetched_at", "start_timing", "start_slit", "updated_at"):
        assert after.get(k) == before.get(k), k                              # 計算に使うものは変えない
    monkeypatch.undo()
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:10")                      # 次の通常の取得で予想に反映
    final = race(tmp_path, "0101")
    assert final["prediction"]["stage"] == "直前" and run.has_exhibit(final["before"])
    assert "before_live" not in final                                         # 表示用の分は片づける


def test_recheck_does_not_read_after_deadline_or_far_races(tmp_path, monkeypatch):
    fake = CountingFetcher(exhibited=False)
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")
    idx = json.loads((tmp_path / "data" / "index.json").read_text())
    fake.calls.clear()
    run.recheck_exhibition(fake, "20260925", idx, datetime(2026, 9, 25, 14, 50, tzinfo=run.JST))   # 1R の締切31分前
    run.recheck_exhibition(fake, "20260925", idx, datetime(2026, 9, 25, 15, 21, tzinfo=run.JST))   # 1R の締切ちょうど
    assert not [c for c in fake.calls if c[2] == 1]


def test_rest_phase_runs_recheck_after_the_normal_fetch(tmp_path, monkeypatch):
    fake = CountingFetcher(exhibited=False)
    go(monkeypatch, tmp_path, fake, "2026-09-25T13:30")
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:00", "--phase", "near")
    fake.exhibited = True
    go(monkeypatch, tmp_path, fake, "2026-09-25T15:03", "--phase", "rest")
    r1 = race(tmp_path, "0101")
    assert run.has_exhibit(r1["before"]) and r1["prediction"]["stage"] == "直前"   # 再確認でその場で作り直す（12/30）
    idx = json.loads((tmp_path / "data" / "index.json").read_text())
    assert idx["venues"][0]["races"][0]["stage"] == "直前"                   # トップの一覧（要約）にも同じ回で出る


def test_exhibition_tab_shows_live_recheck_until_normal_fetch_has_it():
    s = sitegen.Site()
    rl = {'boats': [{'frame': f, 'name': f'選手{f}', 'toban': str(4000 + f)} for f in range(1, 7)]}
    live = {'boats': [{'frame': f, 'exhibit_time': 6.60 + f / 100, 'tilt': 0.0} for f in range(1, 7)],
            'start_exhibition': [{'course': c, 'frame': c, 'st': 0.10 + c / 100, 'flag': ''} for c in range(1, 7)],
            'fetched_at': '2026-12-25T08:22:00+09:00'}
    race = {'date': '20261225', 'jcd': '23', 'rno': 1, 'deadline': '08:35', 'racelist': rl,
            'before': {'boats': [{'frame': f, 'tilt': 0.0} for f in range(1, 7)]}, 'before_live': live}
    assert sitegen.shown_before(race) is live
    html = s.ex_tab('20261225', '23', 1, race, {})
    assert '6.61' in html and '6.66' in html and '展示は先に表示しています' in html
    assert 'class="panel slit"' in s.slit_block(race)                       # スタート展示も出る
    normal = dict(race, before={'boats': [{'frame': f, 'exhibit_time': 6.90} for f in range(1, 7)]})
    assert sitegen.shown_before(normal) is normal['before']                  # 通常の取得が取れたらそちら
    html = s.ex_tab('20261225', '23', 1, normal, {})
    assert '6.90' in html and '6.61' not in html and '展示は先に表示しています' not in html
    race['oriten_live'] = {'items': ['一周', '直線'], 'rows': {'1': [36.20, 6.90]}}
    assert '詳細展示は未取得' not in s.oriten_block(race) and '36.20' in s.oriten_block(race)


def test_update_workflow_publishes_close_races_first_without_blocking():
    update = (ROOT / '.github/workflows/update.yml').read_text(encoding='utf-8')
    near, rest = update.index('scraper.run --phase near'), update.index('scraper.run --phase rest')
    first_publish = update.index('締切が近いレースを先に公開（Cloudflare Pages）')
    # 再利用データ → 速い経路（12/30）→ 今までの手順（先の取得・先の公開・残り）→ コミット
    assert update.index('actions/cache/restore@v4') < update.index('tools/fast_loop.py') < near < first_publish < rest < update.index('データをコミット')
    block = update[update.index('actions/cache/restore@v4') - 400:rest]
    assert block.count('continue-on-error: true') == 6                        # 再利用データ・速い経路・先の取得・生成・送るフォルダ・公開は失敗しても止めない
    assert "steps.near.outputs.publish_early == 'true'" in block              # 変わらない回・残りが少ない回は飛ばす
    assert update.count('actions/cache/restore@v4') == 1
    assert "steps.sitegen_near.outputs.cache_changed == 'true'" in update
    assert '.cache/' in (ROOT / '.gitignore').read_text(encoding='utf-8')     # 引き継ぎファイルはコミットしない
