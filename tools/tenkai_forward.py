"""展開シナリオ補正のシャドー（tenkai_scenario_v1）を日次・シナリオ別に集計する。

締切前に固定した decision.tenkai_scenario_shadow だけを使う。旧記録に後から券を作らない。
同じレース・同じ点数で、補正しない確率で選んだ券（control）、ana_shadow、本線＋押さえと比べる。
本番の買い目・表示には使わない。係数はシャドー期間中に変えない。
"""
import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path

from scraper.odds import COMBOS
from scraper.research_ledger import audit, settle, summarize
from scraper.tenkai_shadow import PARAMS, PROTOCOL, select

ROOT = Path(__file__).resolve().parents[1]
SHADOW_DAYS = 14
MANSHU = 10000


def shadow_audit(row):
    bad = audit(row)
    d = row.get("decision") or {}
    s = d.get("tenkai_scenario_shadow") or {}
    if s.get("protocol") != PROTOCOL or s.get("params") != PARAMS or s.get("simulation") is not True:
        bad.append("missing_or_changed_protocol")
        return sorted(set(bad))
    if s.get("error"):
        bad.append("shadow_error")
    if not d.get("model_revision") or s.get("model_revision") != d.get("model_revision") or s.get("model_version") != d.get("model_version"):
        bad.append("fingerprint_mismatch")
    if not s.get("scenarios"):
        bad.append("no_scenario")
        return sorted(set(bad))
    probs, odds = d.get("p3") or [], (row.get("odds_pre") or {}).get("v") or []
    heads = {int(f): k for f, k in (s.get("heads") or {}).items()}
    if len(probs) != 120 or len(odds) != 120 or s.get("tickets") != select(probs, odds, heads, s.get("boost") or []):
        bad.append("fixed_tickets_mismatch")
    return sorted(set(bad))


def control_tickets(row, n, boost):
    """同じ頭・同じ点数を、補正しない確率×オッズの上位から選ぶ（補正の効き目だけを比べるため）。"""
    d = row["decision"]
    probs, odds = d["p3"], row["odds_pre"]["v"]
    cand = [{"combo": c, "amount": 100, "probability": p, "odds": o, "expected_return": round(p * o, 6)}
            for c, p, o in zip(COMBOS, probs, odds) if int(c[0]) in boost]
    return sorted(cand, key=lambda x: (-x["expected_return"], x["combo"]))[:n]


def with_tickets(row, tickets):
    r = deepcopy(row)
    r["decision"]["tickets"] = deepcopy(tickets)
    return r


def blank():
    return {"races": 0, "head_hits": 0, "ticket_races": 0, "tickets": 0, "hits": 0, "manshu_hits": 0,
            "invested": 0, "refund": 0, "payout": 0}


def add(a, head_hit, tickets, s, result):
    a["races"] += 1
    a["head_hits"] += head_hit
    if tickets and s and s["status"] == "settled":
        a["ticket_races"] += 1
        a["tickets"] += len(tickets)
        for k in ("invested", "refund", "payout"):
            a[k] += s[k]
        a["hits"] += s["hit"]
        a["manshu_hits"] += bool(s["hit"] and (result.get("trifecta_payout") or 0) >= MANSHU)


def finish(a):
    return {**a, "head_hit_rate": round(a["head_hits"] / a["races"], 4) if a["races"] else None,
            "roi": round((a["payout"] + a["refund"]) / a["invested"], 4) if a["invested"] else None}


