"""展開シナリオ補正のシャドー（研究用の仮想購入）。本番の買い目・表示には使わない。

攻め手の「伸び」（直線タイム順位）と壁の「抵抗力」（展示タイム順位・スタートの到達gap）から
展開のシナリオを判定し、AIの3連単確率 p3 に頭ごとの係数を掛けて再正規化する。
補正後の確率×締切前オッズで券を最大6点選び、decision.tenkai_scenario_shadow に固定するだけ。
primary_slip / reco / value / アナ表示はこのモジュールを読まない。

使うのは締切前に保存済みのデータだけ（新しい取得はしない）：
  prediction（p3・各艇のコース・course_stats・tenkai）、before（展示タイム）、
  oriten（直線タイム）、start_slit（到達gap）、odds_pre（3連単オッズ）

係数の根拠（2026-09〜11・研究アーカイブ 5,878 レースの実測。比＝実勝率÷市場の織り込み）
  4コース直線1位（全体）              ：4の勝率 12.0% vs 市場 13.2%、比 0.91
  4直線1位 × 3の展示が下位（壁が弱い）：4 比 0.99（13.9%）、5 比 1.02（7.6%）
  4直線1位 × 3の展示が上位（壁が強い）：4 比 0.90（10.4%）、5 比 0.40（2.8%）、1コース勝率 56.4%
  人気4番手 × 展示タイム1位             ：実勝率 10.3% vs 市場 8.6%、比 1.20（n=974）
  2コースが直線1位 × 展示2位以内 × 一周2位以内（2026-09〜11・利用可能 4,328 レース、n=191）
                                        ：2の勝率 28.8% vs 市場 23.1%、比 1.25。勝ちのまくりは約27%
係数の決め方（初期値。シャドー期間中はバックテストで動かさない。変えるときは実測比と理由をここに書く）
  - 攻め手（4）の係数は「シナリオの比 ÷ 4直線1位全体の比 0.91」。
    p3 のモデルは展示・直線をすでに加味しているので、直線1位という条件の上に
    壁の強弱が足す分だけを掛ける（絞り 0.99/0.91≈1.088、壁堅 0.90/0.91≈0.989）。
  - 5の係数は親グループの比が無いので、シナリオの比をそのまま使う（絞り 1.02、壁堅 0.40）。
  - イン頭の上方補正は、攻め手と5を下げたあとの再正規化で行う。イン単独の比は測っていないので掛けない。
  - 6コースは測っていないので触らない。
  - 3コースが攻め手の絞り型（shibori_3）は実測が無い。攻め手だけ4の係数を借り（外は据え置き）、別シナリオ名で記録して集計を分ける。
  - 2コース攻め型（c2_attack）は、2の頭に実測比 1.25 をそのまま掛ける（指示 2026-11-29）。
    イン直線4位以下のサブ条件（n=81・回収率110.7%）はノイズ範囲なので条件にせず、in_straight_rank を記録して後で切り分ける。
"""
from __future__ import annotations

import math

from .odds import COMBOS

PROTOCOL = "tenkai_scenario_v1"
BASE_STRAIGHT1_RATIO = 0.91
PARAMS = {
    # 判定のしきい値
    "attack_straight_rank_max": 2,     # 攻め手：直線タイム 1〜2位
    "wall_weak_ex_rank_min": 4,        # 壁の展示が下位：6艇中 4〜6位
    "wall_strong_ex_rank_max": 3,      # 壁の展示が上位：6艇中 1〜3位
    "blind_popularity": [3, 4, 5],     # 展示盲点：人気（3連単オッズから出した1着の見込み）3〜5番手
    # 係数（上の docstring の実測比から）
    "shibori_attack": round(0.99 / BASE_STRAIGHT1_RATIO, 4),
    "shibori_outer": 1.02,
    "kabe_attack": round(0.90 / BASE_STRAIGHT1_RATIO, 4),
    "kabe_outer": 0.40,
    "blind_head": 1.20,
    # 2コース攻め型：2コースが直線1位・展示2位以内・一周2位以内
    "c2_straight_rank_max": 1,
    "c2_ex_rank_max": 2,
    "c2_lap_rank_max": 2,
    "c2_head": 1.25,
    # 券の選び方（ana_shadow と同じ形の券。点数とEVの下限は指示書どおり）
    "min_probability": .01,
    "min_expected_return": 1.10,
    "max_tickets": 6,
    "amount": 100,
}


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def ranks(values):
    """6艇そろう項目だけ順位にする（小さいほど速い）。同タイムは同順位。"""
    if set(values) != set(range(1, 7)) or not all(finite(v) and v > 0 for v in values.values()):
        return {}
    return {f: 1 + sum(v < values[f] - 1e-9 for v in values.values()) for f in values}


