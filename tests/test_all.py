import json
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from scraper import parse, predict as P, run  # noqa: E402


def test_index():
    v = parse.parse_index(fx.INDEX)
    assert [x["jcd"] for x in v] == ["01", "11"]
    assert v[0]["grade"] == "一般" and v[0]["timezone"] == "ナイター" and "最終日" in v[0]["day"]
    assert v[1]["grade"] == "G3"


def test_racelist():
    r = parse.parse_racelist(fx.racelist_html())
    assert r["deadlines"][1] == "15:21" and r["deadlines"][12] == "20:35"
    assert r["race_name"] == "一般 1800m"
    b = r["boats"]
    assert len(b) == 6 and b[0]["frame"] == 1 and b[5]["frame"] == 6
    assert b[0]["class"] == "A1" and b[0]["f"] == 1 and b[0]["avg_st"] == 0.18
    assert b[0]["nat_win"] == 6.1 and b[0]["motor_2"] == 31.0 and b[0]["weight"] == 53.0
    assert b[0]["name"] == "山下 流心" and b[0]["branch"] == "広島/広島"


def test_beforeinfo():
    bi = parse.parse_beforeinfo(fx.beforeinfo_html())
    assert bi["exhibition_done"]
    assert [b["exhibit_time"] for b in bi["boats"]] == [6.83, 6.71, 6.88, 6.89, 6.66, 6.81]
    assert bi["boats"][2]["propeller"] == "新" and bi["boats"][5]["parts"] == ["ピストン"]
    assert bi["boats"][3]["adjust_weight"] == 1.0
    st = bi["start_exhibition"]
    assert [s["frame"] for s in st] == [1, 2, 3, 5, 6, 4]
    assert st[0]["st"] == -0.08 and st[0]["flag"] == "F" and st[5]["st"] == 0.05
    w = bi["weather"]
    assert w == {"as_of": "14:55", "air_temp": 24.0, "weather": "曇り", "wind_speed": 4.0,
                 "water_temp": 23.0, "wave_cm": 3.0, "wind_dir": 10}


def test_beforeinfo_not_yet():
    bi = parse.parse_beforeinfo(fx.beforeinfo_html(exhibited=False))
    assert not bi["exhibition_done"] and bi["start_exhibition"] == []


def test_result():
    r = parse.parse_result(fx.RESULT)
    assert r["trifecta"] == "1-5-4" and r["trifecta_payout"] == 5060
    assert r["exacta"] == "1-5" and r["exacta_payout"] == 1230 and r["kimarite"] == "逃げ"
    assert r["win"] == 1 and r["win_payout"] == 150
    assert r["trifecta_ninki"] == 16
    assert [x["st"] for x in r["start"]] == [0.10, 0.15, 0.12, 0.02, 0.02, -0.01] and r["start"][3]["note"] == "まくり" and r["start"][5]["flag"] == "F"
    assert [o["frame"] for o in r["order"]] == [1, 5, 4] and r["order"][0]["place"] == "1" and r["order"][1]["name"] == "鈴木一郎"


def test_wind():
    assert P.wind_info(5, 4)["type"] == "追い風"
    assert P.wind_info(13, 4)["type"] == "向かい風"
    assert P.wind_info(1, 4)["type"] == "横風"
    assert P.wind_info(9, 0)["type"] == "無風"


def test_predict():
    rl = parse.parse_racelist(fx.racelist_html())
    bi = parse.parse_beforeinfo(fx.beforeinfo_html())
    p = P.predict("01", rl, bi)
    assert p["stage"] == "直前" and p["entry"] == [1, 2, 3, 5, 6, 4] and p["entry_changed"]
    assert abs(sum(b["p_win"] for b in p["boats"]) - 1) < 1e-3
    assert abs(sum(b["p_top3"] for b in p["boats"]) - 3) < 1e-2
    assert 3 <= len(p["bets"]["main"]) <= 6 and (len(p["bets"]["main"]) + len(p["bets"]["sub"]) <= 11 or (p["bets"]["mode"] == "attack" and len(p["bets"]["sub"]) <= 6) or p["bets"]["mode"] == "honmei")
    assert len({b["combo"] for b in p["bets"]["main"] + p["bets"]["sub"]}) == p["points"]
    # 1号艇は A1・全国勝率トップ・イン → 最有力
    assert max(p["boats"], key=lambda b: b["p_win"])["frame"] == 1
    json.dumps(p, ensure_ascii=False)
    pre = P.predict("01", rl, None)
    assert pre["stage"] == "事前" and pre["entry"] == [1, 2, 3, 4, 5, 6]


