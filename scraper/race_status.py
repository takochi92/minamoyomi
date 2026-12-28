"""天候などによる締切の遅れ・中止を、公式の情報から取り込んで目立つように出す（2026-12-28）。

- 締切の遅れ：直前情報（before / before_live）の「締切予定時刻」の表は、取るたびにその場の全レースぶんが入っている（追加の取得なし）。
  さらに公式トップ（race/index、1回の更新で1回だけ読む）の各場の行には「次のレース番号と、その締切予定時刻」が出る。
  いちばん新しく取った値を、そのレースの締切にする（index.json と各レースのファイルの deadline）。最初の予定は deadline_sched に残す。
- 中止・順延：公式トップの各場の行の状態（「8R以降 発売中」など）に「中止」「順延」が出たら、その場の、そのレース以降でまだ
  結果のないレースを中止にする。結果ページの「レース中止」（parse_result の cancelled）も中止として出す。
- 開催日ごとの中止（夜中の切替で分かるもの）は、今まで通り venue["cancelled"] のまま（ここでは触らない）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

# トップ・場ページの帯に出す遅れ（分）。1〜3分の小さな変更はふだんからある（12/14〜12/28 で 293件中 129件）ので帯には出さず、
# レースページの締切の横に小さく出すだけ
ALERT_DELAY_MIN = 5
STOP_WORDS = ("中止", "順延")


def _t(node) -> str:
    return " ".join(node.get_text(" ", strip=True).split())


def parse_index_status(html: str) -> dict:
    """公式トップ（/owpc/pc/race/index）→ {場番号: {"text", "from", "stopped", "label", "next_rno", "next_deadline"}}。
    行の中の「NR以降 発売中」のような状態・「NR」（次のレース）・「HH:MM」（その締切予定時刻）を読む。"""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for tbody in soup.select(".table1 table tbody"):
        a = tbody.find("a", href=re.compile(r"raceindex\?jcd=\d{2}"))
        if not a:
            continue
        jcd = re.search(r"jcd=(\d{2})", a["href"]).group(1)
        if jcd in out:
            continue
        cells = [_t(td) for td in tbody.find_all("td")]
        status = next((c for c in cells if "以降" in c or any(w in c for w in STOP_WORDS + ("発売",))), "")
        nxt = next((c for c in cells if re.fullmatch(r"\d{1,2}R", c)), "")
        tm = next((c for c in cells if re.fullmatch(r"\d{1,2}:\d{2}", c)), "")
        m = re.search(r"(\d{1,2})R以降", status)
        label = next((w for w in STOP_WORDS if w in status), "")
        out[jcd] = {"text": status, "from": int(m.group(1)) if m else None, "stopped": bool(label), "label": label,
                    "next_rno": int(nxt[:-1]) if nxt else None, "next_deadline": tm.zfill(5) if tm else ""}
    return out


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _deadline_tables(day_dir: Path, jcd: str):
    """その場の各レースのファイルから（取った時刻, 締切の表）を集める。予定（出走表）の表も返す"""
    tables, cards = [], []
    for p in sorted(day_dir.glob(f"{jcd}[0-9][0-9].json")):
        race = _load(p) or {}
        rl = (race.get("racelist") or {}).get("deadlines") or {}
        if rl:   # 予定は、いちばん早く取った出走表の表（遅れが出たあとに取った出走表は、遅れた時刻が入っている）
            cards.append(((race.get("research_fetched_at") or {}).get("racelist") or "9", rl))
        at = (race.get("research_fetched_at") or {}).get("before")
        if at and isinstance(race.get("before"), dict) and race["before"].get("deadlines"):
            tables.append((at, race["before"]["deadlines"]))
        live = race.get("before_live")
        if isinstance(live, dict) and live.get("fetched_at") and live.get("deadlines"):
            tables.append((live["fetched_at"], live["deadlines"]))
    sched = {}
    for _, rl in sorted(cards, key=lambda x: x[0]):
        for k, v in rl.items():
            sched.setdefault(str(k), v.zfill(5))
    return tables, sched


def _mins(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def apply(idx: dict, day_dir: Path, statuses: dict | None, now: datetime) -> list:
    """index.json（idx）とレースのファイルに、公式の今の締切と中止を入れる。変えたレースの (場, R) を返す。
    statuses は parse_index_status の結果（読めなかった回は None。そのときは中止の状態をそのまま残す）"""
    changed = []
    stamp = now.isoformat()
    for v in idx.get("venues", []):
        if v.get("cancelled"):
            continue
        jcd = v["jcd"]
        tables, sched = _deadline_tables(day_dir, jcd)
        st = (statuses or {}).get(jcd)
        if st and st.get("next_rno") and st.get("next_deadline"):
            tables.append((stamp, {str(st["next_rno"]): st["next_deadline"]}))
        tables.sort(key=lambda x: x[0])
        official = {}
        for _, table in tables:   # 古い順に重ねる（新しい値が勝つ）
            for k, t in table.items():
                if re.fullmatch(r"\d{1,2}:\d{2}", t or ""):
                    official[str(k)] = t.zfill(5)
        if statuses is not None:
            if st and st.get("stopped"):
                v["stop"] = {"from": st.get("from") or 1, "label": st["label"], "text": st["text"], "at": now.strftime("%H:%M")}
            else:
                v.pop("stop", None)
        stop = v.get("stop")
        for r in v.get("races", []):
            key = str(r["rno"])
            first = sched.get(key) or r.get("sched") or r["deadline"]
            new = official.get(key, r["deadline"])
            cancel = ""
            if stop and r["rno"] >= stop["from"] and not r.get("result"):
                cancel = stop["label"]
            elif r.get("cancelled") == "中止" and not stop:
                cancel = "中止"   # 結果ページで中止（summarize が入れる）
            path = day_dir / f"{jcd}{r['rno']:02d}.json"
            race = _load(path)
            if race and (race.get("result") or {}).get("cancelled"):
                cancel = cancel or "中止"
            dirty = False
            if new != r["deadline"]:
                r["deadline"] = new
                dirty = True
            if first != new:
                r["sched"] = first
            else:
                r.pop("sched", None)
            if cancel:
                if r.get("cancelled") != cancel:
                    dirty = True
                r["cancelled"] = cancel
            elif r.pop("cancelled", None):
                dirty = True
            if race is not None:
                want = {"deadline": new, "deadline_sched": first if first != new else None, "stopped": cancel or None}
                if any(race.get(k) != val for k, val in want.items()):
                    for k, val in want.items():
                        if val is None:
                            race.pop(k, None)
                        else:
                            race[k] = val
                    tmp = path.with_suffix(".tmp")   # run._save と同じ形・同じ書き方（途中で止まっても壊れない）
                    tmp.write_text(json.dumps(race, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                    tmp.replace(path)
                    dirty = True
            if dirty:
                changed.append((jcd, r["rno"]))
    return changed


def delay_min(r: dict) -> int:
    """予定からの遅れ（分）。予定がなければ 0"""
    if not r.get("sched") or not r.get("deadline"):
        return 0
    return _mins(r["deadline"]) - _mins(r["sched"])


def alerts(idx: dict, now: datetime, jcd: str | None = None) -> list:
    """トップ・場ページの帯に出すもの：中止・順延（その場の何R以降）と、ALERT_DELAY_MIN 分以上の遅れ（まだ締切前のレース）"""
    out = []
    hm = now.strftime("%H:%M")
    for v in idx.get("venues", []):
        if jcd and v["jcd"] != jcd:
            continue
        if v.get("cancelled"):
            continue
        races = v.get("races", [])
        stop = v.get("stop")
        cancelled = [r["rno"] for r in races if r.get("cancelled")]
        if stop:
            out.append({"jcd": v["jcd"], "name": v["name"], "kind": stop["label"],
                        "text": f'{stop["from"]}R以降 {stop["label"]}' if stop["from"] > 1 else f'本日 {stop["label"]}'})
        elif cancelled:
            out.append({"jcd": v["jcd"], "name": v["name"], "kind": "中止",
                        "text": "・".join(f"{n}R" for n in cancelled) + " 中止"})
        late = [r for r in races if not r.get("cancelled") and not r.get("result") and r["deadline"] >= hm
                and delay_min(r) >= ALERT_DELAY_MIN]
        if late:
            r = late[0]
            more = f"（{len(late) - 1}レースも遅れ）" if len(late) > 1 else ""
            out.append({"jcd": v["jcd"], "name": v["name"], "kind": "遅延", "rno": r["rno"],
                        "text": f'{r["rno"]}R 締切 {r["deadline"]}（予定 {r["sched"]}・{delay_min(r)}分遅れ）{more}'})
    return out
