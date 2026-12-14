"""イン逃げ「値ごろ形」のシャドー（研究用の仮想購入）。本番の買い目・表示には使わない。

検証：/home/work/boatcast-check/in-nige-1213/report.md（2026-12-13、オーナー承認 2026-12-13）
  1. インの1着の判定 P（市場・AI・下の材料をロジスティック回帰で足したもの）が 65% 以上のレースだけ対象。
  2. 頭はインだけ。AIの確率が市場（締切前オッズを正規化）の 1.3 倍以上で、オッズ 8〜50 倍の目を、
     期待値（AI確率×オッズ）の高い順に最大3点。
  3. 合成オッズが 5 倍未満なら、いちばん安い目から外す。0点になったら見送り（skip_reason を記録）。
検証の数字（2026-10-09〜12-13・9,382レース。前半〜11/16で判定を作り後半で確認）
  同じレースの本線＋押さえ：前半 83% → 値ごろ形 82%、後半 83% → 95%。点数は約半分、合成オッズ中央 9.8倍。

判定の材料と重みは scraper/in_value_weights.json に固定（2026-10-09〜12-13 の全 9,382 レースで作った）。
シャドー期間中は変えない。変える場合は PROTOCOL を別名にして並行記録する。
材料のうち公式の競走成績（Kファイル）から作るもの（選手の1コース成績・やられ方・相手の決まり手・今節）は、
毎朝 update-course-stats が scraper/in_value_materials.json.gz（前日までの分）に作る。その日の分でなければ見送る。
"""
from __future__ import annotations

import gzip
import json
import math
import threading
from collections import defaultdict
from datetime import date as _date, datetime, timedelta
from pathlib import Path

from .odds import COMBOS

PROTOCOL = "in_value_v1"
ROOT = Path(__file__).resolve().parents[1]
WEIGHTS_PATH = ROOT / "scraper" / "in_value_weights.json"
MATERIALS_PATH = ROOT / "scraper" / "in_value_materials.json.gz"
PARAMS = {
    "in_p_min": 0.65,          # 判定がこれ以上なら対象
    "value_ratio_min": 1.3,    # AI確率 ÷ 市場確率
    "odds_min": 8.0,
    "odds_max": 50.0,          # 未満
    "max_tickets": 3,
    "min_synthetic_odds": 5.0,
    "amount": 100,
}
WINDOWS = {"1m": 30, "3m": 90, "6m": 180, "1y": 365}
NAT_WIN = .555               # 全国のイン1着率（判定の材料を全国平均へ寄せるときの値。検証と同じ）
_LOCK = threading.Lock()
_CACHE: dict = {}


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _ord(d):
    return _date(int(d[:4]), int(d[4:6]), int(d[6:])).toordinal()


# ======== 毎朝の材料（Kファイル、前日まで） ========
def build_materials(as_of: str, records) -> dict:
    """as_of の日のレースで使う材料。as_of より前の日の競走成績だけを使う。
    records は history.load_all の形 [日, 場, R, 決まり手, ..., 出走艇]。出走艇は [枠, 登番, 進入, ST, F/L, 着, ...]。"""
    t0 = _ord(as_of)
    inn = defaultdict(lambda: {k: [0, 0, 0, 0, 0] for k in WINDOWS})   # n, 逃げ, 差され, 捲られ, 捲り差され
    local = defaultdict(lambda: defaultdict(lambda: [0, 0]))           # 当地2年 [n, 逃げ]
    att = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))      # (コース) 1年 [出走, 差し, まくり, まくり差し]
    meet = defaultdict(list)                                           # 前6日 [何日前, 場, 着]
    last = None
    for r in records:
        if not (as_of > r[0]):
            continue
        ago = t0 - _ord(r[0])
        if ago > 730:
            continue
        last = max(last or r[0], r[0])
        ents = [e for e in r[11] if e[2]]
        if ago <= 6:
            for e in ents:
                meet[e[1]].append([ago, r[1], e[5] if isinstance(e[5], int) else 7])
        win = next((e for e in ents if e[5] == 1), None)
        if not win:
            continue
        for e in ents:
            if e[2] == 1:
                if e is win:
                    k = 1
                elif win[2] == 2 and r[3] == "差し":
                    k = 2
                elif r[3] == "まくり":
                    k = 3
                elif r[3] == "まくり差し":
                    k = 4
                else:
                    k = 0
                lc = local[e[1]][r[1]]; lc[0] += 1; lc[1] += k == 1
                for w, days in WINDOWS.items():
                    if ago <= days:
                        a = inn[e[1]][w]; a[0] += 1
                        if k:
                            a[k] += 1
            elif ago <= 365:
                a = att[e[1]][str(e[2])]; a[0] += 1
                if e is win and r[3] in ("差し", "まくり", "まくり差し"):
                    a[("差し", "まくり", "まくり差し").index(r[3]) + 1] += 1
    return {"as_of": as_of, "last_result_date": last,
            "in": {k: v for k, v in inn.items()},
            "local": {k: {j: c for j, c in v.items()} for k, v in local.items()},
            "attack": {k: dict(v) for k, v in att.items()},
            "meet": dict(meet)}