class FakeFetcher:
    def __init__(self, finished=True):
        self.count = 0
        self.exhausted = False
        self.finished = finished

    def index(self, hd):
        self.count += 1
        return fx.INDEX

    def racelist(self, jcd, rno, hd):
        self.count += 1
        return fx.racelist_html()

    def beforeinfo(self, jcd, rno, hd):
        self.count += 1
        return fx.beforeinfo_html()

    def odds3t(self, jcd, rno, hd):
        self.count += 1
        # 1着が1号艇の目は安く、それ以外は高い架空オッズ（公式の並び：列=1着艇）
        cells = []
        for row in range(20):
            for col in range(6):
                o = 8.0 + row * 2 if col == 0 else 150.0 + row * 10
                cells.append(f'<td class="oddsPoint">{o:.1f}</td>')
        return "<table>" + "".join(cells) + "</table>"

    def odds2tf(self, jcd, rno, hd):
        self.count += 1
        return "".join(f'<td class="oddsPoint">{5.0 + i}</td>' for i in range(45))

    def oddstf(self, jcd, rno, hd):
        self.count += 1
        return "".join(f'<td class="oddsPoint">{o}</td>' for o in ("1.8", "4.5", "6.0", "12.0", "25.0", "40.0", "1.0-1.2"))

    def result(self, jcd, rno, hd):
        self.count += 1
        return fx.RESULT if self.finished else "<main></main>"


def simulate_run(monkeypatch, timestamp):
    """Both the job clock and receipt clock belong to the simulated fixture day."""
    fixed = datetime.fromisoformat(timestamp).replace(tzinfo=run.JST)
    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return fixed.astimezone(zone) if zone else fixed
    monkeypatch.setattr(run, 'datetime', Clock)
    run.main(['--now', timestamp])


def test_run_cycle(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "DATA", tmp_path)
    fake = FakeFetcher()
    monkeypatch.setattr(run, "Fetcher", lambda max_requests: fake)
    # 1R 締切 15:21 の 7 分前：直前予想が出る
    simulate_run(monkeypatch, "2026-09-25T15:14")
    idx = json.loads((tmp_path / "index.json").read_text())
    r1 = idx["venues"][0]["races"][0]
    assert r1["stage"] == "直前" and r1["honmei"]
    race = json.loads((tmp_path / "races/20260925/0101.json").read_text())
    assert race["before_final"] and race["prediction"]["made_at"] == "15:14"
    assert race["value"]["at"] == "15:14" and "bets" in race["value"] and len(race["prediction"]["p3"]) == 120
    assert race["odds_pre"]["v"][0] == 8.0 and race["odds_pre"]["v"][20] == 150.0
    assert "verdict" in race["reco"] and race["reco"]["rule"]["min_comp"] == 5.0
    assert race["odds_pre"]["ex"]["1-2"] == 5.0 and race["odds_pre"]["ex"]["2-1"] == 6.0 and race["value"]["final"]
    # 締切 20 分後：結果取得・的中判定。予想は固定されている
    simulate_run(monkeypatch, "2026-09-25T15:41")
    race = json.loads((tmp_path / "races/20260925/0101.json").read_text())
    assert race["result"]["trifecta"] == "1-5-4" and race["hit"] is not None
    assert race["prediction"]["made_at"] == "15:14"
    assert race["odds_final"][0] == 8.0 and race["odds_pre"]["v"][0] == 8.0
    if race["value"]["bets"]:
        assert "value_hit" in race and race["v_invest"] == 100 * len(race["value"]["bets"])
    stats = json.loads((tmp_path / "stats.json").read_text())
    assert stats["all"]["races"] >= 1


