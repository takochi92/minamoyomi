"""定期実行のエントリポイント。GitHub Actions から 5 分おきに呼ばれる想定。

  python -m scraper.run            # 通常更新（全部を1回で）
  python -m scraper.run --now 2026-09-25T15:30   # 時刻を指定して動作確認
  python -m scraper.run --phase near   # 締切が近いレースだけ先に取る（このあと公開して、展示・オッズ・結果を早く出す）
  python -m scraper.run --phase rest   # 残りを取る（near で取ったレースは取り直さない）。最後に展示の表示用の再確認

near と rest を続けて実行すると、取得するレースと回数は「全部を1回で」と同じ（上限 400 回・270 秒も2回の合計で守る）。
rest の最後の再確認だけが追加の取得で、締切25分前〜締切で展示タイムがまだ取れていないレースの直前情報を1回ずつ読む。

1回の実行でやること:
  1. その日の最初の実行なら、開催場一覧と締切時刻を取得
  2. 締切 2 時間前になったレースの出走表を取得 → 事前予想
  3. 締切 35 分前〜締切のレースは直前情報を取得 → 展示が出揃えば直前予想（締切後は予想を固定）
  4. 締切 12 分後以降のレースは結果を取得 → 的中判定
  5. 的中率・回収率を集計して stats.json を更新
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from copy import deepcopy
from pathlib import Path

from . import parse
from concurrent.futures import ThreadPoolExecutor

from .fetch import WORKERS, Fetcher
from . import odds as O
from .model import load_model
from .predict import VENUES, predict

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data"
KEEP_DAYS = 14


def _load(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _save(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(p)


def _copy(src: Path, dest: Path):
    """置き換えでコピーする（速い経路では、ページの生成が同時に読むので、書きかけのファイルを見せない）"""
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copyfile(src, tmp)
    tmp.replace(dest)


def _dl(date: str, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    d = datetime.strptime(date, "%Y%m%d").replace(tzinfo=JST)
    return d + timedelta(hours=h, minutes=m)


def race_path(date, jcd, rno) -> Path:
    return DATA / "races" / date / f"{jcd}{rno:02d}.json"


def init_day(f: Fetcher, date: str) -> dict:
    venues = [v for v in parse.parse_index(f.index(date)) if v["jcd"] in VENUES]

    def deadlines(v):
        v["name"] = VENUES[v["jcd"]]["name"]
        dl = {}
        if not v["cancelled"]:
            try:
                dl = parse.parse_deadlines(f.racelist(v["jcd"], 1, date))
            except Exception:
                traceback.print_exc()
        v["races"] = [{"rno": r, "deadline": t} for r, t in sorted(dl.items())]
        return v

    with ThreadPoolExecutor(WORKERS) as ex:
        venues = list(ex.map(deadlines, venues))
    return {"date": date, "venues": venues}


def summarize(race: dict) -> dict:
    """index.json に載せる軽量サマリ。"""
    pred = race.get("prediction") or {}
    s = {"rno": race["rno"], "deadline": race["deadline"], "stage": pred.get("stage", "")}
    # 天候などの遅れ・中止（race_status）。結果ページの「レース中止」も中止として出す
    if race.get("deadline_sched"):
        s["sched"] = race["deadline_sched"]
    if race.get("stopped") or (race.get("result") or {}).get("cancelled"):
        s["cancelled"] = race.get("stopped") or "中止"
    if pred:
        s["confidence"] = pred["confidence"]["label"]
        s["pts"] = [len(pred["bets"]["main"]), len(pred["bets"]["sub"])]
        if race.get('primary_slip'):
            s['pts'] = [len(race['primary_slip']['tickets']), 0] if race['primary_slip']['kind'] == 'ana' else s['pts']
            s['primary_kind'] = race['primary_slip']['kind']
        s["level"] = pred["confidence"]["level"]
        s["honmei"] = [m["combo"] for m in pred["bets"]["main"][:3]]
        if s.get('primary_kind') == 'ana':
            s['honmei'] = race['primary_slip']['tickets'][:3]
            s['confidence'] = '穴予想'
    if race.get("result", {}).get("finished"):
        s["result"] = race["result"]["trifecta"]
        s["payout"] = race["result"]["trifecta_payout"]
        s["ninki"] = race["result"].get("trifecta_ninki")
        s["hit"] = race.get("hit")
    if race.get("reco") and s.get('primary_kind') != 'ana':
        rc = race["reco"]
        s["reco"] = {"verdict": rc["verdict"], "comp": rc["comp"], "n": len(rc["bets"]), "top": rc["bets"][0]["combo"] if rc["bets"] else None,
                     "market_hit": rc["market_hit"], "ai_hit": rc["ai_hit"],
                     "heads": list(dict.fromkeys(b["combo"][0] for b in rc["bets"])),
                     "boats": sorted({int(x) for b in rc["bets"] for x in b["combo"].split("-")})}
        if "r_hit" in race:
            s["reco"]["hit"] = race["r_hit"]
    if pred and pred.get("ana_pick"):
        s["ana"] = pred["ana_pick"]["frame"]
        if "a_hit" in race:
            s["ana_hit"] = race["a_hit"]
    if pred and pred.get("honmei_pick") and pred.get("stage") == "直前" and pred["bets"].get("mode") == "honmei" and s.get('primary_kind') != 'ana':
        hp = pred["honmei_pick"]
        s["hon"] = {"in": hp["in"], "axis": hp["axis"], "n": len(hp["bets"]), "comp": (race.get("honmei") or {}).get("comp")}
        if "h_hit" in race:
            s["hon"]["hit"] = race["h_hit"]
    if pred and pred.get("tsuke_pick") and pred.get("stage") == "直前" and (race.get("tsuke") or {}).get("active"):
        s["tsuke"] = {"frame": pred["tsuke_pick"]["frame"], "course": pred["tsuke_pick"]["course"], "n": len(pred["tsuke_pick"]["bets"]),
                      "comp": (race.get("tsuke") or {}).get("comp")}
        if "t_hit" in race:
            s["tsuke"]["hit"] = race["t_hit"]
    if pred and pred.get("in_worry"):
        s["in_worry"] = pred["in_worry"]["level"]
    spec = pred.get("specialists") if pred else None
    if spec:
        s["spec"] = [{"frame": x["frame"], "course": x["course"]} for x in spec]
        if "s_hit" in race:
            s["spec_hit"] = race["s_hit"]
    if race.get("value"):
        s["value"] = len(race["value"]["bets"])
        if race["value"]["bets"]:
            s["value_top"] = race["value"]["bets"][0]
        if "value_hit" in race:
            s["value_hit"] = race["value_hit"]
    return s


def judge(race: dict):
    pred, res = race.get("prediction"), race.get("result")
    if not pred or not res or not res.get("finished"):
        return
    from .primary_slip import tickets
    bought = tickets(race)
    hit = res["trifecta"] in bought
    race["hit"] = hit
    race["invest"] = 100 * len(bought)
    race["return"] = (res["trifecta_payout"] or 0) if hit else 0
    main = bought if (race.get('primary_slip') or {}).get('kind') == 'ana' else [b["combo"] for b in pred["bets"]["main"]]
    race["hit_main"] = res["trifecta"] in main
    race["invest_main"] = 100 * len(main)
    race["return_main"] = (res["trifecta_payout"] or 0) if race["hit_main"] else 0
    ap = pred.get("ana_pick")
    if ap:
        race["a_hit"] = res["trifecta"] in ap["bets"]
        race["a_invest"] = 100 * len(ap["bets"])
        race["a_return"] = (res["trifecta_payout"] or 0) if race["a_hit"] else 0
    sm = pred["bets"].get("seme") or []
    if sm and pred.get("stage") == "直前":
        race["k_hit"] = res["trifecta"] in sm
        race["k_invest"] = 100 * len(sm)
        race["k_return"] = (res["trifecta_payout"] or 0) if race["k_hit"] else 0
    hp = pred.get("honmei_pick")
    if hp and pred.get("stage") == "直前" and pred["bets"].get("mode") == "honmei":
        race["h_hit"] = res["trifecta"] in hp["bets"]
        race["h_invest"] = 100 * len(hp["bets"])
        race["h_return"] = (res["trifecta_payout"] or 0) if race["h_hit"] else 0
    tp = pred.get("tsuke_pick")
    if tp and pred.get("stage") == "直前" and (race.get("tsuke") or {}).get("active"):
        race["t_hit"] = res["trifecta"] in tp["bets"]
        race["t_invest"] = 100 * len(tp["bets"])
        race["t_return"] = (res["trifecta_payout"] or 0) if race["t_hit"] else 0
    reco = race.get("reco")
    if reco and reco["bets"] and reco["verdict"] == "自信あり" and reco.get("final", True):
        # 表示している「合成オッズ配分（1,000円）」どおりに買った場合で集計
        alloc = reco.get("alloc") or {b["combo"]: 100 for b in reco["bets"]}
        race["r_hit"] = res["trifecta"] in alloc
        race["r_invest"] = sum(alloc.values())
        race["r_return"] = (res["trifecta_payout"] or 0) * alloc[res["trifecta"]] // 100 if race["r_hit"] else 0
        race["r_conf"] = reco["verdict"] == "自信あり"
    spec = pred.get("specialists") or []
    if spec and res.get("win"):
        race["s_invest"] = 100 * len(spec)
        race["s_hit"] = any(s["frame"] == res["win"] for s in spec)
        race["s_return"] = (res.get("win_payout") or 0) if race["s_hit"] else 0
    val = race.get("value")
    if val and val["bets"] and val.get("final", True):
        combos = [b["combo"] for b in val["bets"]]
        race["value_hit"] = res["trifecta"] in combos
        race["v_invest"] = 100 * len(combos)
        race["v_return"] = (res["trifecta_payout"] or 0) if race["value_hit"] else 0


ODDS_EARLY_EVERY = 10       # 締切35分前より前のオッズ（表示用）を取り直す間隔（分）
ODDS_EARLY_MAX_COUNT = 250  # 1回の更新で、公式への取得がこの回数に達したら、締切35分前より前のオッズは次の回へ（上限は400回）

# --phase near で先に取るレース：締切35分前〜締切（直前情報・オッズ）と、締切後30分まで（結果）
NEAR_BEFORE_MIN = 35
NEAR_AFTER_MIN = 30
# 結果を取りに行くのは締切の何分後からか。公式の結果は締切の5.2〜6.3分後に出た（2026-12-28 昼の4レースを30秒おきに実測）。
# 以前は7分（空振りすると次の回＝約10分後まで待つため）。速い経路（tools/fast_loop.py・2026-12-30）で
# 取得が約1.5〜2.5分おきになったので、5分から読みに行く。空振りしても次の周で読み直すので、公式に出てから
# 表示までが短くなる（以前：公式+2〜11分 → 速い経路：公式+0〜3分＋公開）。
# 出ていなければ次の周（回）にもう一度読む（1回1件。RESULT_MAX_TRIES 回まで）
RESULT_AFTER_MIN = 5
# 結果を読みに行く回数の上限（当日）。速い経路では読みに行く間隔が短いので、以前の12回（約2時間分）から20回にした（約30分〜3時間分）
RESULT_MAX_TRIES = 20
# 前日〜3日前の取り損ねの読み直し（late_results）は12回のまま。プレミアムのモーター集計（premium_motor.RESULT_TRIES_LIMIT）が
# 「12回読んだら結果はそろった」とみなして夜の集計を進めるので、それと同じにする（20回にすると朝の反映が遅れうる）
LATE_MAX_TRIES = 12
# 結果は出たのに、着順・スタート（ST）の表がまだのレースの読み直し（2026-12-31）。
# 公式の結果のページは、払戻金が先に出て、着順・スタートの表があとから出ることがある。速い経路（12/30〜）は締切5分後から
# 毎周（約80秒おき）読むので、前の決まり（3回まで・間をあけない）では表が出る前に3回を使い切り、12/30 は192レースのうち128、
# 12/31 は216のうち160で、着順・スタートが空のまま残った。失敗した読みも1回に数えていた（12/31 16:54 の回）。
START_RETRY_EVERY = 5        # 分：前に読んでから、これだけあける
# 20回読んでも結果が出なかったレースは、その日のうちは RESULT_SLOW_EVERY 分おきに読み直す（2027-01-01）。
# 速い経路では20回を締切の約45分後までに使い切る。常滑4R（締切11:41）はその間に結果が取れず、公式に結果が出たあとも
# 読みに行かなくなって、締切+447分まで結果なしのままだった（前の日の読み直し late_results は12回で止まるので拾わない）。
RESULT_SLOW_EVERY = 10
START_MAX_READS = 8          # 読めたのに表がまだ、を数える上限（失敗した読みは数えない）
START_REFILL_PER_RUN = 5     # 1回の取得で、この読み直しに使う上限（締切前のレースの取得を邪魔しない）
_REFILL = {"n": 0}
_REFILL_LOCK = threading.Lock()


def result_due(race: dict, dl: datetime, now: datetime) -> bool:
    """結果を読みに行く時か。締切 RESULT_AFTER_MIN 分後から、RESULT_MAX_TRIES 回までは毎回。
    それでも出なければ、その日のうちは前に読んでから RESULT_SLOW_EVERY 分ごと（前の日は late_results の受け持ち）"""
    outcome = race.get("result") or {}
    if now < dl + timedelta(minutes=RESULT_AFTER_MIN) or outcome.get("finished") or outcome.get("cancelled"):
        return False
    if race.get("result_tries", 0) < RESULT_MAX_TRIES:
        return True
    if race.get("stopped") or now.date() != dl.date():    # 中止（公式トップの「◯R以降中止」）は読み直さない
        return False
    at = race.get("result_checked_at")
    if at:
        try:
            if (now - datetime.fromisoformat(at)).total_seconds() < RESULT_SLOW_EVERY * 60:
                return False
        except (TypeError, ValueError):
            pass
    return True


def start_refill_due(race: dict) -> bool:
    """着順・スタートの読み直しをする時か（結果は確定・表が空・上限の内・前の読みから START_RETRY_EVERY 分）"""
    r0 = race.get("result") or {}
    if not r0.get("finished") or r0.get("cancelled") or (r0.get("start") and r0.get("order")):
        return False
    if race.get("start_reads", 0) >= START_MAX_READS:
        return False
    at = race.get("start_checked_at")
    if at:
        try:
            if (datetime.now(JST) - datetime.fromisoformat(at)).total_seconds() < START_RETRY_EVERY * 60:
                return False
        except (TypeError, ValueError):
            pass
    return True


def take_refill() -> bool:
    with _REFILL_LOCK:
        if _REFILL["n"] >= START_REFILL_PER_RUN:
            return False
        _REFILL["n"] += 1
        return True
# rest の最後の、展示の表示用の再確認（締切25分前〜締切で、展示タイムがまだのレースだけ。1レース1回）
RECHECK_BEFORE_MIN = 25
RECHECK_MAX_REQUESTS = 30   # 1回の更新での上限（400回の上限の内側）
RECHECK_BUDGET = 60         # 秒（2026-12-30：見つけたレースは予想の作り直しとオッズの取得もするので 45 → 60）
# 速い経路では、締切まで遠いレース（FAR_MIN 分より先）は、直前情報とオッズを毎回ではなく、前に読んでから FAR_REFRESH_MIN 分たってから読む。
# 速い経路の1周（約1.5分・公式への読み約33回）では、締切35分以内の約12レース × 4回（直前情報・3連単・2連単・単勝）＝約48回を
# 読み切れず、展示が公式に出てから見えるまで中央値5分かかった（2026-12-30 本番）。公式の展示は締切16.5分前（中央値）・
# 22.4分前（90%）・最も早くて24.8分前に出た（12/30 の26レース）ので、締切25分より先のレースは数分おきで足りる。
# 速い経路（--phase fast）だけで使う。今までの手順は変えない。
FAR_MIN = 25
FAR_REFRESH_MIN = 3
# 速い経路では、表示だけに使う2連単・単勝のオッズは、締切 SIDE_ODDS_EVERY_UNTIL 分前までは FAR_REFRESH_MIN 分おきに読む
# （3連単と直前情報は毎周）。12/30 本番：締切35分前に窓に入ったレースが、締切13分前ごろまで約22分間1度も読まれなかった
# （丸亀1R・下関1R・児島10R）。1レース4回 → 約3回にして、窓の中を毎周読めるようにする。締切8分前からは全部毎周。
SIDE_ODDS_EVERY_UNTIL = 8
# 速い経路では、締切 MID_ODDS_FROM〜MID_ODDS_TO 分前のレースの3連単オッズを、MID_ODDS_EVERY 分おきに周の一番先で読む（オッズだけ・1レース1回）。
# 12/31 本番：レース場が多い昼は、締切が近い順に読むと締切35〜13分前のレースまで周の時間が届かず、締切12分前ごろまで1度も
# 読まれなかった（戸田6R：締切 13:00 で、最初の読みが 12:48）。見張りに「締切前オッズなし」が続いた。
# 展示がまだ取れていないレースは、直前情報も一緒に読む（公式の展示は締切16.5分前（中央値）・最も早くて24.8分前に出る）。
# 展示が出ていたら、その場でふつうの取得と同じ処理（予想の作り直し → オッズ → 期待値・買い目）をする（12/31 本人方針
# 「オッズ・展示が見たい時に反映されてないのはごみ」）。2連単はまだ1度も読んでいないときだけ一緒に読む。単勝はふつうの順番で読む
MID_ODDS_FROM = 25
MID_ODDS_TO = 13
MID_ODDS_EVERY = 3
# 速い経路では、展示がもう取れたレースの直前情報は、毎周ではなく FAR_REFRESH_MIN 分おきに読み直す（締切 BEFORE_SETTLED_UNTIL 分前からは毎周）。
# 12/31 本番：昼〜夕方のレースが多い時間に、展示の済んだレースの直前情報を毎周読み直して周の時間を使い、まだ展示を取れていない
# 締切近くのレースに届かなかった（桐生2R：締切 15:48、15:36 の次の読みが 15:45 → 「直前」の予想が締切3分前）。
# 展示のあとで変わるのは天気・風くらいなので、3分おきで足りる。オッズは今までどおり毎周読む
BEFORE_SETTLED_UNTIL = 3
# 単勝オッズ（表示用・全レース。2027-01-01 本人指示：Search Console の「ボートレース単勝オッズ」などの受け皿）。
# 今までは B級のコース巧者がいるレースだけ読んでいた。公式への読みを増やしすぎないよう、全レースは次の2つだけ：
#  - 締切 WIN_NEAR_MIN 分前から：WIN_NEAR_EVERY 分おき（締切35分前からの取得の中で）
#  - 締切35分前より前：表示用のオッズ（odds_early・10分おき・周の最後で時間が残ったときだけ）と一緒に
# 2027-01-02 本番確認：締切15分前からだと、締切35〜15分前のあいだ単勝だけ古いまま残り、
# 締切15〜19分前のレースで単勝が22分前（3連単は3分前）になっていた。締切35分前から5分おきに読む。
# 発売前（全部0）は入れない
WIN_NEAR_MIN = 35
WIN_NEAR_EVERY = 5
# 残りの取得がこれより少ない回は、先の公開をしない（すぐ通常の公開が来るので、公開を2回にすると回が長くなるだけ）
EARLY_PUBLISH_MIN_REST = 40  # 取得の回数の見積もり（1回約1秒）
PHASE_STATE = Path(os.environ.get("RUN_PHASE_STATE", ROOT / ".cache" / "run_phase.json"))
# 遅れの見張り（tools/delay_monitor.py）への記録。公開はしない（同じ回の見張りが読むだけ）
MONITOR_DIR = Path(os.environ.get("TEILOG_MONITOR_DIR", ROOT / ".cache" / "monitor"))
STATUS_OK: list = []   # この回に公式トップ（遅れ・中止）を読めたか（refresh_status が足す）


def monitor_record(phase: str, f, inherited: int = 0) -> None:
    """この回の公式への読みの回数・失敗・時間切れ・公式トップを読めたかを残す。失敗しても取得は止めない"""
    try:
        MONITOR_DIR.mkdir(parents=True, exist_ok=True)
        rec = {"phase": phase, "requests": max(0, int(getattr(f, "count", 0)) - inherited), "errors": int(getattr(f, "errors", 0)),
               "exhausted": bool(getattr(f, "exhausted", False))}
        if STATUS_OK:
            rec["status_ok"] = all(STATUS_OK)
        kinds = getattr(f, "err_kinds", None)
        if kinds:
            # 失敗の種類と中身（12/31 16:54 の回で、どう断られたかが分からなかった）。見張り・速い経路の注記が読む
            rec["error_kinds"] = dict(kinds)
            rec["error_samples"] = list(getattr(f, "err_samples", []))[:5]
        (MONITOR_DIR / f"run-{phase}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    except Exception:
        traceback.print_exc()


def rest_estimate(date: str, idx: dict, now: datetime, done: set) -> int:
    """rest で公式に取りに行く回数のおおよその見積もり（出走表・締切35分より前のオッズ・結果）。保存済みのデータを見るだけ"""
    n = 0
    for v in idx.get("venues", []):
        for r in v.get("races", []):
            if f'{v["jcd"]}-{r["rno"]}' in done:
                continue
            dl = _dl(date, r["deadline"])
            race = _load(race_path(date, v["jcd"], r["rno"])) or {}
            outcome = race.get("result") or {}
            if "racelist" not in race:
                n += 1 if now <= dl + timedelta(minutes=30) else 0
            elif now < dl and "odds_pre" not in race:
                early = race.get("odds_early")
                if not early or _age_min(date, early.get("at", ""), now) >= ODDS_EARLY_EVERY:
                    n += 2
            elif result_due(race, dl, now):
                n += 2
    return n


def fetch_order(date: str, deadline: str, now: datetime, phase: str = "all", row: dict | None = None) -> tuple:
    """取得する順番の鍵。ふだんは締切の近い順（前後とも）。
    速い経路（fast）は1周60秒で打ち切るので、締切の近い順だけだと、締切35分より先のレースの表示用オッズ（10分おき・2回ずつ）で
    毎周の時間を使い切り、締切30分を過ぎて結果がまだのレースに届かない（2026-12-30 本番：7レースの結果が2時間出なかった）。
    fast では「締切35分前より先のレース」を最後に回す（締切を過ぎて結果がそろったレースは公式を読まないので、前に置いても時間を使わない）。
    さらに fast では、締切5分を過ぎて一覧に結果がないレースを一番先にする。締切35分以内のレースだけで1周を使い切るので、
    何時間も前のレースの結果に届かなかった（12/30 本番：津3R が締切から3時間以上、結果なし）。結果を読めば終わり（1〜2回）なので、
    先に置いても周の時間はほとんど使わない（一覧が古くて実はそろっているレースは、公式を読まない）"""
    dl = _dl(date, deadline)
    if phase == "fast" and row is not None and now >= dl + timedelta(minutes=RESULT_AFTER_MIN) and not row.get("result") and not row.get("cancelled"):
        return (-1, abs((dl - now).total_seconds()))
    far = phase == "fast" and dl - timedelta(minutes=NEAR_BEFORE_MIN) > now
    return (int(far), abs((dl - now).total_seconds()))


def summary_from_file(date: str, jcd: str, r: dict) -> dict:
    """この回に処理しなかったレース（取得の上限で打ち切り・rest の near 分）の一覧の行を、レースのデータから作り直す。
    一覧の行は前の回の index.json のままだと、待たされた回が古いデータで始まって新しい一覧を上書きしたとき（2026-12-30 11:59 の回）、
    結果のないままの行が、そのレースを読み直すまで残る。締切・遅れ・中止（refresh_status が入れる）は一覧の値を残す"""
    race = _load(race_path(date, jcd, r["rno"]))
    if not race or race.get("rno") != r["rno"]:
        return r
    try:
        s = summarize(race)
    except Exception:
        return r
    for k in ("deadline", "sched", "cancelled"):
        if k in r:
            s[k] = r[k]
    if "sched" not in r:
        s.pop("sched", None)
    return s


def mid_odds_jobs(date: str, idx: dict, now: datetime, done: set = frozenset()) -> list:
    """速い経路の周の一番先に読むレース（締切25〜13分前で、オッズを3分以上読んでいないもの）。
    予想がまだのレース（出走表を読む前）は、ふつうの順番にまかせる"""
    out = []
    for v in idx.get("venues", []):
        for r in v.get("races", []):
            if f'{v["jcd"]}-{r["rno"]}' in done or r.get("cancelled") or r.get("result"):
                continue
            dl = _dl(date, r["deadline"])
            if not dl - timedelta(minutes=MID_ODDS_FROM) <= now < dl - timedelta(minutes=MID_ODDS_TO):
                continue
            race = _load(race_path(date, v["jcd"], r["rno"])) or {}
            if race.get("racelist") and race.get("prediction") and not recently_fetched(race, "odds_pre", MID_ODDS_EVERY):
                out.append((v, r))
    out.sort(key=lambda x: _dl(date, x[1]["deadline"]))
    return out


def read_win_odds(f, race: dict, jcd: str, rno: int, date: str, now: datetime) -> bool:
    """単勝オッズ（1〜6号艇）を読んで race["win_odds"] に入れる。発売前（値が全部0か空）は入れない。入れたら True。
    表示だけに使うので、読めなかったとき（公式の失敗・上限）は何もしない（そのレースのほかの取得・判定を止めない）"""
    try:
        wo = O.parse_oddstf(f.oddstf(jcd, rno, date))
    except Exception:
        return False
    if not wo or not any(x == x and x > 0 for x in wo):
        return False
    race["win_odds"] = {"at": now.strftime("%H:%M"), "v": [None if x != x else x for x in wo]}
    from .research_snapshot import mark_fetched
    mark_fetched(race, 'win_odds', datetime.now(JST))
    return True


def recently_fetched(race: dict, field: str, minutes: float) -> bool:
    """research_fetched_at[field]（取得の完了時刻）から minutes 分たっていないか"""
    at = (race.get("research_fetched_at") or {}).get(field)
    try:
        return (datetime.now(JST) - datetime.fromisoformat(at)).total_seconds() < minutes * 60
    except (TypeError, ValueError):
        return False


def has_exhibit(before) -> bool:
    """直前情報に展示タイムが1艇でもあるか"""
    return any(b.get("exhibit_time") for b in (before or {}).get("boats", []))


def is_near(date: str, deadline: str, now: datetime) -> bool:
    dl = _dl(date, deadline)
    return dl - timedelta(minutes=NEAR_BEFORE_MIN) <= now < dl + timedelta(minutes=NEAR_AFTER_MIN)


def recheck_exhibition(f, date: str, idx: dict, now: datetime) -> dict:
    """展示の再確認。締切25分前〜締切で、展示タイムがまだ取れていないレースだけ、公式の直前情報を1回読む。
    取れたら、その場で通常の取得と同じ処理（process_race：直前情報 → 予想の作り直し → オッズ → 期待値・買い目・研究記録）を
    その時刻でやる（2026-12-30 本人指示「要約帯は再確認時に予想を作り直して遅れ0分」）。以前は表示用の before_live に入れるだけで、
    要約帯の「直前予想」は次の回（中央値5.3分後）だった。
    作り直しが途中で止まったとき（取得の上限・締切を越えた）だけ、今まで通り before_live（表示用）に入れる。
    戻り値の "repredicted" は作り直したレースの (jcd, rno, 要約)。呼んだ側が index の一覧に入れる。"""
    out = {"read": 0, "found": 0, "repredicted": []}
    todo = []
    for v in idx.get("venues", []):
        for r in v.get("races", []):
            dl = _dl(date, r["deadline"])
            if dl - timedelta(minutes=RECHECK_BEFORE_MIN) <= now < dl:
                todo.append((dl, v, r))
    import threading
    lock = threading.Lock()

    def one(item):
        dl, v, r = item
        path = race_path(date, v["jcd"], r["rno"])
        race = _load(path)
        if not race or not race.get("racelist") or has_exhibit(race.get("before")) or has_exhibit(race.get("before_live")):
            return
        if f.exhausted:
            return
        try:
            bi = parse.parse_beforeinfo(f.beforeinfo(v["jcd"], r["rno"], date))
        except Exception:
            if not f.exhausted:
                traceback.print_exc()
            return
        with lock:
            out["read"] += 1
        got = datetime.now(JST)
        if not has_exhibit(bi) or got >= dl:
            return
        try:
            fresh = process_race(f, date, v, r, got, before_info=bi)
        except Exception:
            if not f.exhausted:
                traceback.print_exc()
            fresh = None
            race = _load(path) or race
        if fresh and has_exhibit(fresh.get("before")) and (fresh.get("prediction") or {}).get("stage") == "直前":
            with lock:
                out["found"] += 1
                out["repredicted"].append((v["jcd"], r["rno"], summarize(fresh)))
            return
        if fresh:
            race = fresh
        race["before_live"] = dict(bi, fetched_at=got.isoformat())
        if bi.get("exhibition_done") and hasattr(f, "oriten") and not f.exhausted:
            try:
                ot = parse.parse_oriten(f.oriten(v["jcd"], r["rno"], date))
            except Exception:
                ot = None
            if ot:
                race["oriten_live"] = ot
        _save(path, race)
        with lock:
            out["found"] += 1

    # 締切の近い順に、並行で（作り直しはオッズも読むので、1レースずつだと時間の上限に届く）
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, sorted(todo, key=lambda x: x[0])))
    out["repredicted"].sort()
    return out


def has_odds(v) -> bool:
    """3連単オッズに数字が1つでもあるか。発売前の公式ページは全部 0.0"""
    return any(isinstance(x, (int, float)) and x == x and x > 0 for x in (v or []))


def _age_min(date: str, hm: str, now: datetime) -> float:
    """その日の HH:MM から now までの分。読めないときは大きな値（取り直す）"""
    try:
        return (now - _dl(date, hm)).total_seconds() / 60
    except Exception:
        return 1e9


def process_race(f: Fetcher, date: str, v: dict, r: dict, now: datetime, before_info: dict | None = None,
                 far_refresh: bool = False, odds_only: bool = False) -> dict:
    """1レースを処理する。before_info：その時刻にもう読んだ直前情報（展示の再確認から。同じページを2回読まない）
    odds_only：3連単オッズだけ読む（速い経路の、締切25〜13分前の先読み。MID_ODDS_FROM の説明）。before_info があれば保存する"""
    jcd, rno = v["jcd"], r["rno"]
    path = race_path(date, jcd, rno)
    race = _load(path) or {"date": date, "jcd": jcd, "venue": v["name"], "rno": rno, "deadline": r["deadline"]}
    dl = _dl(date, r["deadline"])
    # A worker may start before the deadline and finish after it. Keep the entire
    # pre-race update atomic, including odds-based ticket filtering and snapshots.
    locked_fields = ('racelist', 'race_name', 'before', 'oriten', 'before_final', 'prediction',
                     'start_timing', 'start_slit', 'odds_pre', 'odds_early', 'value', 'reco', 'honmei',
                     'seme', 'tsuke', 'win_odds', 'primary_slip', 'arechu_pick', 'research_snapshot', 'research_fetched_at',
                     'before_live', 'oriten_live')
    prior = deepcopy({k: race[k] for k in locked_fields if k in race}) if now < dl else {}
    changed = False
    if race.get('deadline') != r['deadline']:
        race['deadline'] = r['deadline']
        changed = True

    # 1) 出走表
    # 締切まで2時間以内は必ず、それより先のレースも時間の余裕があれば取る（締切が近い順に処理するので直近が優先）
    if "racelist" not in race and now <= dl + timedelta(minutes=30) and not odds_only:
        rl = parse.parse_racelist(f.racelist(jcd, rno, date))
        if len(rl.get("boats", [])) == 6:
            race["racelist"] = rl
            from .research_snapshot import mark_fetched
            mark_fetched(race, 'racelist', datetime.now(JST))
            race["race_name"] = rl.get("race_name", "")
            changed = True

    # 締切まで遠いレースで、直前情報もオッズも少し前に読んだばかりなら、この回は読まない（FAR_MIN の説明）。
    # 予想を作り直す回（予想の版が変わった・出走表や締切が変わった）と、展示の再確認から来たときは読む
    # （作り直した予想は、オッズで本線・押さえを絞る所までを同じ回でやる）
    from .predict import PRED_VERSION as _PV
    far_skip = (far_refresh and before_info is None and not changed and dl - now > timedelta(minutes=FAR_MIN) and "odds_pre" in race
                and (race.get("prediction") or {}).get("version") == _PV
                and recently_fetched(race, "before", FAR_REFRESH_MIN) and recently_fetched(race, "odds_pre", FAR_REFRESH_MIN))
    # 展示が済んだレースの直前情報は、3分おき（BEFORE_SETTLED_UNTIL の説明）。オッズと期待値の作り直しは毎周
    before_settled = (far_refresh and before_info is None and not changed and (race.get("before") or {}).get("exhibition_done")
                      and (race.get("prediction") or {}).get("version") == _PV
                      and dl - now > timedelta(minutes=BEFORE_SETTLED_UNTIL) and recently_fetched(race, "before", FAR_REFRESH_MIN))

    # 2) 直前情報（締切前のみ予想を更新＝締切後は固定）
    if ("racelist" in race and dl - timedelta(minutes=35) <= now < dl and datetime.now(JST) < dl and not far_skip
            and (not odds_only or before_info is not None) and not before_settled):
        bi = before_info if before_info is not None else parse.parse_beforeinfo(f.beforeinfo(jcd, rno, date))
        race["before"] = bi
        from .research_snapshot import mark_fetched
        mark_fetched(race, 'before', datetime.now(JST))
        # 詳細展示（一周・まわり足・直線）は、6艇そろって取れたら読み直さない（速い経路では周が増えるので、公式への読みを減らす）
        # 欠場の艇は詳細展示も走らないので、その分は数えない（2026-12-31）
        have_oriten = len(((race.get("oriten") or {}).get("rows")) or {}) >= 6 - sum(1 for b in bi.get("boats", []) if b.get("absent"))
        if bi["exhibition_done"] and not have_oriten:
            try:
                ot = parse.parse_oriten(f.oriten(jcd, rno, date)) if hasattr(f, "oriten") else None
            except Exception:
                ot = None
            if ot:
                race["oriten"] = ot
                mark_fetched(race, 'oriten', datetime.now(JST))
        if bi["exhibition_done"] and now >= dl - timedelta(minutes=8):
            race["before_final"] = True
        # 通常の取得で展示が取れたら、表示用の再確認（recheck_exhibition）の分はもう使わない
        if has_exhibit(bi):
            race.pop("before_live", None)
        if race.get("oriten"):
            race.pop("oriten_live", None)
        changed = True

    from .predict import PRED_VERSION
    stale = (race.get("prediction") or {}).get("version") != PRED_VERSION
    if "racelist" in race and now < dl and datetime.now(JST) < dl and (changed or stale):
        race["prediction"] = predict(jcd, race["racelist"], race.get("before"), race_date=date, oriten=race.get('oriten'))
        race["prediction"]["made_at"] = now.strftime("%H:%M")
        from .research_snapshot import mark_fetched
        mark_fetched(race, 'prediction', datetime.now(JST))
        changed = True

    # 本番STの参考値を締切前に固定。勝率・買い目のモデルとは独立。
    if "racelist" in race and now < dl and not (race.get('result') or {}).get('finished'):
        from .start_timing import capture as capture_start_timing
        timing = capture_start_timing(race, v, datetime.now(JST))
        completed_at = datetime.now(JST)
        if timing and completed_at < dl:
            timing['captured_at'] = completed_at.isoformat()
            race["start_timing"] = timing
            changed = True
        if race.get('before'):
            from .slit_model import build as build_slit
            slit = build_slit(race)
            completed_at = datetime.now(JST)
            if completed_at < dl:
                slit['captured_at'] = completed_at.isoformat()
                race['start_slit'] = slit
                changed = True

    # 2b) 締切35分前〜締切：オッズを毎回取り直して表示。3連単オッズ × AI で期待値判定（締切後は固定）。締切25分より先は数分おき（far_skip）
    if race.get("prediction") and dl - timedelta(minutes=35) <= now < dl and datetime.now(JST) < dl and not far_skip:
        ov = O.parse_odds3t(f.odds3t(jcd, rno, date))
        if ov:
            from .research_snapshot import mark_fetched
            mark_fetched(race, 'odds_pre', datetime.now(JST))
            at = now.strftime("%H:%M")
            side_skip = (far_refresh and dl - now > timedelta(minutes=SIDE_ODDS_EVERY_UNTIL))   # 速い経路・締切8分前まで
            prev = race.get("odds_pre") or {}
            if prev.get("ex") and (odds_only or (side_skip and recently_fetched(race, "odds_2t", FAR_REFRESH_MIN))):
                ex, ex_at = prev["ex"], prev.get("ex_at", prev.get("at"))   # 2連単（表示だけ）は少し前のもの
            else:
                ex, ex_at = O.parse_odds2t(f.odds2tf(jcd, rno, date)) or {}, at
                mark_fetched(race, 'odds_2t', datetime.now(JST))
            race["odds_pre"] = {"at": at, "v": [None if x != x else x for x in ov], "ex": ex, "ex_at": ex_at}
            model = load_model() or {}
            val = O.value_bets(dict(zip(O.COMBOS, race["prediction"]["p3"])), ov, model.get("blend"))
            val["at"] = at
            val["final"] = now >= dl - timedelta(minutes=7)
            race["value"] = val
            pb = race["prediction"]["bets"]
            reco = O.recommend(race["prediction"]["p3"], ov, cand=[b["combo"] for b in pb["main"] + pb["sub"]])
            reco["at"], reco["final"] = at, val["final"]
            reco["stage"] = race["prediction"].get("stage", "")
            if reco["verdict"] == "自信あり" and reco["stage"] != "直前":
                # 展示を見るまでは「自信あり」を出さない（出走表だけの自信は当てにしない）
                reco["verdict"] = "推奨"
            race["reco"] = reco
            hp = race["prediction"].get("honmei_pick")
            if hp:
                odh = dict(zip(O.COMBOS, ov))
                hv = [odh.get(c) for c in hp["bets"]]
                hi = sum(1 / x for x in hv if x and x == x and x > 0)
                race["honmei"] = {"at": at, "comp": round(1 / hi, 2) if hi else None, "odds": {c: (x if x and x == x else None) for c, x in zip(hp["bets"], hv)}}
                # 固い3点は、合成オッズが安くても（5倍・6倍の目ばかりでも）そのまま出す
                # 検証：合成2.5倍未満の固いレース596件でも、3点で的中40%・回収85%（全レース平均78%より上）
            # 10倍未満の目は本線・押さえから外す（検証：外しても回収率は78%のまま。妙味の薄い目を並べない）
            pb2 = race["prediction"]["bets"]
            if pb2.get("mode") != "honmei":
                odm = dict(zip(O.COMBOS, ov))
                keep = lambda arr: [b for b in arr if not (odm.get(b["combo"]) and odm[b["combo"]] == odm[b["combo"]] and odm[b["combo"]] < 10)]
                cut = [b["combo"] for b in pb2["main"] + pb2["sub"] if b not in keep([b])]
                if cut:
                    pb2.setdefault("cut", [])
                    pb2["cut"] = sorted(set(pb2["cut"]) | set(cut))
                    pb2["main"], pb2["sub"] = keep(pb2["main"]), keep(pb2["sub"])
                    if not pb2["main"] and pb2["sub"]:
                        pb2["main"], pb2["sub"] = pb2["sub"][:2], pb2["sub"][2:]
            sm = race["prediction"]["bets"].get("seme") or []
            if sm:
                ods = dict(zip(O.COMBOS, ov))
                sv = [ods.get(c) for c in sm]
                si = sum(1 / x for x in sv if x and x == x and x > 0)
                race["seme"] = {"at": at, "comp": round(1 / si, 2) if si else None, "odds": {c: (x if x and x == x else None) for c, x in zip(sm, sv)}}
            tp = race["prediction"].get("tsuke_pick")
            if tp:
                od = dict(zip(O.COMBOS, ov))
                vs = [od.get(c) for c in tp["bets"]]
                inv = sum(1 / x for x in vs if x and x == x and x > 0)
                # オッズが見ているインの1着の見込み。45%未満のときだけ「穴狙い」として出す
                # （検証：穴狙い1,102レースのうちインの見込み45%未満 519レース 回収100%・偶数日92%/奇数日108%、60%以上は53%）
                inf = str(race["prediction"]["entry"][0])
                iv = sum(1 / x for c, x in od.items() if x and x == x and x > 0 and c.startswith(inf + "-"))
                tv = sum(1 / x for x in od.values() if x and x == x and x > 0)
                in_mkt = round(iv / tv, 3) if tv else None
                race["tsuke"] = {"at": at, "final": val["final"], "comp": round(1 / inv, 2) if inv else None, "in_mkt": in_mkt,
                                 "active": in_mkt is not None and in_mkt < 0.45,
                                 "odds": {c: (x if x and x == x else None) for c, x in zip(tp["bets"], vs)}}
            changed = True
        if race["prediction"].get("specialists"):   # B級のコース巧者（単勝で追跡）：今までどおり
            skip_win = (far_refresh and dl - now > timedelta(minutes=SIDE_ODDS_EVERY_UNTIL)
                        and race.get("win_odds") and recently_fetched(race, "win_odds", FAR_REFRESH_MIN))
        else:                                        # 全レース：締切 WIN_NEAR_MIN 分前から WIN_NEAR_EVERY 分おき
            skip_win = dl - now > timedelta(minutes=WIN_NEAR_MIN) or bool(race.get("win_odds") and recently_fetched(race, "win_odds", WIN_NEAR_EVERY))
        if not odds_only and not skip_win:
            read_win_odds(f, race, jcd, rno, date, now)

    # 2c) 締切35分前より前：公式に出ているオッズを表示用に取る（ODDS_EARLY_EVERY 分ごとに取り直す）。
    #     表示専用。value / reco / 買い目 / 研究スナップショットは odds_pre だけを使う。
    #     発売前の公式ページは120マス全部「0.0」。それも時刻つきで残し（表示は sitegen が数字の無いものを出さない）、
    #     同じ間隔で取り直す（発売前に毎回取りに行かない）。
    #     その回の取得が ODDS_EARLY_MAX_COUNT 回を超えたら、残りは次の回に回す（締切の近い順に処理するので、
    #     締切前・結果のレースは先に終わっている。回の長さと公式への負担を抑える）
    early = race.get("odds_early")
    if (race.get("racelist") and "odds_pre" not in race and now < dl and datetime.now(JST) < dl
            and (not early or _age_min(date, early.get("at", ""), now) >= ODDS_EARLY_EVERY)
            and getattr(f, "count", 0) < ODDS_EARLY_MAX_COUNT):
        try:
            ov = O.parse_odds3t(f.odds3t(jcd, rno, date))
            if ov:
                ex = (O.parse_odds2t(f.odds2tf(jcd, rno, date)) or {}) if has_odds(ov) else {}
                race["odds_early"] = {"at": now.strftime("%H:%M"), "v": [None if x != x else x for x in ov], "ex": ex}
                changed = True
                if has_odds(ov):   # 発売中なら単勝も（表示用。WIN_NEAR_MIN の説明）
                    read_win_odds(f, race, jcd, rno, date, now)
        except Exception:
            pass

    # 取得中に締切を越える場合があるため、実際の取得完了時刻で判定する。
    # 研究用入力だけを固定し、締切後・結果判明後には更新しない。
    from .research_snapshot import capture
    from .primary_slip import prepare
    if now < dl and prepare(race, datetime.now(JST)):
        changed = True
    if now < dl and capture(race, datetime.now(JST), dl):
        changed = True

    if now < dl and datetime.now(JST) >= dl:
        for key in locked_fields:
            if key in prior:
                race[key] = prior[key]
            else:
                race.pop(key, None)

    # 3) 結果
    outcome = race.get("result") or {}
    if result_due(race, dl, now):
        res = parse.parse_result(f.result(jcd, rno, date))
        race["result_tries"] = race.get("result_tries", 0) + 1
        race["result_checked_at"] = now.isoformat(timespec="seconds")
        race["result"] = res
        if res.get("finished") and (not res.get("start") or not res.get("order")):
            race["start_checked_at"] = datetime.now(JST).isoformat(timespec="seconds")   # 表がまだ → 読み直しは数分あけてから
        if res.get("finished") and not res.get("cancelled") and "odds_final" not in race:
            # 確定オッズ（終わったレースのページは確定オッズで表示する。1レース1回だけ取る）
            try:
                ov = O.parse_odds3t(f.odds3t(jcd, rno, date))
                if ov:
                    race["odds_final"] = [None if x != x else x for x in ov]
            except Exception:
                pass
        judge(race)
        changed = True

    # 結果はあるのに着順・スタート（スリット）の表が無いレースは、数分おきに読み直す（START_RETRY_EVERY の説明）
    r0 = race.get("result") or {}
    if start_refill_due(race) and take_refill():
        race["start_checked_at"] = datetime.now(JST).isoformat(timespec="seconds")
        try:
            res = parse.parse_result(f.result(jcd, rno, date))
        except Exception:
            res = None          # 読めなかった回は数えない（次の機会にまた読む）
        if res is not None:
            if res.get("finished"):
                for k in ("start", "order", "trifecta_ninki", "kimarite", "refunded"):
                    if res.get(k):
                        r0[k] = res[k]
                race["result"] = r0
            if not (r0.get("start") and r0.get("order")):
                race["start_reads"] = race.get("start_reads", 0) + 1
        changed = True

    if changed:
        race["updated_at"] = now.strftime("%Y-%m-%dT%H:%M")
        _save(path, race)
    return race


def build_stats():
    days = sorted(p.name for p in (DATA / "races").glob("*") if p.is_dir()) if (DATA / "races").exists() else []
    hist = _load(DATA / "history.json", {})
    for d in days:
        agg = {"races": 0, "hits": 0, "invest": 0, "return": 0, "hits_main": 0, "invest_main": 0, "return_main": 0, "best": [],
               "v_checked": 0, "v_races": 0, "v_hits": 0, "v_invest": 0, "v_return": 0, "v_best": [],
               "s_boats": 0, "s_hits": 0, "s_invest": 0, "s_return": 0,
               "r_races": 0, "r_hits": 0, "r_invest": 0, "r_return": 0, "rc_races": 0, "rc_hits": 0, "rc_invest": 0, "rc_return": 0, "gachi": 0,
               "a_races": 0, "a_hits": 0, "a_invest": 0, "a_return": 0,
               "t_races": 0, "t_hits": 0, "t_invest": 0, "t_return": 0,
               "h_races": 0, "h_hits": 0, "h_invest": 0, "h_return": 0,
               "k_races": 0, "k_hits": 0, "k_invest": 0, "k_return": 0}
        for p in sorted((DATA / "races" / d).glob("*.json")):
            r = _load(p, {})
            if r.get("hit") is None:
                continue
            if r.get("value") is not None:
                agg["v_checked"] += 1
            if r.get("reco", {}).get("verdict") == "購入非推奨":
                agg["gachi"] += 1
            if "a_hit" in r:
                agg["a_races"] += 1; agg["a_hits"] += int(r["a_hit"]); agg["a_invest"] += r["a_invest"]; agg["a_return"] += r["a_return"]
            if "k_hit" in r:
                agg["k_races"] += 1; agg["k_hits"] += int(r["k_hit"]); agg["k_invest"] += r["k_invest"]; agg["k_return"] += r["k_return"]
            if "h_hit" in r:
                agg["h_races"] += 1; agg["h_hits"] += int(r["h_hit"]); agg["h_invest"] += r["h_invest"]; agg["h_return"] += r["h_return"]
            if "t_hit" in r:
                agg["t_races"] += 1; agg["t_hits"] += int(r["t_hit"]); agg["t_invest"] += r["t_invest"]; agg["t_return"] += r["t_return"]
            if "r_hit" in r:
                agg["r_races"] += 1; agg["r_hits"] += int(r["r_hit"]); agg["r_invest"] += r["r_invest"]; agg["r_return"] += r["r_return"]
                if r.get("r_conf"):
                    agg["rc_races"] += 1; agg["rc_hits"] += int(r["r_hit"]); agg["rc_invest"] += r["r_invest"]; agg["rc_return"] += r["r_return"]
            if "s_hit" in r:
                agg["s_boats"] += r["s_invest"] // 100
                agg["s_hits"] += int(r["s_hit"])
                agg["s_invest"] += r["s_invest"]
                agg["s_return"] += r["s_return"]
            if "value_hit" in r:
                agg["v_races"] += 1
                agg["v_hits"] += int(r["value_hit"])
                agg["v_invest"] += r["v_invest"]
                agg["v_return"] += r["v_return"]
                if r["value_hit"]:
                    agg["v_best"].append({"venue": r["venue"], "rno": r["rno"], "combo": r["result"]["trifecta"],
                                          "payout": r["result"]["trifecta_payout"], "jcd": r["jcd"]})
            agg["races"] += 1
            agg["hits"] += int(r["hit"])
            agg["invest"] += r["invest"]
            agg["return"] += r["return"]
            agg["hits_main"] += int(r["hit_main"])
            agg["invest_main"] += r["invest_main"]
            agg["return_main"] += r["return_main"]
            if r["hit"]:
                agg["best"].append({"venue": r["venue"], "rno": r["rno"], "combo": r["result"]["trifecta"],
                                    "payout": r["result"]["trifecta_payout"], "jcd": r["jcd"]})
        agg["best"] = sorted(agg["best"], key=lambda x: -(x["payout"] or 0))[:5]
        agg["v_best"] = sorted(agg["v_best"], key=lambda x: -(x["payout"] or 0))[:5]
        hist[d] = agg
    _save(DATA / "history.json", hist)

    def total(keys):
        t = {"races": 0, "hits": 0, "invest": 0, "return": 0, "hits_main": 0, "invest_main": 0, "return_main": 0,
             "v_checked": 0, "v_races": 0, "v_hits": 0, "v_invest": 0, "v_return": 0,
             "s_boats": 0, "s_hits": 0, "s_invest": 0, "s_return": 0,
             "r_races": 0, "r_hits": 0, "r_invest": 0, "r_return": 0, "rc_races": 0, "rc_hits": 0, "rc_invest": 0, "rc_return": 0, "gachi": 0,
               "a_races": 0, "a_hits": 0, "a_invest": 0, "a_return": 0,
               "t_races": 0, "t_hits": 0, "t_invest": 0, "t_return": 0,
               "h_races": 0, "h_hits": 0, "h_invest": 0, "h_return": 0,
               "k_races": 0, "k_hits": 0, "k_invest": 0, "k_return": 0}
        for k in keys:
            for f in t:
                t[f] += hist[k].get(f, 0)
        return t

    keys = sorted(hist)
    stats = {
        "all": total(keys),
        "last7": total(keys[-7:]),
        "last30": total(keys[-30:]),
        "days": [{"date": k, **{f: hist[k].get(f, 0) for f in ("races", "hits", "invest", "return", "v_races", "v_invest", "v_return")}} for k in keys[-30:]],
        "v_best": sorted([dict(b, date=k) for k in keys[-30:] for b in hist[k].get("v_best", [])], key=lambda x: -(x["payout"] or 0))[:10],
        "best": sorted([dict(b, date=k) for k in keys[-30:] for b in hist[k]["best"]], key=lambda x: -(x["payout"] or 0))[:10],
    }
    _save(DATA / "stats.json", stats)


LATE_DAYS = 3  # premium_motor が結果を待つ幅（前日〜3日前）と同じ


def late_results(f: Fetcher, today: str, now: datetime) -> int:
    """前日〜3日前で、締切を過ぎたのに結果がないレースの結果を取り直す（取り方はふだんと同じ process_race）。
    若松のミッドナイト（12R 締切 22:50）は結果が23時すぎに出る。その日の更新は 22:57 が最後で、
    0時台の実行は翌日のレースに切り替わるため、これが無いと結果が入らないまま残る。
    するとプレミアム評価の夜間集計が「結果がそろわない」で止まり、会員ページに
    「評価データの更新が遅れています」と出る（2026-12-21〜23 の若松12R）。"""
    done = 0
    for back in range(1, LATE_DAYS + 1):
        date = (datetime.strptime(today, "%Y%m%d") - timedelta(days=back)).strftime("%Y%m%d")
        idx = _load(DATA / "day-index" / f"{date}.json")
        held = None if not idx else {v["jcd"]: v for v in idx.get("venues", []) if not v.get("cancelled")}
        for path in sorted((DATA / "races" / date).glob("*.json")):
            if f.exhausted:
                return done
            m = re.fullmatch(r"(0[1-9]|1[0-9]|2[0-4])(0[1-9]|1[0-2])", path.stem)
            if not m or (held is not None and m[1] not in held):
                continue
            race = _load(path) or {}
            outcome = race.get("result") or {}
            if not race.get("deadline") or outcome.get("cancelled"):
                continue
            if outcome.get("finished") and not start_refill_due(race):
                continue
            if not outcome.get("finished") and race.get("result_tries", 0) >= LATE_MAX_TRIES:
                continue
            jcd, rno = m[1], int(m[2])
            name = (held or {}).get(jcd, {}).get("name") or race.get("venue", "")
            try:
                process_race(f, date, {"jcd": jcd, "name": name}, {"rno": rno, "deadline": race["deadline"]}, now)
                done += 1
            except Exception:
                if not f.exhausted:
                    traceback.print_exc()
    return done


def prune(today: str):
    from .race_days import retain_completed
    retain_completed(DATA, today, KEEP_DAYS)
    base = DATA / "races"
    if not base.exists():
        return
    limit = (datetime.strptime(today, "%Y%m%d") - timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    for p in base.iterdir():
        if (p.is_dir() and not p.is_symlink() and len(p.name) == 8 and p.name.isdigit()
                and p.name < limit and p.resolve().parent == base.resolve()):
            shutil.rmtree(p)


def read_status(f, date: str, idx: dict):
    """公式トップ（1回）→ 各場の状態（race_status.parse_index_status）。読めなかったら None"""
    from . import race_status
    if not idx or idx.get("date") != date or getattr(f, "exhausted", False):
        return None
    try:
        statuses = race_status.parse_index_status(f.index(date))
        STATUS_OK.append(True)
        return statuses
    except Exception:
        STATUS_OK.append(False)
        traceback.print_exc()
        return None


def refresh_status(f, date: str, idx: dict, now: datetime, statuses: dict | None = None) -> list:
    """公式トップ（1回）で各場の状態と次のレースの締切を読み、直前情報の締切の表と合わせて、遅れ・中止を index とレースに入れる。
    読めなかったときは中止の状態をそのまま残す（締切の遅れは直前情報の表だけで当てる）。変えた (場, R) を返す。
    statuses：先に読んだ公式トップ（速い経路の周の最初に読む。main の説明）。無ければここで読む"""
    from . import race_status
    if statuses is None:
        statuses = read_status(f, date, idx)
    try:
        changed = race_status.apply(idx, DATA / "races" / date, statuses, now)
    except Exception:
        traceback.print_exc()
        return []
    for jcd, rno in changed:
        v = next(x for x in idx["venues"] if x["jcd"] == jcd)
        r = next(x for x in v["races"] if x["rno"] == rno)
        print(f"status {jcd}-{rno}: deadline {r['deadline']}" + (f" (sched {r['sched']})" if r.get("sched") else "")
              + (f" {r['cancelled']}" if r.get("cancelled") else ""), flush=True)
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", help="JST 時刻 (例 2026-09-25T15:30)")
    ap.add_argument("--max-requests", type=int, default=400)
    ap.add_argument("--phase", choices=("all", "near", "rest", "fast"), default="all",
                    help="near：締切が近いレースだけ先に取る／rest：残り（near の分は取り直さない）／all：全部を1回で／"
                         "fast：速い経路の1周（全部を1回でと同じ順＝締切が近い順。--budget 秒で打ち切り、残りは次の周）")
    ap.add_argument("--budget", type=float, default=None, help="取得の時間の上限（秒）。省略時は FETCH_BUDGET（270秒）")
    a = ap.parse_args(argv)
    _REFILL["n"] = 0     # 着順・スタートの読み直しの上限は、1回の取得ごと（START_REFILL_PER_RUN）
    now = datetime.fromisoformat(a.now).replace(tzinfo=JST) if a.now else datetime.now(JST)
    date = now.strftime("%Y%m%d")
    started = time.time()
    f = Fetcher(max_requests=a.max_requests)
    if a.budget is not None and hasattr(f, "budget"):
        f.budget = a.budget

    idx = _load(DATA / "index.json")
    if a.phase == "near":
        return main_near(f, idx, date, now, started)
    # rest：同じ回の near の分を引き継ぐ（取ったレースは飛ばす。回数と時間の上限は2回の合計で守る）
    done = set()
    inherited = 0
    if a.phase == "rest":
        state = _load(PHASE_STATE) or {}
        try:
            fresh = state.get("date") == date and 0 <= (now - datetime.fromisoformat(state["now"])).total_seconds() <= 15 * 60
        except (KeyError, TypeError, ValueError):
            fresh = False
        if fresh:
            done = set(state.get("done") or [])
            if hasattr(f, "count"):
                f.count = max(getattr(f, "count", 0), int(state.get("count") or 0))
                inherited = f.count
            if hasattr(f, "budget"):
                f.budget = max(30.0, f.budget - float(state.get("elapsed") or 0))
        try:
            PHASE_STATE.unlink()
        except OSError:
            pass
    if not idx or idx.get("date") != date:
        # 日付が変わったら（深夜0時台の実行）その日のレースに切り替え、出走表を一斉に取り込む。
        # 22時〜0時は前日のまま（当日の結果ページがそのまま見られる）
        new = init_day(f, date)
        if not any(v["races"] for v in new["venues"]):
            # 翌日の出走表がまだ出ていない／取得失敗：前日のページをそのまま残して次回に再挑戦
            print(f"{date}: race list not published yet; keep {idx.get('date') if idx else '-'}", flush=True)
            return 0
        idx = new
    else:
        # 深夜の一斉切替で締切時刻を取り損ねた場を補完
        for v in idx["venues"]:
            if not v["races"] and not v.get("cancelled") and not f.exhausted:
                try:
                    dl = parse.parse_deadlines(f.racelist(v["jcd"], 1, date))
                    v["races"] = [{"rno": r, "deadline": t} for r, t in sorted(dl.items())]
                except Exception:
                    traceback.print_exc()

    # 速い経路の周は、取得の時間の上限（--budget）まで読むので、周の終わりには上限を過ぎていて公式トップを読めない。
    # それで天候などの中止・順延が出なかった（2027-01-01 三国「4R以降中止順延」）。周の最初に1回読んでおき、終わりに当てる
    statuses = read_status(f, date, idx) if a.phase == "fast" else None
    # 締切の近い順に処理（リクエスト上限に達しても直近レースを優先）
    jobs = [(v, r) for v in idx["venues"] for r in v["races"] if f'{v["jcd"]}-{r["rno"]}' not in done]
    jobs.sort(key=lambda x: fetch_order(date, x[1]["deadline"], now, a.phase, x[1]))
    summaries = {}
    from . import motor, motor_generation
    from .race_days import save_index
    save_index(DATA, idx)
    seeds = motor_generation.saved_starts(motor.load())
    _save(DATA / motor_generation.FILENAME, motor_generation.live_periods(DATA, date, seeds))

    def one(job):
        v, r = job
        if f.exhausted:
            return
        try:
            race = process_race(f, date, v, r, now, far_refresh=a.phase == "fast")
        except Exception:
            if not f.exhausted:
                traceback.print_exc()
            race = _load(race_path(date, v["jcd"], r["rno"])) or {"rno": r["rno"], "deadline": r["deadline"]}
        summaries[(v["jcd"], r["rno"])] = summarize(race)

    if a.phase == "fast":
        # 締切25〜13分前のレースの3連単オッズを先に読む（MID_ODDS_FROM の説明）。読めなかった分は、ふつうの順番で読む
        mids = mid_odds_jobs(date, idx, now, done)

        def light(job):
            v, r = job
            if f.exhausted:
                return
            try:
                race = _load(race_path(date, v["jcd"], r["rno"])) or {}
                bi = None
                if not (race.get("before") or {}).get("exhibition_done"):
                    bi = parse.parse_beforeinfo(f.beforeinfo(v["jcd"], r["rno"], date))
                # 展示が出ていれば、ふつうの取得と同じ処理（予想の作り直しとオッズまで）。まだならオッズだけ（直前情報は残す）
                process_race(f, date, v, r, now, before_info=bi, far_refresh=True,
                             odds_only=not (bi or {}).get("exhibition_done"))
            except Exception:
                if not f.exhausted:
                    traceback.print_exc()
        with ThreadPoolExecutor(WORKERS) as ex:
            list(ex.map(light, mids))
        if mids:
            print(f"mid odds: {len(mids)} race(s)", flush=True)
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, jobs))
    for v in idx["venues"]:
        v["races"] = [summaries.get((v["jcd"], r["rno"])) or summary_from_file(date, v["jcd"], r) for r in v["races"]]
    refresh_status(f, date, idx, now, statuses)

    idx["updated_at"] = now.strftime("%Y-%m-%dT%H:%M")
    _save(DATA / "index.json", idx)
    # 当日のレースのあとで、前の日に取り損ねた結果（深夜のレースなど）を取り直す
    late = late_results(f, date, now)
    if late:
        print(f"late results: retried {late} race(s) from the previous {LATE_DAYS} days", flush=True)
    periods = motor_generation.live_periods(DATA, date, seeds)
    # 交換から何日も「集計中」のままなら、ログと台帳に残して気づけるようにする
    periods["stuck"] = [{"jcd": j, "why": why} for j, why in motor_generation.stuck(periods, motor.load(), date)]
    for x in periods["stuck"]:
        print(f"WARNING motor stuck {x['jcd']}: {x['why']}", flush=True)
    _save(DATA / motor_generation.FILENAME, periods)
    _copy(Path(__file__).parent / "venues.json", DATA / "venues.json")
    if (Path(__file__).parent / "model_report.json").exists():
        _copy(Path(__file__).parent / "model_report.json", DATA / "model_report.json")
    build_stats()
    from . import arechu_pick
    arechu_pick.update_ledger(DATA, sorted({date, (datetime.strptime(date, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")}))
    prune(date)
    print(f"done: {f.count} requests in {time.time() - getattr(f, 'started', time.time()):.0f}s{' (budget reached; rest next run)' if f.exhausted else ''}", flush=True)
    monitor_record(a.phase, f, inherited)
    if a.phase == "rest":
        # 公開の直前に、展示の表示用の再確認（上限 400 回の内側で、最大 30 回・45 秒）
        allow = min(RECHECK_MAX_REQUESTS, a.max_requests - int(getattr(f, "count", 0)))
        if allow > 0:
            g = Fetcher(max_requests=allow)
            if hasattr(g, "budget"):
                g.budget = RECHECK_BUDGET
            rc = recheck_exhibition(g, date, idx, datetime.now(JST))
            if rc["repredicted"]:
                fresh = {(j, n): s for j, n, s in rc["repredicted"]}
                for v in idx["venues"]:
                    v["races"] = [fresh.get((v["jcd"], r["rno"]), r) for r in v["races"]]
                _save(DATA / "index.json", idx)
            print(f"exhibition recheck: read {rc['read']}, found {rc['found']}, repredicted {len(rc['repredicted'])}", flush=True)
    return 0


def main_near(f, idx, date: str, now: datetime, started: float) -> int:
    """締切が近いレース（締切35分前〜締切30分後）だけを先に処理する。日付の切り替え・集計・片づけは rest に任せる。
    GitHub Actions では、このあとすぐページを作って公開する（publish_early=true のとき）。
    先に公開するのは、変わったレースがあり、かつ rest の取得が多い（すぐには通常の公開が来ない）回だけ。"""
    stamp = now.strftime("%Y-%m-%dT%H:%M")
    processed, changed, rest = [], False, 0
    if idx and idx.get("date") == date:
        jobs = [(v, r) for v in idx["venues"] for r in v["races"] if is_near(date, r["deadline"], now)]
        jobs.sort(key=lambda x: abs((_dl(date, x[1]["deadline"]) - now).total_seconds()))
        summaries = {}

        def one(job):
            v, r = job
            if f.exhausted:
                return
            try:
                race = process_race(f, date, v, r, now)
            except Exception:
                if not f.exhausted:
                    traceback.print_exc()
                return
            summaries[(v["jcd"], r["rno"])] = summarize(race)
            processed.append(f'{v["jcd"]}-{r["rno"]}')

        with ThreadPoolExecutor(WORKERS) as ex:
            list(ex.map(one, jobs))
        # process_race は変わったレースだけ updated_at をこの回の時刻にして保存する
        for k in processed:
            jcd, rno = k.split("-")
            if (_load(race_path(date, jcd, int(rno))) or {}).get("updated_at") == stamp:
                changed = True
                break
        if summaries:
            for v in idx["venues"]:
                v["races"] = [summaries.get((v["jcd"], r["rno"]), r) for r in v["races"]]
        # 天候などの遅れ・中止は、変わったらすぐ出したいので先の公開の対象にする
        if refresh_status(f, date, idx, now):
            changed = True
        if summaries or changed:
            if changed:
                idx["updated_at"] = stamp
            _save(DATA / "index.json", idx)
        if changed:
            rest = rest_estimate(date, idx, now, set(processed))
    publish = changed and rest >= EARLY_PUBLISH_MIN_REST
    elapsed = time.time() - started
    PHASE_STATE.parent.mkdir(parents=True, exist_ok=True)
    PHASE_STATE.write_text(json.dumps({"date": date, "now": now.isoformat(), "done": sorted(processed),
                                       "count": int(getattr(f, "count", 0)), "elapsed": round(elapsed, 1)}), encoding="utf-8")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"near_changed={str(changed).lower()}\npublish_early={str(publish).lower()}\n")
    monitor_record("near", f)
    print(f"near: {len(processed)} race(s), {getattr(f, 'count', 0)} requests in {elapsed:.0f}s, changed={changed}, "
          f"rest estimate {rest} requests, publish_early={publish}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
