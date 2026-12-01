from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

from scraper import tenkai_shadow as T
from scraper.odds import COMBOS
from scraper.research_snapshot import JST, capture, decision as snapshot_decision, mark_fetched
from tools.tenkai_forward import markdown, review

ROOT = Path(__file__).resolve().parent.parent


def race(ex=(6.80, 6.81, 6.90, 6.82, 6.83, 6.84), straight=(7.60, 7.61, 7.62, 7.50, 7.63, 7.64),
         gap=(0, -1, -1.2, -1.5, -3, -4), odds=None):
    """1〜6号艇が1〜6コース。既定は「4が直線1位・3の展示が6位」＝絞り成立型。人気は1〜6号艇の順。"""
    probs = [0.02 if c[0] == "4" else 0.6 / 100 for c in COMBOS]      # 4頭 40%、ほか 60%
    return {"date": "20261001", "jcd": "01", "rno": 1, "deadline": "12:00",
            "prediction": {"stage": "直前", "version": 31, "model_revision": "rev",
                           "boats": [{"frame": f, "course": f} for f in range(1, 7)],
                           "course_stats": {"boats": {"3": {"starts": 10, "kimarite": {"差し": 2}},
                                                      "4": {"starts": 20, "kimarite": {"まくり": 4}}}},
                           "tenkai": [{"type": "motor", "frame": 4, "makuri": 10, "n": 100}],
                           "bets": {"main": [{"combo": "1-2-3"}], "sub": [{"combo": "1-3-2"}]},
                           "p3": probs},
            "before": {"exhibition_done": True, "boats": [{"frame": f, "exhibit_time": ex[f - 1]} for f in range(1, 7)]},
            "oriten": {"items": ["一周", "直線"], "rows": {str(f): [37.0, straight[f - 1]] for f in range(1, 7)}},
            "start_slit": {"status": "ready", "boats": [{"frame": f, "course": f, "gap": gap[f - 1]} for f in range(1, 7)]},
            "odds_pre": {"at": "11:59", "v": odds or [100.0 + 10 * int(c[0]) for c in COMBOS]}}


def names(d):
    return [s["name"] for s in d["scenarios"]]


def test_shibori_raises_attacker_and_outer_heads():
    d = T.decision(race())
    assert names(d) == ["shibori"]
    assert d["heads"] == {"4": T.PARAMS["shibori_attack"], "5": 1.02} and d["boost"] == [4, 5]
    assert T.PARAMS["shibori_attack"] > 1      # 0.99 / 0.91
    assert d["features"]["course_makuri"]["4"] == 0.2 and d["features"]["motor_makuri"]["4"] == 0.1
    assert d["features"]["third_methods"] == {"差し": 2}
    # 券は上方補正した頭だけ。EV 1.10 以上・最大6点・ana_shadow と同じ形
    assert d["tickets"] and len(d["tickets"]) <= 6
    assert {t["combo"][0] for t in d["tickets"]} <= {"4", "5"}
    assert all(t["expected_return"] >= 1.10 and t["amount"] == 100 for t in d["tickets"])
    assert set(d["tickets"][0]) == {"combo", "amount", "probability", "odds", "expected_return"}


def test_kabe_needs_strong_wall_and_wall_not_behind_at_the_slit():
    strong = (6.78, 6.81, 6.80, 6.82, 6.83, 6.84)        # 3の展示2位
    d = T.decision(race(ex=strong))
    assert "kabe" in names(d) and d["boost"] == [1]
    assert d["heads"]["4"] < 1 and d["heads"]["5"] == 0.40
    q = T.adjust(race()["prediction"]["p3"], {int(k): v for k, v in d["heads"].items()})
    p = race()["prediction"]["p3"]
    assert sum(q[:20]) > sum(p[:20])                      # 再正規化でイン頭が上がる
    # スタートで壁が攻め手に負けている（gap が小さい）なら壁堅型にしない
    d = T.decision(race(ex=strong, gap=(0, -1, -3, -1.5, -3, -4)))
    assert "kabe" not in names(d)
    # スタートの到達gapが無ければ見送る
    r = race(ex=strong); r["start_slit"] = {"status": "missing"}
    assert "kabe" not in names(T.decision(r))