def write_materials(as_of: str | None = None, path: Path = MATERIALS_PATH) -> dict:
    from datetime import timezone
    from .history import load_all
    as_of = as_of or datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d")
    since = (datetime.strptime(as_of, "%Y%m%d") - timedelta(days=731)).strftime("%Y%m%d")
    m = build_materials(as_of, load_all(since))
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, separators=(",", ":"))
    return m


def materials(date: str):
    with _LOCK:
        if ("m", date) not in _CACHE:
            try:
                with gzip.open(MATERIALS_PATH, "rt", encoding="utf-8") as f:
                    m = json.load(f)
                _CACHE[("m", date)] = m if m.get("as_of") == date else None
            except (OSError, ValueError):
                _CACHE[("m", date)] = None
        return _CACHE[("m", date)]


def weights():
    with _LOCK:
        if "w" not in _CACHE:
            _CACHE["w"] = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
        return _CACHE["w"]


# ======== 判定の材料（検証の build.py / analysis.py と同じ式） ========
def ranks(values):
    if set(values) != set(range(1, 7)) or not all(finite(v) and v > 0 for v in values.values()):
        return {}
    return {f: 1 + sum(v < values[f] - 1e-9 for v in values.values()) for f in values}


GN = {"S": 4, "A": 3, "B": 2, "C": 1, "D": 0}


def motor_grades(race, frame, field):
    """{exhibition, straight, turn, overall: 'S'〜'D'}。艇ろぐのモーター評価（前日まで）。検証と同じ期限"""
    b = next((x for x in (race.get("racelist") or {}).get("boats", []) if x.get("frame") == frame), None)
    if not b or not field:
        return {}
    out = {}
    today = datetime.strptime(race["date"], "%Y%m%d")
    m = (field.get("motors") or {}).get(str(b.get("motor_no"))) or {}
    for k in ("exhibition", "straight"):
        if m.get(k) and (today - datetime.strptime(m[k]["through"], "%Y%m%d")).days <= 7:
            out[k] = m[k]["grade"]
    title = ((race.get("racelist") or {}).get("title") or "").strip()
    p = ((field.get("pairings") or {}).get(str(b.get("motor_no"))) or {}).get(str(b.get("toban"))) or {}
    for k in ("turn", "overall"):
        s = p.get(k)
        if s and (s.get("title") or "").strip() == title and (today - datetime.strptime(s["through"], "%Y%m%d")).days <= 3:
            out[k] = s["grade"]
    return out


def wind_type(wind_dir, speed):
    from .predict import wind_info
    return wind_info(wind_dir, speed)["type"]