def test_midnight_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "DATA", tmp_path)
    fake = FakeFetcher()
    monkeypatch.setattr(run, "Fetcher", lambda max_requests: fake)
    simulate_run(monkeypatch, "2026-09-25T15:14")
    # 23時台：当日のまま
    simulate_run(monkeypatch, "2026-09-25T23:30")
    assert json.loads((tmp_path / "index.json").read_text())["date"] == "20260925"
    # 0時：翌日の出走表が未公開なら前日を維持
    monkeypatch.setattr(run, "init_day", lambda f, d: {"date": d, "venues": [{"jcd": "01", "name": "桐生", "races": []}]})
    simulate_run(monkeypatch, "2026-09-26T00:05")
    assert json.loads((tmp_path / "index.json").read_text())["date"] == "20260925"
    # 公開されたら一斉に切替、朝のうちに出走表と予想を作る
    monkeypatch.undo()
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setattr(run, "Fetcher", lambda max_requests: fake)
    simulate_run(monkeypatch, "2026-09-26T00:15")
    idx = json.loads((tmp_path / "index.json").read_text())
    assert idx["date"] == "20260926"
    race = json.loads((tmp_path / "races/20260926/0101.json").read_text())
    assert race["racelist"] and race["prediction"] and "before" not in race
    assert (tmp_path / "races/20260925/0101.json").exists()


def test_motor_adj_current():
    from scraper import motoradj
    def race(d, rno, places, mno_off=0, m2=30.0):
        E = [[f, f"40{f}0", f, 15, "", places[f - 1], 670, ["B1", 5.0, 30.0, 5.0, 30.0, m2, 30.0, 30, 52], f + mno_off] for f in range(1, 7)]
        return [d, "01", rno, "逃げ", "", 0, 0, 1, "", 0, 0, E]
    old = [race("20250101", 1, [1, 2, 3, 4, 5, 6], m2=None)]
    for e in old[0][11]:
        e[8] = None
    renew = [race("20260101", r, [1, 2, 3, 4, 5, 6], m2=0.0) for r in range(1, 5)]       # 入れ替え（全艇0.00）
    later = [race("20260105", r, [6, 5, 4, 3, 2, 1], m2=40.0) for r in range(1, 13)]     # 6号機がずっと1着
    cur = motoradj.current(old + renew + later)
    assert cur["01"]["6"] > 0 > cur["01"]["1"]


def test_final_odds_fetched_once_for_every_finished_race(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "DATA", tmp_path)
    fake = FakeFetcher()
    monkeypatch.setattr(run, "Fetcher", lambda max_requests: fake)
    simulate_run(monkeypatch, "2026-09-25T15:14")
    path = tmp_path / "races/20260925/0101.json"
    race = json.loads(path.read_text())
    race.pop("reco", None)      # 買い目（reco）が無いレースでも確定オッズを取る
    path.write_text(json.dumps(race))
    calls = []
    real = fake.odds3t
    fake.odds3t = lambda *a: calls.append(a) or real(*a)
    simulate_run(monkeypatch, "2026-09-25T15:41")
    race = json.loads(path.read_text())
    assert race["result"]["finished"] and race["odds_final"][0] == 8.0 and "reco" not in race
    n = len([c for c in calls if c[1] == 1])
    simulate_run(monkeypatch, "2026-09-25T15:50")
    assert len([c for c in calls if c[1] == 1]) == n    # 取ったら2回目は取らない