def test_shibori_3_when_four_is_not_the_attacker():
    d = T.decision(race(ex=(6.80, 6.90, 6.81, 6.82, 6.83, 6.84), straight=(7.60, 7.61, 7.50, 7.62, 7.63, 7.64)))
    assert names(d) == ["shibori_3"] and d["heads"] == {"3": T.PARAMS["shibori_attack"]}


def test_blind_spot_is_exhibition_first_with_popularity_3_to_5():
    odds = []
    for c in COMBOS:          # 人気は 1,2,3,4,5,6 の順
        odds.append({"1": 5.0, "2": 10.0, "3": 20.0, "4": 40.0, "5": 80.0, "6": 160.0}[c[0]])
    ex = (6.85, 6.86, 6.87, 6.80, 6.88, 6.89)             # 4（4番人気）が展示1位
    d = T.decision(race(ex=ex, straight=(7.5, 7.6, 7.7, 7.8, 7.9, 8.0), odds=odds))
    assert names(d) == ["blind"] and d["scenarios"][0]["popularity"] == 4 and d["heads"] == {"4": 1.2}
    ex = (6.80, 6.86, 6.87, 6.85, 6.88, 6.89)             # 1番人気が展示1位なら対象外
    assert T.decision(race(ex=ex, straight=(7.5, 7.6, 7.7, 7.8, 7.9, 8.0), odds=odds))["scenarios"] == []


def c2_race(lap=(37.3, 37.0, 37.2, 37.4, 37.5, 37.6), ex=(6.81, 6.80, 6.90, 6.82, 6.83, 6.84),
            straight=(7.65, 7.50, 7.62, 7.60, 7.63, 7.64)):
    """2が直線1位・展示1位・一周1位。4の直線は2位だが3の展示は6位なので、絞り型も同時に出る。"""
    r = race(ex=ex, straight=straight)
    r["oriten"]["rows"] = {str(f): [lap[f - 1], straight[f - 1]] for f in range(1, 7)}
    return r


def test_c2_attack_raises_course2_head_and_records_in_straight_rank():
    d = T.decision(c2_race())
    sc = next(s for s in d["scenarios"] if s["name"] == "c2_attack")
    assert sc == {"name": "c2_attack", "frame": 2, "in_straight_rank": 6, "boost": [2]}
    assert d["heads"]["2"] == 1.25 and 2 in d["boost"]
    assert d["features"]["lap_rank"]["2"] == 1
    p = c2_race()["prediction"]["p3"]
    q = T.adjust(p, {2: 1.25})
    assert sum(q[20:40]) > sum(p[20:40])                  # 2頭が上がる（COMBOS の 21〜40 番目が2頭）
    assert all(t["expected_return"] >= 1.10 for t in d["tickets"]) and len(d["tickets"]) <= 6
    # 進入が変わったら、展示時点で2コースにいる艇で見る（3号艇が2コース）
    r = c2_race(lap=(37.3, 37.2, 37.0, 37.4, 37.5, 37.6), ex=(6.81, 6.90, 6.80, 6.82, 6.83, 6.84),
                straight=(7.65, 7.62, 7.50, 7.60, 7.63, 7.64))
    r["prediction"]["boats"] = [{"frame": f, "course": {2: 3, 3: 2}.get(f, f)} for f in range(1, 7)]
    d = T.decision(r)
    sc = next(s for s in d["scenarios"] if s["name"] == "c2_attack")
    assert sc["frame"] == 3 and sc["boost"] == [3]
    # 展示1位で3番人気なので blind も出る。重なると係数は掛け合わせ（1.25×1.20）
    assert "blind" in names(d) and d["heads"]["3"] == round(1.25 * 1.20, 6)