def numbers(race, fa, mk_in, ai_in, mat, field, W):
    """検証の numf と同じ数値の材料。fa = {コース: 枠}"""
    rl = {b["frame"]: b for b in (race.get("racelist") or {}).get("boats", [])}
    i = fa[1]; tb = rl.get(i, {}).get("toban")
    nat, q75 = W["nat_in"], {tuple(k.split("|")): v for k, v in W["attack_q75"].items()}
    wt = (race.get("before") or {}).get("weather") or {}
    st = (race.get("start_timing") or {}).get("boats") or {}
    o = {"mk_in": mk_in, "ai_in": ai_in, "venue_in": W["venue_in"].get(race["jcd"])}
    ev = (mat["in"].get(tb) if tb else None) or {k: [0, 0, 0, 0, 0] for k in WINDOWS}
    for lab in WINDOWS:
        n, w = ev[lab][0], ev[lab][1]
        o[f"in_win_{lab}"] = (w + 5 * NAT_WIN) / (n + 5)
    n1, _, sa, ma, mz = ev["1y"]
    o["in_sashi_1y"] = (sa + 5 * nat["sashi"]) / (n1 + 5)
    o["in_makuri_1y"] = (ma + 5 * nat["makuri"]) / (n1 + 5)
    o["in_makurizashi_1y"] = (mz + 5 * nat["makurizashi"]) / (n1 + 5)
    nv, wv = ((mat["local"].get(tb) or {}).get(race["jcd"]) or [0, 0]) if tb else [0, 0]
    o["in_win_local2y"] = (wv + 5 * NAT_WIN) / (nv + 5)
    att = {}
    for crs in range(2, 7):
        atb = rl.get(fa[crs], {}).get("toban")
        a = ((mat["attack"].get(atb) or {}).get(str(crs)) if atb else None) or [0, 0, 0, 0]
        for j, kim in enumerate(("差し", "まくり", "まくり差し")):
            att[(crs, kim)] = (a[j + 1] + 1) / (a[0] + 10)

    def q(c, k):
        return max(q75.get((str(c), k), .1), .01)
    o["threat_sashi"] = o["in_sashi_1y"] / nat["sashi"] * att[(2, "差し")] / q(2, "差し")
    o["threat_makuri"] = o["in_makuri_1y"] / nat["makuri"] * max(att[(c, "まくり")] / q(c, "まくり") for c in (3, 4))
    o["threat_mz"] = o["in_makurizashi_1y"] / nat["makurizashi"] * max(att[(c, "まくり差し")] / q(c, "まくり差し") for c in (3, 4, 5))
    for c in (1, 2, 3):
        g = motor_grades(race, fa[c], field)
        for k in ("exhibition", "straight", "turn", "overall"):
            o[f"g{c}_{k}"] = GN.get(g.get(k)) if g.get(k) else None
    ex = ranks({b.get("frame"): b.get("exhibit_time") for b in (race.get("before") or {}).get("boats", [])})
    ori = race.get("oriten") or {}

    def ori_rank(item):
        if item not in (ori.get("items") or []):
            return {}
        j = ori["items"].index(item)
        return ranks({int(f): v[j] for f, v in (ori.get("rows") or {}).items() if len(v) > j})
    for nm, rk in (("ex", ex), ("st", ori_rank("直線")), ("turn", ori_rank("まわり足")), ("lap", ori_rank("一周"))):
        o[f"{nm}_in"] = rk.get(i) if rk else None
        o[f"{nm}_wall"] = min(rk.get(fa[2], 9), rk.get(fa[3], 9)) if rk else None
    s = {c: (st.get(str(fa[c])) or {}).get("st") for c in range(1, 4)}
    o["stt_in"] = s[1]
    o["st_gap_wall"] = (s[1] - min(s[2], s[3])) if None not in (s[1], s[2], s[3]) else None
    o["wind"] = wt.get("wind_speed") or 0; o["wave"] = wt.get("wave_cm") or 0
    o["wind_type"] = wind_type(wt.get("wind_dir"), wt.get("wind_speed"))
    o["natwin_in"] = rl.get(i, {}).get("nat_win")
    o["natwin_wall"] = max(rl.get(fa[2], {}).get("nat_win") or 0, rl.get(fa[3], {}).get("nat_win") or 0)

    def meet(toban):
        v = [x for x in (mat["meet"].get(toban) or []) if x[1] == race["jcd"]] if toban else []
        if not v:
            return None
        return {"n": len(v), "avg": sum(min(x[2], 6) for x in v) / len(v), "top2": sum(x[2] <= 2 for x in v) / len(v)}
    o["meet_in"] = meet(tb)
    o["meet_wall"] = [meet(rl.get(fa[c], {}).get("toban")) for c in (2, 3)]
    return o