def popularity(odds):
    """3連単オッズから、各艇の1着の見込み（1/オッズの合計）順の人気。1が1番人気。"""
    w = {f: 0.0 for f in range(1, 7)}
    for c, o in zip(COMBOS, odds):
        w[int(c[0])] += 1 / o
    order = sorted(w, key=lambda f: (-w[f], f))
    return {f: i + 1 for i, f in enumerate(order)}


def features(race):
    """締切前の保存データから特徴量を作る。そろわない項目は空にして、その判定を見送る。"""
    p = race.get("prediction") or {}
    course = {b["frame"]: b.get("course") for b in p.get("boats", []) if b.get("frame") in range(1, 7)}
    if sorted(course.values()) != list(range(1, 7)):
        return None
    frame_at = {c: f for f, c in course.items()}
    ex = ranks({b.get("frame"): b.get("exhibit_time") for b in (race.get("before") or {}).get("boats", [])})
    ori = race.get("oriten") or {}

    def ori_rank(item):
        if item not in (ori.get("items") or []):
            return {}
        i = ori["items"].index(item)
        return ranks({int(f): v[i] for f, v in (ori.get("rows") or {}).items() if len(v) > i})

    straight, lap = ori_rank("直線"), ori_rank("一周")
    slit = race.get("start_slit") or {}
    gap = {}
    if slit.get("status") == "ready":
        gap = {b["frame"]: b["gap"] for b in slit.get("boats", []) if finite(b.get("gap")) and b.get("frame") in course}
        if len(gap) != 6:
            gap = {}
    profiles = (p.get("course_stats") or {}).get("boats") or {}

    def prof(f):
        return profiles.get(str(f)) or profiles.get(f) or {}

    makuri = {}
    for f in range(1, 7):
        pr = prof(f)
        if (pr.get("starts") or 0) > 0:
            makuri[f] = round((pr.get("kimarite") or {}).get("まくり", 0) / pr["starts"], 4)
    motor_makuri = {t["frame"]: round(t["makuri"] / t["n"], 4) for t in p.get("tenkai") or []
                    if t.get("type") == "motor" and t.get("frame") in course and t.get("n")}
    return {"frame_at": frame_at, "ex_rank": ex, "straight_rank": straight, "lap_rank": lap, "slit_gap": gap,
            "third_methods": prof(frame_at[3]).get("kimarite"),
            "course_makuri": makuri, "motor_makuri": motor_makuri}


