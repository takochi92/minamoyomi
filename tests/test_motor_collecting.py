"""児島 2026-12 の回帰テスト：新モーター2節目で「切り替え確認中」のまま号機一覧・機力が空になった。

新モーター（12/10〜）の2節目（12/18〜）では、2連率0%の号機がふつうに多い（1日72艇中30艇前後）。
以前は「その日の0%が5艇以上」で毎回保留に戻し、集計が止まっていた。
"""
import json

from scraper import motor_generation, sitegen

FLEET, SECOND, TODAY = "20261210", "20261218", "20261222"


def _write(tmp_path, date, label, zero_every=3, venue="16"):
    index = tmp_path / "day-index"
    index.mkdir(exist_ok=True)
    (index / f"{date}.json").write_text(json.dumps({
        "date": date, "venues": [{"jcd": venue, "day": label}]}), encoding="utf-8")
    cards = tmp_path / "races" / date
    cards.mkdir(parents=True, exist_ok=True)
    for rno in range(1, 13):
        boats = [{"motor_no": 10 + 6 * (rno % 6) + i, "motor_2": 0 if (rno + i) % zero_every == 0 else 22.2}
                 for i in range(6)]
        # 1レースだけ5艇が0%（2節目ならありえる）
        if rno == 1:
            for b in boats[:5]:
                b["motor_2"] = 0
        (cards / f"{venue}{rno:02d}.json").write_text(json.dumps({
            "date": date, "jcd": venue, "rno": rno, "racelist": {"boats": boats}}), encoding="utf-8")


def _kojima(tmp_path, monkeypatch, pending=SECOND):
    monkeypatch.setattr(motor_generation, "NOTICES", tmp_path / "notices.json")
    _write(tmp_path, FLEET, "12/10-12/15 初日", zero_every=1)
    for date, label in [(SECOND, "12/18-12/23 初日"), ("20261219", "12/18-12/23 2日目"),
                        ("20261221", "12/18-12/23 4日目"), (TODAY, "12/18-12/23 5日目")]:
        _write(tmp_path, date, label)
    old = {"date": "20261221", "venues": {"16": {"date": FLEET, "source": "zero_rate_inferred"}},
           "pending": {"16": pending} if pending else {}}
    (tmp_path / motor_generation.FILENAME).write_text(json.dumps(old), encoding="utf-8")


def test_second_meeting_of_new_motors_is_not_left_pending(tmp_path, monkeypatch):
    _kojima(tmp_path, monkeypatch)
    ledger = motor_generation.live_periods(tmp_path, TODAY)
    assert ledger["pending"] == {}
    assert ledger["venues"]["16"]["date"] == FLEET
    assert ledger["meetings"]["16"] == {"fleet": FLEET, "starts": [FLEET, SECOND]}
    assert motor_generation.meeting_no(ledger, "16", TODAY) == 2
    assert motor_generation.meeting_no(ledger, "16", "20261212") == 1
    assert motor_generation.collecting_note(ledger, "16", TODAY) == "新モーター切り替え2節目のため、集計中"
    data = {"16": {"15": {"history_boundary": FLEET, "adj": .1, "adj_method": "prior_days_v2", "as_of": "20261221"}}}
    assert motor_generation.for_display(data, ledger)["16"]
    assert motor_generation.stuck(ledger, data, TODAY) == []


def test_young_fleet_card_with_five_zero_rates_keeps_motor_values(tmp_path, monkeypatch):
    _kojima(tmp_path, monkeypatch)
    ledger = motor_generation.live_periods(tmp_path, TODAY)
    data = {"16": {"15": {"history_boundary": FLEET}}}
    five_zero = [{"motor_no": 15 + i, "motor_2": 0 if i < 5 else 20} for i in range(6)]
    assert motor_generation.for_race(data, "16", TODAY, five_zero, ledger) == data["16"]
    # 古いモーター（半年以上）なら、入れ替えの形の番組表は従来どおり前のモーターの値を使わない
    old = {"venues": {"16": {"date": "20251210", "source": "zero_rate_inferred"}}, "pending": {}}
    data_old = {"16": {"15": {"history_boundary": "20251210"}}}
    assert motor_generation.for_race(data_old, "16", TODAY, five_zero, old) == {}


def test_real_reset_on_first_day_is_still_pending_until_confirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(motor_generation, "NOTICES", tmp_path / "notices.json")
    index = tmp_path / "day-index"
    index.mkdir()
    (index / f"{TODAY}.json").write_text(json.dumps({"venues": [{"jcd": "16", "day": "12/22-12/27 初日"}]}))
    cards = tmp_path / "races" / TODAY
    cards.mkdir(parents=True)
    boats = [{"motor_no": 10 + i, "motor_2": 0} for i in range(6)]
    (cards / "1601.json").write_text(json.dumps({"date": TODAY, "jcd": "16", "rno": 1, "racelist": {"boats": boats}}))
    ledger = motor_generation.live_periods(tmp_path, TODAY, {"16": "20251210"})
    assert ledger["pending"] == {"16": TODAY}
    assert motor_generation.collecting_note(ledger, "16", TODAY) == "新モーター切り替え1節目のため、集計中"