def test_c2_attack_needs_all_three_ranks():
    assert "c2_attack" not in names(T.decision(c2_race(straight=(7.65, 7.55, 7.62, 7.50, 7.63, 7.64))))   # 直線2位
    assert "c2_attack" not in names(T.decision(c2_race(ex=(6.80, 6.83, 6.90, 6.81, 6.82, 6.84))))          # 展示4位
    assert "c2_attack" not in names(T.decision(c2_race(lap=(37.0, 37.3, 37.1, 37.4, 37.5, 37.6))))         # 一周3位
    # データ欠け（一周タイムが無い・展示が無い）なら見送る。例外も出さない
    r = c2_race(); r["oriten"] = {"items": ["直線"], "rows": {str(f): [v] for f, v in zip(range(1, 7), (7.65, 7.50, 7.62, 7.60, 7.63, 7.64))}}
    d = T.decision(r); assert "c2_attack" not in names(d) and "error" not in d
    r = c2_race(); r["before"]["boats"][1]["exhibit_time"] = None
    d = T.decision(r); assert d["scenarios"] == [] and "error" not in d
    r = c2_race(); r["oriten"]["rows"]["5"] = [37.5]
    assert "c2_attack" not in names(T.decision(r))


def test_c2_attack_is_counted_in_the_report_and_not_in_production():
    r = c2_race()
    dl = datetime(2026, 10, 1, 12, tzinfo=JST); at = dl - timedelta(seconds=10)
    for f in ("racelist", "before", "prediction", "odds_pre"):
        mark_fetched(r, f, at)
    r["racelist"] = {"boats": []}
    assert capture(r, at, dl)
    snap = r["research_snapshot"]
    assert snap["decision"]["tickets"] == [{"combo": "1-2-3", "amount": 100}, {"combo": "1-3-2", "amount": 100}]
    row = {**snap["inputs"], "decision": snap["decision"], "captured_at": snap["captured_at"],
           "deadline_at": snap["deadline_at"], "fetched_at": snap["fetched_at"], "provenance": "timestamped_pre_deadline",
           "result": {"finished": True, "trifecta": "2-4-3", "trifecta_payout": 22380, "refunded": []}}
    rep = review([row])
    a = rep["by_scenario"]["c2_attack"]
    assert a["races"] == 1 and a["head_hits"] == 1
    assert "| c2_attack | 1 | 100.0% |" in markdown(rep)


def test_needs_exhibition_stage_and_complete_inputs():
    r = race(); r["prediction"]["stage"] = "事前"
    assert T.decision(r)["tickets"] == [] and T.decision(r)["scenarios"] == []
    r = race(); r["odds_pre"]["v"] = r["odds_pre"]["v"][:119]
    assert T.decision(r)["scenarios"] == []
    r = race(); r["oriten"] = {}
    assert "shibori" not in names(T.decision(r))
    r = race(); r["prediction"]["boats"] = None             # 壊れた入力でも例外を出さない
    assert T.decision(r)["error"] and T.decision(r)["tickets"] == []


def test_shadow_does_not_touch_production_fields():
    r = race(); before = deepcopy(r)
    d = snapshot_decision(r)
    assert d["tenkai_scenario_shadow"]["protocol"] == T.PROTOCOL
    assert r == before                                       # 入力を書き換えない
    assert d["tickets"] == [{"combo": "1-2-3", "amount": 100}, {"combo": "1-3-2", "amount": 100}]
    # 本番の買い目・表示を作るコードはシャドーを読まない
    for f in ("scraper/predict.py", "scraper/primary_slip.py", "scraper/sitegen.py", "scraper/run.py", "site/app.js"):
        assert "tenkai_scenario" not in (ROOT / f).read_text(encoding="utf-8"), f


def fixed_row(trifecta, payout, **kw):
    r = race(**kw)
    dl = datetime(2026, 10, 1, 12, tzinfo=JST); at = dl - timedelta(seconds=10)
    for f in ("racelist", "before", "prediction", "odds_pre"):
        mark_fetched(r, f, at)
    r["racelist"] = {"boats": []}
    assert capture(r, at, dl)
    snap = r["research_snapshot"]
    return {**snap["inputs"], "decision": snap["decision"], "captured_at": snap["captured_at"],
            "deadline_at": snap["deadline_at"], "fetched_at": snap["fetched_at"],
            "provenance": "timestamped_pre_deadline",
            "result": {"finished": True, "trifecta": trifecta, "trifecta_payout": payout, "refunded": []}}