def scenarios(feat, odds):
    """シナリオと頭ごとの係数。結果は見ない。"""
    out, heads = [], {}
    fa, ex, st, gap = feat["frame_at"], feat["ex_rank"], feat["straight_rank"], feat["slit_gap"]

    def mult(f, k):
        heads[f] = round(heads.get(f, 1.0) * k, 6)

    if ex and st:
        for att_c, name in ((4, "shibori"), (3, "shibori_3")):
            att, wall, outer = fa[att_c], fa[att_c - 1], fa[att_c + 1]
            if st[att] <= PARAMS["attack_straight_rank_max"] and ex[wall] >= PARAMS["wall_weak_ex_rank_min"]:
                if att_c == 4:
                    out.append({"name": name, "attack": att, "wall": wall, "boost": [att, outer]})
                    mult(att, PARAMS["shibori_attack"]); mult(outer, PARAMS["shibori_outer"])
                else:   # 3が攻め手：実測なし。攻め手だけ4の係数を借り、外は据え置き
                    out.append({"name": name, "attack": att, "wall": wall, "boost": [att]})
                    mult(att, PARAMS["shibori_attack"])
                break    # 4が攻め手なら3の形は見ない（同じレースで二重に掛けない）
        att, wall, outer = fa[4], fa[3], fa[5]
        if (st[att] <= PARAMS["attack_straight_rank_max"] and ex[wall] <= PARAMS["wall_strong_ex_rank_max"]
                and gap and gap[wall] >= gap[att]):
            out.append({"name": "kabe", "attack": att, "wall": wall, "boost": [fa[1]]})
            mult(att, PARAMS["kabe_attack"]); mult(outer, PARAMS["kabe_outer"])
    lap = feat.get("lap_rank") or {}
    if ex and st and lap:     # 2コース攻め型。直線・一周・展示がそろわなければ見送る
        c2 = fa[2]
        if (st[c2] <= PARAMS["c2_straight_rank_max"] and ex[c2] <= PARAMS["c2_ex_rank_max"]
                and lap[c2] <= PARAMS["c2_lap_rank_max"]):
            out.append({"name": "c2_attack", "frame": c2, "in_straight_rank": st[fa[1]], "boost": [c2]})
            mult(c2, PARAMS["c2_head"])
    if ex:
        pop = popularity(odds)
        top = [f for f in range(1, 7) if ex.get(f) == 1]
        for f in top:
            if pop[f] in PARAMS["blind_popularity"]:
                out.append({"name": "blind", "frame": f, "popularity": pop[f], "boost": [f]})
                mult(f, PARAMS["blind_head"])
    return out, heads


def adjust(probs, heads):
    """頭ごとに掛けて合計1に戻す。"""
    q = [p * heads.get(int(c[0]), 1.0) for c, p in zip(COMBOS, probs)]
    s = sum(q)
    return [x / s for x in q] if s > 0 else list(probs)


def select(probs, odds, heads, boost):
    """補正後確率×締切前オッズ。上方補正した頭の目だけから、EV 1.10 以上を最大6点。"""
    q = adjust(probs, heads)
    ranked = []
    for c, p, o in zip(COMBOS, q, odds):
        if int(c[0]) not in boost:
            continue
        ev = p * o
        if p >= PARAMS["min_probability"] and ev >= PARAMS["min_expected_return"]:
            ranked.append({"combo": c, "amount": PARAMS["amount"], "probability": round(p, 6), "odds": o,
                           "expected_return": round(ev, 6)})
    return sorted(ranked, key=lambda x: (-x["expected_return"], x["combo"]))[:PARAMS["max_tickets"]]


def valid_inputs(probs, odds):
    return (len(probs) == 120 and len(odds) == 120 and all(finite(x) and 0 <= x <= 1 for x in probs)
            and abs(sum(probs) - 1) <= .002 and all(finite(x) and x > 0 for x in odds))


def decision(race):
    p = race.get("prediction") or {}
    out = {"protocol": PROTOCOL, "simulation": True, "params": dict(PARAMS),
           "model_version": p.get("version"), "model_revision": p.get("model_revision"),
           "scenarios": [], "heads": {}, "boost": [], "tickets": []}
    try:
        probs, odds = p.get("p3") or [], (race.get("odds_pre") or {}).get("v") or []
        if p.get("stage") != "直前" or not p.get("model_revision") or not valid_inputs(probs, odds):
            return out
        feat = features(race)
        if not feat:
            return out
        sc, heads = scenarios(feat, odds)
        boost = sorted({f for s in sc for f in s["boost"]})
        out.update(features={k: ({str(f): v for f, v in feat[k].items()} if isinstance(feat[k], dict) and k != "third_methods" else feat[k])
                             for k in feat},
                   scenarios=sc, heads={str(f): k for f, k in sorted(heads.items())}, boost=boost)
        if sc:
            out["tickets"] = select(probs, odds, heads, boost)
    except Exception as exc:   # 研究用。失敗しても本番の更新は止めない
        out["error"] = type(exc).__name__
    return out
