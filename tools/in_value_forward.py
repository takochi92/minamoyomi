"""イン逃げ「値ごろ形」シャドー（in_value_v1）の集計。週ごと・日ごと・通算。

締切前に固定した decision.in_value_shadow だけを使う。旧記録に後から券を作らない。
同じレースの本線＋押さえ（primary_slip）と比べる。本番の買い目・表示には使わない。
判定の重み（scraper/in_value_weights.json）と PARAMS はシャドー期間中に変えない。
判定の目安：2週間後（2026-12-27 ごろ）と4週間後（2027-01-10 ごろ）。採用はオーナー判断。

  python -m tools.in_value_forward
  python -m tools.in_value_forward --since 20261214 --until 20261227   # 期間をしぼる
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import statistics

from scraper.in_value_shadow import PARAMS, PROTOCOL, tickets as make_tickets, weights
from scraper.odds import COMBOS
from scraper.research_ledger import audit, settle

ROOT = Path(__file__).resolve().parents[1]
CHECKPOINTS = [("2週間", "20261227"), ("4週間", "20270110")]
BANDS = [("5〜8倍", 5, 8), ("8〜12倍", 8, 12), ("12〜20倍", 12, 20), ("20倍以上", 20, 1e9)]
MANSHU = 10000


def shadow_audit(row, wid):
    bad = [b for b in audit(row) if b != "no_tickets"]   # no_tickets は本線＋押さえの話なので除く
    d = row.get("decision") or {}
    s = d.get("in_value_shadow") or {}
    if s.get("protocol") != PROTOCOL or s.get("params") != PARAMS or s.get("simulation") is not True or s.get("weights_id") != wid:
        return sorted(set(bad + ["missing_or_changed_protocol"]))
    if s.get("error"):
        bad.append("shadow_error")
    if not d.get("model_revision") or s.get("model_revision") != d.get("model_revision"):
        bad.append("fingerprint_mismatch")
    if s.get("status") in ("bet", "skip"):
        probs, odds = d.get("p3") or [], (row.get("odds_pre") or {}).get("v") or []
        if len(probs) != 120 or len(odds) != 120:
            bad.append("fixed_tickets_mismatch")
        else:
            inv = [1 / o for o in odds]; t = sum(inv)
            again = make_tickets(probs, odds, s.get("in_frame"), [x / t for x in inv])
            if [x["combo"] for x in again] != [x["combo"] for x in s.get("tickets") or []]:
                bad.append("fixed_tickets_mismatch")
    return sorted(set(bad))


def blank():
    return {"records": 0, "not_target": 0, "no_input": 0, "skip": 0, "bet": 0, "tickets": 0, "hits": 0, "manshu_hits": 0,
            "in_won": 0, "invested": 0, "refund": 0, "payout": 0, "syn": [], "daily_net": defaultdict(float),
            "base_races": 0, "base_tickets": 0, "base_hits": 0, "base_invested": 0, "base_refund": 0, "base_payout": 0, "base_syn": []}


def add(a, row, s, st, base, base_syn):
    a["records"] += 1
    status = s.get("status")
    if status in ("not_target", "no_input", "skip"):
        a[status] += 1
        return
    res = row["result"]
    a["bet"] += 1
    a["tickets"] += len(s["tickets"])
    a["hits"] += st["hit"]
    a["manshu_hits"] += bool(st["hit"] and (res.get("trifecta_payout") or 0) >= MANSHU)
    a["in_won"] += int(res["trifecta"][0]) == s.get("in_frame")
    for k in ("invested", "refund", "payout"):
        a[k] += st[k]
    a["syn"].append(s["synthetic_odds"])
    a["daily_net"][row["date"]] += st["payout"] + st["refund"] - st["invested"]
    if base and base["status"] == "settled":
        a["base_races"] += 1
        a["base_tickets"] += base["invested"] // 100
        a["base_hits"] += base["hit"]
        for k in ("invested", "refund", "payout"):
            a["base_" + k] += base[k]
        if base_syn:
            a["base_syn"].append(base_syn)


def dist(xs):
    if not xs:
        return {"median": None, **{k: 0 for k, _, _ in BANDS}, "5倍未満": 0}
    out = {"median": round(statistics.median(xs), 2), "5倍未満": sum(x < 5 for x in xs)}
    out.update({k: sum(lo <= x < hi for x in xs) for k, lo, hi in BANDS})
    return out


def finish(a):
    roi = lambda p, r, i: round((p + r) / i, 4) if i else None
    nets = list(a["daily_net"].values())
    return {"records": a["records"], "対象外（判定65%未満）": a["not_target"], "材料なし": a["no_input"],
            "見送り": a["skip"], "買った": a["bet"], "点数": a["tickets"],
            "平均点数": round(a["tickets"] / a["bet"], 2) if a["bet"] else None,
            "的中": a["hits"], "的中率": round(a["hits"] / a["bet"], 4) if a["bet"] else None, "万舟的中": a["manshu_hits"],
            "インの1着率（買ったレース）": round(a["in_won"] / a["bet"], 4) if a["bet"] else None,
            "投資": a["invested"], "払戻": round(a["payout"] + a["refund"]), "回収率": roi(a["payout"], a["refund"], a["invested"]),
            "収支": round(a["payout"] + a["refund"] - a["invested"]),
            "1日の収支の振れ（標準偏差）": round(statistics.pstdev(nets)) if len(nets) > 1 else None,
            "合成オッズ": dist(a["syn"]),
            "同じレースの本線＋押さえ": {"races": a["base_races"], "点数": a["base_tickets"], "的中": a["base_hits"],
                                   "投資": a["base_invested"], "回収率": roi(a["base_payout"], a["base_refund"], a["base_invested"]),
                                   "収支": round(a["base_payout"] + a["base_refund"] - a["base_invested"]), "合成オッズ": dist(a["base_syn"])}}


def week_label(first, d):
    i = (datetime.strptime(d, "%Y%m%d") - datetime.strptime(first, "%Y%m%d")).days // 7
    a = datetime.strptime(first, "%Y%m%d") + timedelta(days=7 * i)
    return f"第{i + 1}週 {a:%m/%d}〜{a + timedelta(days=6):%m/%d}"


def review(rows, since=None, until=None):
    wid = weights()["id"]
    excluded = defaultdict(int)
    total, weekly, daily = blank(), defaultdict(blank), defaultdict(blank)
    skip_reasons = defaultdict(int)
    shadow_rows = [r for r in rows if (r.get("decision") or {}).get("in_value_shadow")
                   and (not since or r["date"] >= since) and (not until or r["date"] <= until)]
    dates = sorted({r["date"] for r in shadow_rows})
    for row in shadow_rows:
        s = row["decision"]["in_value_shadow"]
        bad = shadow_audit(row, wid)
        if bad:
            for b in bad:
                excluded[b] += 1
            continue
        res = row.get("result") or {}
        if not res.get("finished") or res.get("trifecta") not in COMBOS:
            excluded["unsettled_result"] += 1
            continue
        st = base = base_syn = None
        if s.get("status") == "bet":
            st = settle(s["tickets"], res)
            if st["status"] != "settled":
                excluded["unsettled_result"] += 1
                continue
            slip = ((row["decision"].get("primary_slip") or {}).get("tickets")) or []
            if slip:
                base = settle([{"combo": c, "amount": 100} for c in slip], res)
                odds = (row.get("odds_pre") or {}).get("v") or []
                idx = {c: i for i, c in enumerate(COMBOS)}
                if len(odds) == 120 and all(c in idx for c in slip):
                    base_syn = round(1 / sum(1 / odds[idx[c]] for c in slip), 3)
        elif s.get("skip_reason"):
            skip_reasons[s["skip_reason"]] += 1
        for a in (total, weekly[week_label(dates[0], row["date"])], daily[row["date"]]):
            add(a, row, s, st, base, base_syn)
    last = dates[-1] if dates else None
    checks = [{"name": n, "date": d, "状態": ("到達" if last and last >= d else "まだ")} for n, d in CHECKPOINTS]
    return {"protocol": PROTOCOL, "params": PARAMS, "weights_id": wid, "simulation": True,
            "period": {"first_date": dates[0] if dates else None, "last_date": last, "days": len(dates)},
            "checkpoints": checks,
            "total": finish(total),
            "weekly": {k: finish(v) for k, v in sorted(weekly.items(), key=lambda kv: int(kv[0][1:kv[0].index("週")]))},
            "daily": {k: finish(v) for k, v in sorted(daily.items())},
            "skip_and_not_target_reasons": dict(sorted(skip_reasons.items())),
            "excluded_reason_counts": dict(sorted(excluded.items())),
            "limits": ["締切前に固定した券だけ。旧記録に後から券を作らない",
                       "合成オッズ・判定は締切1〜2分前のオッズ。払戻は確定",
                       "判定の重みと条件は期間中に変えない（変えるときは別名で並行記録）",
                       "当たりは10レースに1回ほど。1〜2週間の回収率は数本の当たりで大きく動く",
                       "仮想購入であり、購入の推奨ではない"]}


def markdown(rep):
    p = rep["period"]
    pct = lambda v: "-" if v is None else f"{v * 100:.1f}%"
    lines = [f"# イン逃げ「値ごろ形」シャドー（{PROTOCOL}）", "",
             f"期間：{p['first_date'] or '-'}〜{p['last_date'] or '-'}（{p['days']}日）。"
             + "・".join(f"{c['name']}（{c['date'][4:6]}/{c['date'][6:]}）{c['状態']}" for c in rep["checkpoints"]), "",
             "イン頭だけ。AIが市場の1.3倍以上と見る8〜50倍の目を最大3点。合成5倍未満なら安い目から外し、0点なら見送り。判定65%未満は対象外。", "",
             "| 区切り | 買った | 見送り | 対象外 | 点数 | 的中率 | 回収率 | 収支 | 1日の振れ | 合成の中央 | 本線＋押さえ（同じレース）回収率 | 同 収支 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]

    def row(name, a):
        b = a["同じレースの本線＋押さえ"]
        return (f"| {name} | {a['買った']} | {a['見送り']} | {a['対象外（判定65%未満）']} | {a['点数']} | {pct(a['的中率'])} | {pct(a['回収率'])} | "
                f"{a['収支']:+,} | {a['1日の収支の振れ（標準偏差）'] or '-'} | {a['合成オッズ']['median'] or '-'} | {pct(b['回収率'])} | {b['収支']:+,} |")
    lines.append(row("通算", rep["total"]))
    for k, a in rep["weekly"].items():
        lines.append(row(k, a))
    t = rep["total"]["合成オッズ"]; b = rep["total"]["同じレースの本線＋押さえ"]["合成オッズ"]
    lines += ["", "## 合成オッズの分布（通算・レース数）", "", "| | 5倍未満 | 5〜8倍 | 8〜12倍 | 12〜20倍 | 20倍以上 |", "|---|---:|---:|---:|---:|---:|",
              f"| 値ごろ形 | {t['5倍未満']} | {t['5〜8倍']} | {t['8〜12倍']} | {t['12〜20倍']} | {t['20倍以上']} |",
              f"| 本線＋押さえ（同じレース） | {b['5倍未満']} | {b['5〜8倍']} | {b['8〜12倍']} | {b['12〜20倍']} | {b['20倍以上']} |",
              "", "## 日別", "", "| 区切り | 買った | 見送り | 対象外 | 点数 | 的中率 | 回収率 | 収支 | 1日の振れ | 合成の中央 | 本線＋押さえ（同じレース）回収率 | 同 収支 |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for k, a in rep["daily"].items():
        lines.append(row(f"{k[4:6]}/{k[6:]}", a))
    if rep["skip_and_not_target_reasons"]:
        lines += ["", "見送り・対象外の理由：" + "、".join(f"{k} {v}" for k, v in rep["skip_and_not_target_reasons"].items())]
    if rep["excluded_reason_counts"]:
        lines += ["", "集計から除いた記録：" + "、".join(f"{k} {v}" for k, v in rep["excluded_reason_counts"].items())]
    lines += [""] + [f"- {x}" for x in rep["limits"]]
    return "\n".join(lines) + "\n"


def main():
    from scraper.research_snapshot import current_records
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since"); ap.add_argument("--until")
    ap.add_argument("--output", type=Path, default=ROOT / "research/improvements/forward_in_value.json")
    ap.add_argument("--markdown", type=Path, default=ROOT / "research/improvements/FORWARD_IN_VALUE.md")
    args = ap.parse_args()
    rows = sorted(current_records().values(), key=lambda r: (r["date"], r["jcd"], r["rno"]))
    rep = review(rows, args.since, args.until)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    args.markdown.write_text(markdown(rep), encoding="utf-8")
    print(json.dumps({"days": rep["period"]["days"], "bet": rep["total"]["買った"], "roi": rep["total"]["回収率"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
