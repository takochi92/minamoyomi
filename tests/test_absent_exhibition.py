"""欠場の艇がいるレース（2026-12-31）：欠場の艇は展示を走らないので、走る艇に展示タイムがそろえば「展示済み」「直前予想」にする。
今までは6艇そろわないと「事前」のままで、締切まで直前予想にならなかった（12/16〜12/30 の24レース。12/30 桐生9R・12R）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from scraper import parse, predict as P  # noqa: E402

ROW = '<tbody class="is-fs12 ">'


def before_html(absent=5, mark=True, st_row=False):
    """公式の直前情報：欠場の艇は展示タイムが空。mark=True なら行に is-miss（公式の欠場の印）。st_row=False ならスタート展示にもいない"""
    rows = fx.beforeinfo_html().split(ROW)   # rows[f] が f号艇の行
    rows[absent] = rows[absent].replace(f'<td rowspan="4">{fx.REAL_EX[absent][0]}</td>', '<td rowspan="4">&nbsp;</td>', 1)
    html = ROW.join(rows[:absent]) + (ROW.replace('class="', 'class="is-miss ') if mark else ROW) + ROW.join(rows[absent:])
    if not st_row:
        html = html.replace(fx.ST_ROW.format(f=absent, st=dict(fx.REAL_ST)[absent]), '')
    return html


def racelist(absent=5):
    boats = parse.parse_racelist(fx.racelist_html())["boats"]
    return {"boats": [dict(b, absent=True) if b["frame"] == absent else b for b in boats]}


def test_exhibition_is_done_when_the_racing_boats_have_times():
    bi = parse.parse_beforeinfo(before_html())
    b5 = next(b for b in bi["boats"] if b["frame"] == 5)
    assert b5["absent"] and b5["exhibit_time"] is None
    assert bi["exhibition_done"]
    # 公式の欠場の印がなく、展示タイムがないだけ → まだ展示の途中（推測で欠場にしない）
    assert not parse.parse_beforeinfo(before_html(mark=False))["exhibition_done"]
    # 展示の前（全部空）は、欠場がいても済みにしない
    pre = parse.parse_beforeinfo(fx.beforeinfo_html(exhibited=False).replace(ROW, ROW.replace('class="', 'class="is-miss '), 1))
    assert not pre["exhibition_done"]


def test_prediction_becomes_choku_without_the_absent_boat():
    p = P.predict("01", racelist(), parse.parse_beforeinfo(before_html()))
    assert p["stage"] == "直前"
    rows = {b["frame"]: b for b in p["boats"]}
    assert rows[5]["absent"] and rows[5]["p_win"] == 0 and rows[5]["exhibit_time"] is None and rows[5]["exhibit_rank"] is None
    assert sorted(rows[f]["exhibit_rank"] for f in (1, 2, 3, 4, 6)) == [1, 2, 3, 4, 5]   # 走る5艇の中の順位
    assert rows[2]["exhibit_rank"] == 1                                                  # 6.71 が5艇の中で一番速い（5号艇の 6.66 は欠場で空）
    assert abs(sum(b["p_win"] for b in p["boats"]) - 1) < 0.01
    assert "展示タイム1位は2号艇" in "".join(p["comments"])
    assert "展示前の暫定予想" not in "".join(p["comments"])


def test_prediction_stays_jizen_until_the_racing_boats_have_times():
    # 欠場の印がない艇の展示タイムが空 → 今までどおり「事前」
    p = P.predict("01", {"boats": parse.parse_racelist(fx.racelist_html())["boats"]}, parse.parse_beforeinfo(before_html(mark=False)))
    assert p["stage"] == "事前"
    # 欠場がいても、走る艇の展示タイムがまだ → 「事前」
    pre = parse.parse_beforeinfo(fx.beforeinfo_html(exhibited=False))
    assert P.predict("01", racelist(), pre)["stage"] == "事前"


def test_entry_from_the_start_exhibition_of_the_racing_boats():
    bi = parse.parse_beforeinfo(before_html())
    assert sorted(s["frame"] for s in bi["start_exhibition"]) == [1, 2, 3, 4, 6]
    p = P.predict("01", racelist(), bi)
    course = {b["frame"]: b["course"] for b in p["boats"]}
    st = [s["frame"] for s in bi["start_exhibition"]]                                   # スタート展示の並び（内から）
    assert [course[f] for f in st] == [1, 2, 3, 4, 5] and course[5] == 6                 # 欠場の艇は空いたコース
    # 走る艇の並びが枠どおりでなければ、進入変化として出す（欠場の艇は書かない）
    assert p["entry_changed"] == (st != sorted(st))
    note = next((c for c in p["comments"] if "進入変化" in c), "")
    assert "5号艇" not in note


def test_no_absent_race_is_unchanged():
    p = P.predict("01", {"boats": parse.parse_racelist(fx.racelist_html())["boats"]}, parse.parse_beforeinfo(fx.beforeinfo_html()))
    assert p["stage"] == "直前" and all("absent" not in b for b in p["boats"])
    assert sorted(b["exhibit_rank"] for b in p["boats"]) == [1, 2, 3, 4, 5, 6]
    assert parse.parse_beforeinfo(fx.beforeinfo_html())["exhibition_done"]