def review(rows):
    excluded = defaultdict(int)
    daily = defaultdict(lambda: defaultdict(blank))
    total = defaultdict(blank)
    paired, shadow, control, ana = [], [], [], []
    dates = set()
    for row in rows:
        s = (row.get("decision") or {}).get("tenkai_scenario_shadow")
        if not s:
            continue
        dates.add(row["date"])
        bad = shadow_audit(row)
        if bad:
            for b in bad:
                excluded[b] += 1
            continue
        res = row.get("result") or {}
        if not res.get("finished") or res.get("trifecta") not in COMBOS:
            excluded["unsettled_result"] += 1
            continue
        winner = int(res["trifecta"][0])
        for sc in s["scenarios"]:
            boost = set(sc["boost"])
            sub = [t for t in s["tickets"] if int(t["combo"][0]) in boost]
            st = settle(sub, res) if sub else None
            for bucket in (daily[row["date"]][sc["name"]], total[sc["name"]]):
                add(bucket, winner in boost, sub, st, res)
        if s["tickets"]:
            paired.append(row)
            shadow.append(with_tickets(row, s["tickets"]))
            control.append(with_tickets(row, control_tickets(row, len(s["tickets"]), set(s["boost"]))))
            ana.append(with_tickets(row, (row["decision"].get("ana_shadow") or {}).get("tickets") or []))

    def tag(summary, name):
        summary["strategy"] = name
        summary.pop("settled_details", None)
        return summary

    start = min(dates) if dates else None
    return {"protocol": PROTOCOL, "params": PARAMS, "simulation": True,
            "period": {"first_date": start, "last_date": max(dates) if dates else None, "days": len(dates),
                       "target_days": SHADOW_DAYS, "status": "収集中" if len(dates) < SHADOW_DAYS else "比較できる日数に達した（採用はオーナー判断）"},
            "by_scenario": {k: finish(v) for k, v in sorted(total.items())},
            "daily": {d: {k: finish(v) for k, v in sorted(sc.items())} for d, sc in sorted(daily.items())},
            "same_races": {"tenkai_shadow": tag(summarize(shadow), PROTOCOL),
                           "control_uncorrected_same_heads_same_points": tag(summarize(control), "control_uncorrected"),
                           "ana_shadow": tag(summarize(ana), "ana_shadow"),
                           "baseline_main_sub": tag(summarize(paired), "existing_ai_main_sub_100_v1")},
            "excluded_reason_counts": dict(sorted(excluded.items())),
            "limits": ["締切前に固定した券だけ。旧記録の券を後から作らない",
                       "シナリオの重なり（例：shibori と blind）は、それぞれのシナリオで数える",
                       "ana_shadow は券が無いレースが多い。同じレースでの件数を見て比べる",
                       "シャドー期間中は係数を変えない。少ない件数の回収率は偶然の可能性がある",
                       "仮想購入であり、購入の推奨ではない"]}


def markdown(rep):
    p = rep["period"]
    lines = [f"# 展開シナリオ補正シャドー（{PROTOCOL}）", "",
             f"期間：{p['first_date'] or '-'}〜{p['last_date'] or '-'}（{p['days']}日／目安{p['target_days']}日）・{p['status']}", "",
             "## シナリオ別", "", "| シナリオ | 該当 | 頭的中率 | 券ありレース | 点数 | 的中 | 万舟的中 | 回収率 |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    fmt = lambda v: "-" if v is None else f"{v * 100:.1f}%"
    for k, a in rep["by_scenario"].items():
        lines.append(f"| {k} | {a['races']} | {fmt(a['head_hit_rate'])} | {a['ticket_races']} | {a['tickets']} | {a['hits']} | {a['manshu_hits']} | {fmt(a['roi'])} |")
    lines += ["", "## 同じレース・同じ点数での比較", "", "| 方式 | レース | 的中 | 投資 | 回収率 |", "|---|---:|---:|---:|---:|"]
    for k, a in rep["same_races"].items():
        lines.append(f"| {k} | {a['races']} | {a['hits']} | {a['invested']} | {fmt(a['gross_roi'])} |")
    lines += ["", "## 日別", "", "| 日付 | シナリオ | 該当 | 頭的中率 | 万舟的中 | 回収率 |", "|---|---|---:|---:|---:|---:|"]
    for d, sc in rep["daily"].items():
        for k, a in sc.items():
            lines.append(f"| {d} | {k} | {a['races']} | {fmt(a['head_hit_rate'])} | {a['manshu_hits']} | {fmt(a['roi'])} |")
    if rep["excluded_reason_counts"]:
        lines += ["", "除外：" + "、".join(f"{k} {v}" for k, v in rep["excluded_reason_counts"].items())]
    lines += [""] + [f"- {x}" for x in rep["limits"]]
    return "\n".join(lines) + "\n"


def main():
    # 月別履歴（history ジョブが毎朝保存）に、まだ保存されていない終了レースを足して読む。
    # history ジョブが遅れた・抜けた日でも、同じ検証（締切前に固定した記録だけ）で集計が進む
    from scraper.research_snapshot import current_records
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=ROOT / "research/improvements/forward_tenkai.json")
    ap.add_argument("--markdown", type=Path, default=ROOT / "research/improvements/FORWARD_TENKAI.md")
    args = ap.parse_args()
    rep = review(sorted(current_records().values(), key=lambda r: (r["date"], r["jcd"], r["rno"])))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    args.markdown.write_text(markdown(rep), encoding="utf-8")
    print(json.dumps({"days": rep["period"]["days"], "scenarios": {k: v["races"] for k, v in rep["by_scenario"].items()}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