def lg(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def vec(n):
    """検証の analysis.vec と同じ並び・同じ式"""
    v = {}
    v["市場"] = lg(n["mk_in"]); v["AI"] = lg(n["ai_in"])
    v["1コース1着率 1年"] = lg(n["in_win_1y"])
    v["場のイン1着率"] = (n["venue_in"] or .55) - .55
    v["勝率差（イン−壁）"] = (n["natwin_in"] or 5) - (n["natwin_wall"] or 5)
    v["差され×差し屋"] = math.log(n["threat_sashi"] + .05)
    v["捲られ×捲り屋"] = math.log(n["threat_makuri"] + .05)
    v["捲り差され×捲り差し屋"] = math.log(n["threat_mz"] + .05)
    v["展示1位"] = float(n["ex_in"] == 1); v["展示4位以下"] = float((n["ex_in"] or 0) >= 4)
    v["ST差（イン−壁）"] = n["st_gap_wall"] if n["st_gap_wall"] is not None else 0
    v["スタート見込み イン"] = (n["stt_in"] - .15) if n["stt_in"] is not None else 0
    v["波"] = min(n["wave"], 10) / 10
    v["向かい風"] = float(n["wind_type"] == "向かい風") * min(n["wind"], 8) / 8
    v["追い風"] = float(n["wind_type"] == "追い風") * min(n["wind"], 8) / 8
    v["◇1コース1着率 1ヶ月−1年"] = n["in_win_1m"] - n["in_win_1y"]
    v["◇1コース1着率 3ヶ月−1年"] = n["in_win_3m"] - n["in_win_1y"]
    v["◇当地1着率−1年"] = n["in_win_local2y"] - n["in_win_1y"]
    for nm in ("st", "turn", "lap"):
        v[f"◇オリ展 {nm} イン順位"] = ((n[f"{nm}_in"] or 3.5) - 3.5) / 2.5
        v[f"◇オリ展 {nm} 有無"] = float(n[f"{nm}_in"] is not None)
        v[f"◇オリ展 {nm} 壁の最上位"] = ((n[f"{nm}_wall"] if n[f"{nm}_wall"] not in (None, 9) else 3) - 3) / 2.5
    for k in ("exhibition", "straight", "turn", "overall"):
        g = n[f"g1_{k}"]
        v[f"◇モーター等級 イン {k}"] = (g - 2) / 2 if g is not None else 0
        v[f"◇モーター等級 イン {k} 有無"] = float(g is not None)
    gw = [n[f"g{c}_overall"] for c in (2, 3) if n[f"g{c}_overall"] is not None]
    v["◇モーター等級 壁 総合の最上位"] = (max(gw) - 2) / 2 if gw else 0
    m = n["meet_in"]
    v["◇今節 インの平均着"] = ((m["avg"] if m else 3.5) - 3.5) / 2
    v["◇今節 インの2連対率"] = (m["top2"] if m else .33) - .33
    v["◇今節 有無"] = float(m is not None)
    mw = [z for z in n["meet_wall"][:2] if z]
    v["◇今節 壁の平均着の最良"] = ((min(z["avg"] for z in mw) if mw else 3.5) - 3.5) / 2
    return v


def judge(n, W):
    v = vec(n)
    z = W["intercept"] + sum(W["w"][k] * (v[k] - W["mu"][k]) / W["sd"][k] for k in W["names"])
    return 1 / (1 + math.exp(-z))


# ======== 買い目 ========
def tickets(probs, odds, inf, market):
    """値ごろ形の券。合成が立たなければ安い目から外す。"""
    cand = []
    for c, p, o, qv in zip(COMBOS, probs, odds, market):
        if int(c[0]) != inf:
            continue
        if p >= PARAMS["value_ratio_min"] * qv and PARAMS["odds_min"] <= o < PARAMS["odds_max"]:
            cand.append((p * o, c, p, o, qv))
    cand = sorted(cand, key=lambda z: (-z[0], z[1]))[:PARAMS["max_tickets"]]
    cand.sort(key=lambda z: (-z[3], z[1]))
    while cand and 1 / sum(1 / z[3] for z in cand) < PARAMS["min_synthetic_odds"]:
        cand.pop()
    return [{"combo": c, "amount": PARAMS["amount"], "probability": round(p, 6), "odds": o,
             "market": round(qv, 6), "expected_return": round(e, 6)} for e, c, p, o, qv in cand]


def synthetic(tks):
    return round(1 / sum(1 / t["odds"] for t in tks), 3) if tks else None


def valid_inputs(probs, odds):
    return (len(probs) == 120 and len(odds) == 120 and all(finite(x) and 0 <= x <= 1 for x in probs)
            and abs(sum(probs) - 1) <= .002 and all(finite(x) and x > 0 for x in odds))


def decision(race, field=None, mat=None):
    """締切前に固定するシャドーの記録。status: bet / skip / not_target / no_input"""
    p = race.get("prediction") or {}
    out = {"protocol": PROTOCOL, "simulation": True, "params": dict(PARAMS),
           "model_version": p.get("version"), "model_revision": p.get("model_revision"),
           "status": "no_input", "tickets": []}
    try:
        W = weights()
        out["weights_id"] = W["id"]
        probs, odds = p.get("p3") or [], (race.get("odds_pre") or {}).get("v") or []
        entry = p.get("entry") or []
        if p.get("stage") != "直前" or not p.get("model_revision") or not valid_inputs(probs, odds):
            out["skip_reason"] = "AIの直前予想かオッズがそろわない"
            return out
        if sorted(entry) != list(range(1, 7)):
            out["skip_reason"] = "進入がそろわない"
            return out
        boats = (race.get("racelist") or {}).get("boats") or []
        if sorted(b.get("frame") for b in boats) != list(range(1, 7)) or not all(b.get("toban") for b in boats):
            out["skip_reason"] = "出走表がそろわない"
            return out
        mat = mat if mat is not None else materials(race["date"])
        if not mat:
            out["skip_reason"] = "その日の材料（前日までの競走成績）が無い"
            return out
        if field is None:
            from .arechu_pick import snapshot
            field = (snapshot(race["date"]) or {}).get(race["jcd"]) or {}
        fa = {c + 1: f for c, f in enumerate(entry)}
        inf = fa[1]
        inv = [1 / o for o in odds]; s = sum(inv); market = [x / s for x in inv]
        mk_in = sum(q for c, q in zip(COMBOS, market) if int(c[0]) == inf)
        ai_in = sum(x for c, x in zip(COMBOS, probs) if int(c[0]) == inf)
        n = numbers(race, fa, mk_in, ai_in, mat, field, W)
        pin = judge(n, W)
        out.update(in_frame=inf, in_p=round(pin, 4), market_in=round(mk_in, 4), ai_in=round(ai_in, 4),
                   materials_as_of=mat["as_of"])
        if pin < PARAMS["in_p_min"]:
            out["status"] = "not_target"
            out["skip_reason"] = "インの判定が65%未満"
            return out
        tk = tickets(probs, odds, inf, market)
        out["tickets"] = tk
        out["synthetic_odds"] = synthetic(tk)
        if tk:
            out["status"] = "bet"
        else:
            out["status"] = "skip"
            out["skip_reason"] = "値ごろの目（AIが市場の1.3倍以上・8〜50倍）が無いか、合成5倍が立たない"
    except Exception as exc:   # 研究用。失敗しても本番の更新は止めない
        out["status"] = "no_input"
        out["error"] = type(exc).__name__
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="値ごろ形シャドーの材料（前日までの競走成績）を作る")
    ap.add_argument("--date", help="材料を使う日（既定：今日 JST）")
    a = ap.parse_args()
    m = write_materials(a.date)
    print(json.dumps({"as_of": m["as_of"], "last_result_date": m["last_result_date"], "racers_in": len(m["in"])}, ensure_ascii=False))
