from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

from scraper import in_value_shadow as V
from scraper.odds import COMBOS
from scraper.research_snapshot import JST, capture, decision as snapshot_decision, mark_fetched
from tools.in_value_forward import markdown, review

ROOT = Path(__file__).resolve().parent.parent


def k(date, jcd, kim, entries):
    """Kファイルの形。entries = [(登番, コース, 着)]"""
    return [date, jcd, 1, kim, "", 0, 0, 0, "", 0, 0, [[c, t, c, 15, "", f, 680, []] for t, c, f in entries]]


def records():
    six = lambda win_in: [("A", 1, 1 if win_in else 2), ("B", 2, 2 if win_in else 1), ("C", 3, 3), ("D", 4, 4), ("E", 5, 5), ("F", 6, 6)]
    return [k("20261210", "01", "逃げ", six(True)),        # 3日前・今節
            k("20261212", "01", "差し", six(False)),       # 1日前・2コースの差し
            k("20261213", "01", "逃げ", six(True)),        # 当日：使わない
            k("20260101", "02", "逃げ", six(True)),        # 1年より前・2年以内：当地2年（場02）だけ
            k("20241201", "01", "逃げ", six(True))]        # 2年より前：使わない


def test_materials_use_only_days_before_and_the_right_windows():
    m = V.build_materials("20261213", records())
    assert m["as_of"] == "20261213" and m["last_result_date"] == "20261212"
    assert m["in"]["A"]["1m"] == [2, 1, 1, 0, 0]               # 逃げ1・差され1
    assert m["in"]["A"]["1y"] == [3, 2, 1, 0, 0]                # 2026-01-01（場02）も1年以内
    assert m["local"]["A"] == {"01": [2, 1], "02": [1, 1]}
    assert m["attack"]["B"]["2"] == [3, 1, 0, 0]               # 2コースで3走・差し1勝
    assert sorted(m["meet"]["A"]) == [[1, "01", 2], [3, "01", 1]]


def race(odds=None, p3=None, date="20261214"):
    """1〜6号艇が1〜6コース。AIはインを強く、市場は弱めに見る形。"""
    probs = p3 or [(0.8 / 20 if c[0] == "1" else 0.2 / 100) for c in COMBOS]
    return {"date": date, "jcd": "01", "rno": 1, "deadline": "12:00",
            "prediction": {"stage": "直前", "version": 31, "model_revision": "rev", "entry": [1, 2, 3, 4, 5, 6],
                           "boats": [{"frame": f, "course": f} for f in range(1, 7)],
                           "bets": {"main": [{"combo": "1-2-3"}], "sub": [{"combo": "1-3-2"}]}, "p3": probs},
            "racelist": {"title": "x", "boats": [{"frame": f, "toban": "ABCDEF"[f - 1], "class": "A1", "nat_win": 6.0, "motor_no": f}
                                                 for f in range(1, 7)]},
            "before": {"exhibition_done": True, "weather": {"wind_dir": 1, "wind_speed": 1, "wave_cm": 1},
                       "boats": [{"frame": f, "exhibit_time": 6.80 + f / 100} for f in range(1, 7)]},
            "primary_slip": {"tickets": ["1-2-3", "1-3-2", "2-1-3"]},
            "odds_pre": {"at": "11:59", "v": odds or [(15.0 if c[0] == "1" else 80.0) for c in COMBOS]}}


MAT = V.build_materials("20261214", records())


def test_tickets_value_band_max3_and_synthetic_floor():
    odds = [9.0, 12.0, 40.0, 60.0, 7.0] + [100.0] * 115
    probs = [0.2, 0.2, 0.05, 0.05, 0.3] + [0.2 / 115] * 115
    inv = [1 / o for o in odds]; s = sum(inv); q = [x / s for x in inv]
    tk = V.tickets(probs, odds, int(COMBOS[0][0]), q)
    combos = [t["combo"] for t in tk]
    assert COMBOS[3] not in combos and COMBOS[4] not in combos       # 50倍以上・8倍未満は対象外
    assert len(tk) <= V.PARAMS["max_tickets"]
    assert V.synthetic(tk) >= V.PARAMS["min_synthetic_odds"]
    assert all(t["probability"] >= 1.3 * t["market"] for t in tk)
    # 合成5倍が立たなければ、安い目から外していく
    many = V.tickets([0.3, 0.3, 0.3] + [0.1 / 117] * 117, [8.5, 9.0, 9.5] + [100.0] * 117, int(COMBOS[0][0]),
                     [0.01] * 120)
    assert [t["combo"] for t in many] == [COMBOS[2]] and V.synthetic(many) == 9.5   # 8.5→9.0 の順に外す