def test_report_by_scenario_daily_and_same_race_comparison():
    row = fixed_row("1-2-3", 1000)
    tk = row["decision"]["tenkai_scenario_shadow"]["tickets"]
    win = fixed_row(tk[0]["combo"], 15000); win["date"] = win["date"]
    rep = review([row, win])
    a = rep["by_scenario"]["shibori"]
    assert a["races"] == 2 and a["head_hits"] == 1 and a["head_hit_rate"] == 0.5
    assert a["hits"] == 1 and a["manshu_hits"] == 1 and a["invested"] == 200 * len(tk)
    assert a["roi"] == round(15000 / (200 * len(tk)), 4)
    assert rep["daily"]["20261001"]["shibori"]["races"] == 2
    same = rep["same_races"]
    assert same["tenkai_shadow"]["races"] == 2 and same["baseline_main_sub"]["races"] == 2
    assert same["control_uncorrected_same_heads_same_points"]["invested"] == same["tenkai_shadow"]["invested"]
    assert rep["period"]["status"] == "収集中"
    md = markdown(rep)
    assert "| shibori | 2 | 50.0% |" in md and "同じレース・同じ点数" in md


def test_report_rejects_changed_or_unfixed_tickets():
    row = fixed_row("1-2-3", 1000)
    bad = deepcopy(row); bad["decision"]["tenkai_scenario_shadow"]["tickets"].append({"combo": "4-1-2", "amount": 100})
    changed = deepcopy(row); changed["decision"]["tenkai_scenario_shadow"]["params"] = {**T.PARAMS, "blind_head": 1.5}
    legacy = deepcopy(row); legacy.pop("decision")
    rep = review([bad, changed, legacy])
    assert rep["by_scenario"] == {} and rep["same_races"]["tenkai_shadow"]["races"] == 0
    assert rep["excluded_reason_counts"] == {"fixed_tickets_mismatch": 1, "missing_or_changed_protocol": 1}


def test_report_counts_finished_races_not_yet_archived(tmp_path):
    """history ジョブがまだ月別履歴に保存していない日でも、同じ検証で集計に入る（ファイルは書かない）。"""
    import json
    from scraper.research_snapshot import archive, current_records
    r = race()
    dl = datetime(2026, 10, 1, 12, tzinfo=JST); at = dl - timedelta(seconds=10)
    for f in ("racelist", "before", "prediction", "odds_pre"):
        mark_fetched(r, f, at)
    r["racelist"] = {"boats": []}
    assert capture(r, at, dl)
    tk = r["research_snapshot"]["decision"]["tenkai_scenario_shadow"]["tickets"]
    r["result"] = {"finished": True, "trifecta": tk[0]["combo"], "trifecta_payout": 15000, "refunded": []}
    p = tmp_path / "site/data/races/20261001/0101.json"; p.parent.mkdir(parents=True)
    p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    unfinished = dict(r, rno=2, result={}); p.with_name("0102.json").write_text(json.dumps(unfinished), encoding="utf-8")
    rows = list(current_records(tmp_path).values())
    assert len(rows) == 1 and rows[0]["provenance"] == "timestamped_pre_deadline"
    assert not (tmp_path / "history").exists()                        # 月別履歴は書かない
    rep = review(rows)
    assert rep["by_scenario"]["shibori"]["races"] == 1 and rep["by_scenario"]["shibori"]["manshu_hits"] == 1
    # 保存済みなら保存した入力を使い、結果だけ新しいものにする（archive と同じ規則）
    archive(tmp_path)
    r["research_snapshot"]["decision"]["tenkai_scenario_shadow"]["tickets"] = []
    r["result"] = dict(r["result"], trifecta="1-2-3", trifecta_payout=1000)
    p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    row = current_records(tmp_path)[("20261001", "01", 1)]
    assert row["decision"]["tenkai_scenario_shadow"]["tickets"] == tk and row["result"]["trifecta"] == "1-2-3"