def test_early_odds_refreshed_for_display_only(tmp_path, monkeypatch):
    """締切35分より前でも公式のオッズを表示用に取る（odds_early。10分ごとに取り直す）。計算は odds_pre だけ。"""
    monkeypatch.setattr(run, "DATA", tmp_path)
    fake = FakeFetcher()
    monkeypatch.setattr(run, "Fetcher", lambda max_requests: fake)
    real = fake.odds3t
    fake.odds3t = lambda *a: "<main></main>"            # 発売前：空。何も入れない
    simulate_run(monkeypatch, "2026-09-25T09:00")
    path = tmp_path / "races/20260925/0101.json"
    race = json.loads(path.read_text())
    assert race["racelist"] and "odds_early" not in race and "odds_pre" not in race
    import re as _re
    zeros = _re.sub(r'(class="oddsPoint[^"]*">)[^<]*', r'\g<1>0.0', real("01", 1, "20260925"))
    assert run.O.parse_odds3t(zeros) and not run.has_odds(run.O.parse_odds3t(zeros))
    two = []
    real2 = fake.odds2tf
    fake.odds2tf = lambda *a: two.append(a) or real2(*a)
    fake.odds3t = lambda *a: zeros                      # 発売前：公式は120マス全部 0.0。時刻だけ残し、表示はしない
    simulate_run(monkeypatch, "2026-09-25T09:30")
    assert json.loads(path.read_text())["odds_early"]["at"] == "09:30"
    assert not [c for c in two if c[1] == 1]             # 発売前は2連単を取りに行かない
    zcalls = []
    fake.odds3t = lambda *a: zcalls.append(a) or zeros
    simulate_run(monkeypatch, "2026-09-25T09:35")
    assert not [c for c in zcalls if c[1] == 1]          # 発売前でも、10分たつまでは取り直さない
    fake.odds3t = real                                   # 発売開始：取れたら保存
    simulate_run(monkeypatch, "2026-09-25T10:00")
    race = json.loads(path.read_text())
    assert race["odds_early"]["at"] == "10:00" and race["odds_early"]["v"][0] == 8.0
    assert race["odds_early"]["ex"]["1-2"] == 5.0
    for k in ("odds_pre", "value", "reco", "honmei", "seme", "tsuke"):
        assert k not in race, k                          # オッズを使う計算は odds_early では動かない
    root = Path(__file__).resolve().parent.parent
    for m in ("odds.py", "predict.py", "primary_slip.py", "research_snapshot.py", "research_ledger.py",
              "tenkai_shadow.py", "in_survivor.py", "ana_evaluation.py"):
        f = root / "scraper" / m
        if f.exists():
            assert "odds_early" not in f.read_text(encoding="utf-8"), m
    snap = race.get("research_snapshot") or {}
    assert "odds_early" not in json.dumps(snap)
    calls = []
    fake.odds3t = lambda *a: calls.append(a) or real(*a)
    simulate_run(monkeypatch, "2026-09-25T10:05")
    assert not [c for c in calls if c[1] == 1]           # 10分たつまでは取り直さない
    assert json.loads(path.read_text())["odds_early"]["at"] == "10:00"
    simulate_run(monkeypatch, "2026-09-25T10:10")
    assert [c for c in calls if c[1] == 1]               # 10分たったら取り直す
    assert json.loads(path.read_text())["odds_early"]["at"] == "10:10"
    # その回の取得が上限（ODDS_EARLY_MAX_COUNT）に達していたら、締切35分前より前のオッズは次の回へ
    monkeypatch.setattr(run, "ODDS_EARLY_MAX_COUNT", 0)
    calls.clear()
    simulate_run(monkeypatch, "2026-09-25T10:20")
    assert not [c for c in calls if c[1] == 1]
    assert json.loads(path.read_text())["odds_early"]["at"] == "10:10"
    monkeypatch.setattr(run, "ODDS_EARLY_MAX_COUNT", 250)
    # 締切35分前の窓：従来どおり odds_pre を取り、計算は odds_pre で行う
    simulate_run(monkeypatch, "2026-09-25T15:14")
    race = json.loads(path.read_text())
    assert race["odds_pre"]["at"] == "15:14" and race["value"]["at"] == "15:14" and race["reco"]["at"] == "15:14"
    assert race["odds_early"]["at"] == "10:10"