def test_decision_records_judgement_and_status():
    d = V.decision(race(), field={}, mat=MAT)
    assert d["protocol"] == V.PROTOCOL and d["weights_id"] == V.weights()["id"]
    assert d["status"] in ("bet", "skip", "not_target") and 0 < d["in_p"] < 1
    assert d["in_frame"] == 1 and d["market_in"] < d["ai_in"]
    if d["status"] == "bet":
        assert {t["combo"][0] for t in d["tickets"]} == {"1"} and d["synthetic_odds"] >= 5
    # 判定が低ければ対象外（AIも市場もインを弱く見る）
    weak = race(p3=[(0.1 / 20 if c[0] == "1" else 0.9 / 100) for c in COMBOS], odds=[(60.0 if c[0] == "1" else 10.0) for c in COMBOS])
    d = V.decision(weak, field={}, mat=MAT)
    assert d["status"] == "not_target" and d["tickets"] == [] and d["skip_reason"]


def test_decision_needs_materials_of_the_day_and_complete_inputs():
    assert V.decision(race(date="20000101"), field={}, mat=None)["status"] == "no_input"   # 材料が無い（ファイルの日付違い。毎朝の材料の日付と重ならない日）
    r = race(); r["prediction"]["stage"] = "事前"
    assert V.decision(r, field={}, mat=MAT)["status"] == "no_input"
    r = race(); r["odds_pre"]["v"] = r["odds_pre"]["v"][:119]
    assert V.decision(r, field={}, mat=MAT)["status"] == "no_input"
    r = race(); r["racelist"] = None                                      # 壊れた入力でも例外を出さない
    d = V.decision(r, field={}, mat=MAT)
    assert d["status"] == "no_input" and d["tickets"] == []


def test_weights_are_fixed_and_complete():
    w = V.weights()
    assert w["protocol"] == V.PROTOCOL and len(w["id"]) == 16
    assert set(w["names"]) == set(V.vec(V.numbers(race(), {c: c for c in range(1, 7)}, .5, .6, MAT, {}, w))) == set(w["w"])


def test_shadow_does_not_touch_production_fields():
    r = race(); before = deepcopy(r)
    d = snapshot_decision(r)
    assert d["in_value_shadow"]["protocol"] == V.PROTOCOL
    assert r == before
    for f in ("scraper/predict.py", "scraper/primary_slip.py", "scraper/sitegen.py", "scraper/run.py", "site/app.js"):
        assert "in_value" not in (ROOT / f).read_text(encoding="utf-8"), f


def fixed_row(trifecta, payout, monkeypatch, day=14):
    monkeypatch.setattr(V, "materials", lambda date: MAT)
    import scraper.arechu_pick as ap
    monkeypatch.setattr(ap, "snapshot", lambda date: {})
    r = race(date=f"202612{day}")
    dl = datetime(2026, 12, day, 12, tzinfo=JST); at = dl - timedelta(seconds=10)
    for f in ("racelist", "before", "prediction", "odds_pre"):
        mark_fetched(r, f, at)
    assert capture(r, at, dl)
    snap = r["research_snapshot"]
    return {**snap["inputs"], "decision": snap["decision"], "captured_at": snap["captured_at"],
            "deadline_at": snap["deadline_at"], "fetched_at": snap["fetched_at"],
            "provenance": "timestamped_pre_deadline",
            "result": {"finished": True, "trifecta": trifecta, "trifecta_payout": payout, "refunded": []}}


def test_report_weekly_and_same_race_comparison(monkeypatch):
    row = fixed_row("2-1-3", 3000, monkeypatch)
    s = row["decision"]["in_value_shadow"]
    assert s["status"] == "bet", s
    tk = s["tickets"]
    win = fixed_row(tk[0]["combo"], 2500, monkeypatch, day=21)
    rep = review([row, win])
    t = rep["total"]
    assert t["買った"] == 2 and t["的中"] == 1 and t["投資"] == 200 * len(tk) and t["払戻"] == 2500
    assert t["インの1着率（買ったレース）"] == 0.5
    assert list(rep["weekly"]) == ["第1週 12/14〜12/20", "第2週 12/21〜12/27"]
    b = t["同じレースの本線＋押さえ"]
    assert tk[0]["combo"] == "1-2-3"                                    # 同じオッズなら組番の順
    assert b["races"] == 2 and b["点数"] == 6 and b["的中"] == 2 and b["投資"] == 600   # 2-1-3 と 1-2-3 が当たり
    assert [c["状態"] for c in rep["checkpoints"]] == ["まだ", "まだ"]
    md = markdown(rep)
    assert "| 通算 | 2 |" in md and "第2週" in md


def test_report_rejects_changed_or_unfixed_tickets(monkeypatch):
    row = fixed_row("2-1-3", 3000, monkeypatch)
    bad = deepcopy(row); bad["decision"]["in_value_shadow"]["tickets"].append({"combo": "1-6-5", "amount": 100, "odds": 30.0})
    changed = deepcopy(row); changed["decision"]["in_value_shadow"]["params"] = {**V.PARAMS, "odds_min": 5}
    reweighted = deepcopy(row); reweighted["decision"]["in_value_shadow"]["weights_id"] = "other"
    rep = review([bad, changed, reweighted])
    assert rep["total"]["買った"] == 0
    assert rep["excluded_reason_counts"] == {"fixed_tickets_mismatch": 1, "missing_or_changed_protocol": 2}