def test_old_pending_expires_and_stuck_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(motor_generation, "NOTICES", tmp_path / "notices.json")
    (tmp_path / motor_generation.FILENAME).write_text(json.dumps({
        "date": "20261221", "venues": {"16": {"date": FLEET, "source": "zero_rate_inferred"}},
        "pending": {"16": SECOND}}))
    # 保留の日の番組表がもう残っていなくても、PENDING_DAYS を過ぎた保留は捨てる
    ledger = motor_generation.live_periods(tmp_path, TODAY)
    assert ledger["pending"] == {}
    # 見張り：昔の止まった台帳（保留が4日以上・2節目で一覧が空）を見つける
    stale = {"venues": {"16": {"date": FLEET}}, "pending": {"16": SECOND},
             "meetings": {"16": {"fleet": FLEET, "starts": [FLEET, SECOND]}}}
    reasons = [why for j, why in motor_generation.stuck(stale, {}, TODAY) if j == "16"]
    assert any("確認中" in r for r in reasons) and any("2節目" in r for r in reasons)


def test_motor_page_and_race_evidence_show_wip_line(tmp_path, monkeypatch):
    s = sitegen.Site()
    s.idx = {"date": TODAY, "venues": []}
    s.motor_periods = {"venues": {"16": {"date": FLEET}}, "pending": {"16": SECOND},
                       "meetings": {"16": {"fleet": FLEET, "starts": [FLEET, SECOND]}}}
    s._motor_page("16", sitegen.VENUES["16"], {})
    html = s.files["venue/kojima-motor.html"]
    assert "🚧" in html and "新モーター切り替え2節目のため、集計中" in html
    assert "使用履歴を集計中です" not in html
    s._motor_index({})
    assert "🚧 新モーター2節目・集計中" in s.files["motor.html"]

    monkeypatch.setattr(sitegen, "DATA", tmp_path)
    (tmp_path / motor_generation.FILENAME).write_text(json.dumps(s.motor_periods))
    assert sitegen.Site.motor_wip_text("16", TODAY) == "🚧 新モーター切り替え2節目のため、集計中"
    assert sitegen.Site.motor_wip_text("16", "20261201") == ""
    assert sitegen.Site.motor_wip_text("04", TODAY) == ""


def _rows(n_starts, boundary=FLEET):
    """号機一覧用の最小の行（出走 n_starts 回・全部2着以内）。"""
    races = [{"date": "20261211", "rno": i % 12 + 1, "toban": "4444", "place": 1, "frame": 1, "course": 1} for i in range(n_starts)]
    return {"history_boundary": boundary, "history": [{"from": "20261211", "to": "20261211", "toban": "4444", "races": races}],
            "history_n": n_starts, "history_first": "20261211", "history_last": "20261211", "history_as_of": "20261221",
            "history_stats": {"n": n_starts, "top2": n_starts, "top3": n_starts}}


def _site_with(periods):
    s = sitegen.Site()
    s.idx = {"date": TODAY, "venues": []}
    s.motor_periods = periods
    return s


def test_motor_list_shows_wip_banner_above_cards_with_switch_date():
    """号機一覧（カードあり）でも、切り替え後まもない場は上に🚧の1行と交換推定日を出す。"""
    periods = {"venues": {"16": {"date": FLEET, "source": "zero_rate_inferred"}, "04": {"date": "20260618", "source": "official_confirmed"}},
               "pending": {}, "meetings": {"16": {"fleet": FLEET, "starts": [FLEET, SECOND]}}}
    s = _site_with(periods)
    s._motor_page("16", sitegen.VENUES["16"], {"16": {"35": _rows(5)}})
    html = s.files["venue/kojima-motor.html"]
    assert "🚧</span> 新モーター切り替え2節目のため、集計中（交換推定日 12/10）" in html
    assert html.index("motor-wip") < html.index('class="mt-list"') and 'id="m35"' in html
    # レースページと同じ判定・同じ文言（二重定義しない）
    assert motor_generation.collecting_note(periods, "16", TODAY) in html
    # 切り替えから時間がたった場（台帳の meetings にない）は出さない
    s._motor_page("04", sitegen.VENUES["04"], {"04": {"1": _rows(30, "20260618")}})
    assert "motor-wip" not in s.files["venue/heiwajima-motor.html"]


def test_motor_list_banner_says_official_when_confirmed():
    periods = {"venues": {"16": {"date": FLEET, "source": "official_confirmed", "url": "https://example.com"}},
               "pending": {}, "meetings": {"16": {"fleet": FLEET, "starts": [FLEET]}}}
    s = _site_with(periods)
    assert "（使用開始 12/10・公式確認済み）" in s.motor_wip_banner("16")
    assert s.motor_wip_banner("04") == ""


def test_motor_index_explains_missing_best_instead_of_blank():
    """全場一覧：最高表示（20走以上）が出ない場は空白にせず理由を出す。閾値は20走のまま。"""
    periods = {"venues": {"16": {"date": FLEET}, "04": {"date": "20260618"}, "05": {"date": "20260418"}},
               "pending": {}, "meetings": {"16": {"fleet": FLEET, "starts": [FLEET, SECOND]}}}
    s = _site_with(periods)
    s._motor_index({"16": {"35": _rows(19)}, "04": {"1": _rows(20, "20260618")}, "05": {"2": _rows(3, "20260418")}})
    html = s.files["motor.html"]
    tile = lambda name: html[html.index(f"<b>{name}</b>"):].split("</a>")[0]
    assert "🚧集計中・2節目" in tile("児島") and "号機 " not in tile("児島")
    assert "最高 1号機 100%" in tile("平和島")
    assert "20走以上の号機なし" in tile("多摩川")
    assert "データなし" in tile("桐生")
