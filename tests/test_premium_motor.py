from scraper.premium_motor import profile, rank_field, observations
from datetime import date

def test_standout_needs_repeat_observations_with_multiple_riders():
    base = date(2026, 11, 9)
    rows = [(base.replace(day=3+i), "one", "r1", -.1) for i in range(3)]
    rows += [(base.replace(day=6+i), "two", "r2", -.1) for i in range(3)]
    middle = {str(i): ({"delta":0}, []) for i in range(20)}
    result = rank_field({**middle, "fast":profile(rows, base)}, .03)
    assert result["fast"]["grade"] == "S"
    same = [(day, meet, "r1", delta) for day, meet, _, delta in rows]
    assert rank_field({**middle, "fast":profile(same, base)}, .03)["fast"]["grade"] == "A"
    incidental = [(*row[:2], "r2" if i == 5 else "r1", row[3]) for i, row in enumerate(rows)]
    assert rank_field({**middle, "fast":profile(incidental, base)}, .03)["fast"]["grade"] == "A"
    assert profile(rows[:5], base) is None
    assert rank_field({"fast":profile(rows, base)}, .03) == {}


def test_reject_incomplete_six_boat_measurement():
    boats = [{"frame":i,"motor_no":i,"toban":str(i+1000)} for i in range(1,7)]
    times = [{"frame":i,"exhibit_time":6.7} for i in range(1,6)]
    assert not list(observations({"racelist":{"boats":boats},"before":{"boats":times}}))
    times.append({"frame":6,"exhibit_time":6.58})
    observed = list(observations({"racelist":{"boats":boats},"before":{"boats":times}}))
    assert len(observed) == 6
    assert abs(sum(value for _, _, _, value in observed)) < 1e-10
    assert observed[-1][-1] < 0


def test_daily_publish_rejects_partial_archive(tmp_path):
    import pytest
    from scraper.premium_motor import check_publish_inputs

    cutoff = "20261112"
    folder = tmp_path / cutoff
    folder.mkdir()
    for rno in range(1, 13):
        (folder / f"04{rno:02}.json").touch()
    rows = {(cutoff, "04", rno): {"result": {"finished": True}} for rno in range(1, 3)}
    with pytest.raises(ValueError, match="incomplete official archive.*04"):
        check_publish_inputs(rows, cutoff, date(2026, 11, 13), tmp_path)
    rows.update({(cutoff, "04", rno): {"result": {"finished": True}} for rno in range(3, 12)})
    rows[cutoff, "04", 12] = {"result": {"cancelled": True}}
    check_publish_inputs(rows, cutoff, date(2026, 11, 13), tmp_path)
    with pytest.raises(ValueError, match="stale"):
        check_publish_inputs(rows, cutoff, date(2026, 11, 16), tmp_path)


def test_daily_publish_accepts_races_that_can_never_finish(tmp_path):
    """3連単不成立・直前情報なし・結果の取得をあきらめたレースで、毎晩止まらないこと。"""
    import json
    import pytest
    from scraper.premium_motor import check_publish_inputs

    cutoff = "20261112"
    folder = tmp_path / cutoff
    folder.mkdir()
    rows = {(cutoff, "04", rno): {"result": {"finished": True}} for rno in range(1, 9)}
    raw = {
        9: {"result": {"finished": False, "trifecta": None, "order": [6, 4], "refunded": [1, 2, 3, 5]}},  # 集団フライング
        10: {"result": {"finished": True}, "before": None},      # 直前情報が取れず保存先に無い
        11: {"result": {"finished": False, "order": [], "refunded": []}, "result_tries": 12},  # 取得をあきらめた
        12: {"result": {"finished": False, "order": [], "refunded": []}, "result_tries": 3},   # まだ取得中
    }
    for rno in range(1, 13):
        (folder / f"04{rno:02}.json").write_text(json.dumps(raw.get(rno, {})), encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete official archive.*04"):
        check_publish_inputs(rows, cutoff, date(2026, 11, 13), tmp_path)
    raw[12]["result_tries"] = 12
    (folder / "0412.json").write_text(json.dumps(raw[12]), encoding="utf-8")
    check_publish_inputs(rows, cutoff, date(2026, 11, 13), tmp_path)


def test_publish_retries_transient_errors_and_rejects_redirects():
    import io
    import pytest
    from urllib.error import HTTPError
    from scraper.premium_motor import publish_snapshot

    failures = iter([503, 429, None])
    sleeps = []
    def opener(req, timeout):
        status = next(failures)
        if status:
            raise HTTPError(req.full_url, status, "simulated", {}, None)
        return io.BytesIO(b'{"stored":true}')

    url = "https://example.supabase.co/functions/v1/premium"
    publish_snapshot("{}", url, "a" * 64, opener, sleeps.append)
    assert sleeps == [1, 2]
    def redirect(req, timeout):
        raise HTTPError(req.full_url, 307, "redirect", {}, None)
    with pytest.raises(RuntimeError, match="HTTP 307"):
        publish_snapshot("{}", url, "a" * 64, redirect)
    def rejected(req, timeout):
        raise HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b'{"error":"invalid snapshot"}'))
    with pytest.raises(RuntimeError, match=r"HTTP 400: invalid snapshot\).*supabase-deploy"):
        publish_snapshot("{}", url, "a" * 64, rejected)
    with pytest.raises(ValueError, match="invalid premium function URL"):
        publish_snapshot("{}", "https://elsewhere.example/a.supabase.co/functions/v1/premium", "a" * 64, opener)


def test_pairing_requires_same_meeting_and_multiple_dates(monkeypatch):
    from scraper import premium_motor

    def observations(race, venue):
        for motor in range(1, 13):
            yield "turn", str(motor), "1234", -motor / 100
            yield "overall", str(motor), "1234", -motor / 100

    monkeypatch.setattr(premium_motor, "observations", observations)
    one_day = [("20261111", "Test", {})] * 3
    assert premium_motor.pairing_ratings([one_day], "04") == {}
    two_days = one_day[:2] + [("20261112", "Test", {})]
    ratings = premium_motor.pairing_ratings([two_days], "04")
    top = ratings["12"]["1234"]["turn"]
    assert top["grade"] == "A"
    assert top["runs"] == 3 and top["through"] == "20261112"
    assert top["title"] == "Test"
    assert ratings["12"]["1234"]["overall"]["grade"] == "A"
    assert premium_motor.pairing_ratings([two_days], "22")["12"]["1234"]["overall"]["grade"] == "A"
    grades = {r["1234"]["turn"]["grade"] for r in premium_motor.pairing_ratings([two_days], "09").values()}
    assert grades == {"A", "B", "D"}
    # 次の節：前節の値を引き継ぎ、今節の1走ぶんを混ぜる（1走から出す）
    next_meeting = [("20261114", "Test", {})]
    carried = premium_motor.pairing_ratings([two_days, next_meeting], "04")["12"]["1234"]["turn"]
    assert carried["runs"] == 1 and carried["start"] == "20261114" and carried["through"] == "20261114"
    assert carried["carried"] == {"start": "20261111", "title": "Test", "delta": -0.12}
    assert carried["grade"] == "A"


def test_pairing_carries_the_last_meeting_and_this_meeting_takes_over(monkeypatch):
    from scraper import premium_motor

    # 前節：号機1は速い（いちばん良い）。今節：号機1は遅い（-0.00）。ほかの11機は前節と同じ
    def observations(race, venue):
        for motor in range(1, 13):
            if race.get("now") and motor == 1:
                value = .05
            elif race.get("now") and motor == 2:
                continue   # 号機2は今節まだ走っていない
            else:
                value = -.10 if motor == 1 else -motor / 1000
            yield "turn", str(motor), "9999" if race.get("now") else "1234", value
            yield "overall", str(motor), "9999" if race.get("now") else "1234", value

    monkeypatch.setattr(premium_motor, "observations", observations)
    last = [("20261101", "Last", {}), ("20261101", "Last", {}), ("20261102", "Last", {})]
    now = lambda runs: [("20261105", "Now", {"now": True})] * min(runs, 1) + [("20261106", "Now", {"now": True})] * max(runs - 1, 0)

    start = premium_motor.pairing_ratings([last], "04")["1"]["1234"]["turn"]
    assert start["grade"] == "A" and "carried" not in start
    # 今節まだ走っていない号機は、前節の最終値のまま（乗り手が変わっても）
    assert premium_motor.pairing_ratings([last, now(2)], "04")["2"]["1234"]["turn"]["start"] == "20261101"

    shares = []
    for runs in (1, 2, 4, 10):
        score = premium_motor.pairing_ratings([last, now(runs)], "04")["1"]["9999"]["turn"]
        assert score["carried"]["start"] == "20261101" and score["runs"] == runs
        shares.append((score["delta"] - -.10) / (.05 - -.10))   # 今節分の比重
    assert shares == sorted(shares) and shares[0] < .5 and shares[-1] > .8
    late = premium_motor.pairing_ratings([last, now(10)], "04")["1"]["9999"]
    assert late["turn"]["grade"] == "D" and late["overall"]["grade"] == "D"   # 節の後半はほぼ今節の実測
    assert "S" not in {late["overall"]["grade"]}


def test_pairing_without_any_earlier_meeting_stays_blank_until_three_runs(monkeypatch):
    from scraper import premium_motor

    def observations(race, venue):
        for motor in range(1, 14):
            if motor == 13 and not race.get("new"):
                continue
            yield "turn", str(motor), "1234", -motor / 100

    monkeypatch.setattr(premium_motor, "observations", observations)
    last = [("20261101", "Last", {}), ("20261101", "Last", {}), ("20261102", "Last", {})]
    # 号機13は前節を走っていない：今節2走では空欄のまま（従来どおり3走・2日で出る）
    ratings = premium_motor.pairing_ratings([last, [("20261105", "Now", {"new": True}), ("20261106", "Now", {"new": True})]], "04")
    assert "13" not in ratings
    assert ratings["1"]["1234"]["turn"]["carried"]["start"] == "20261101"

def test_overall_uses_only_three_official_intervals():
    from scraper.premium_motor import observations

    boats = [{"frame": i, "motor_no": i, "toban": str(1000 + i)} for i in range(1, 7)]
    before = [{"frame": i, "exhibit_time": 6 + i / 100} for i in range(1, 7)]
    rows = {str(i): [5 + i / 100, 7 + i / 100] for i in range(1, 7)}
    race = {"racelist": {"boats": boats}, "before": {"boats": before},
            "oriten": {"items": ["まわり足", "直線"], "rows": rows}}
    overall = [v for k, _, _, v in observations(race, "22") if k == "overall"]
    assert overall == sorted(overall) and overall[0] == -.5 and overall[-1] == .5
    assert not any(k == "acceleration" for k, *_ in observations(race, "03"))
    assert any(k == "acceleration" for k, *_ in observations(race, "14"))
    race["oriten"] = {"items": ["まわり足"], "rows": {key: value[:1] for key, value in rows.items()}}
    assert any(k == "overall" for k, *_ in observations(race, "13"))
    assert not any(k == "overall" for k, *_ in observations(race, "22"))
    race["oriten"] = {"items": ["まわり足", "直線"], "rows": rows}
    rows["6"][0] = None
    assert not any(k == "overall" for k, *_ in observations(race, "22"))


def test_daily_publish_rejects_entire_missing_scheduled_venue(tmp_path):
    import json
    import pytest
    from scraper.premium_motor import check_publish_inputs

    cutoff = "20261112"
    races_dir = tmp_path / "races"
    (races_dir / cutoff).mkdir(parents=True)
    index = tmp_path / "day-index"
    index.mkdir()
    (index / f"{cutoff}.json").write_text(json.dumps({"date": cutoff, "venues": [
        {"jcd": "04"}, {"jcd": "07"}, {"jcd": "22", "cancelled": True},
    ]}), encoding="utf-8")
    rows = {}
    for rno in range(1, 13):
        (races_dir / cutoff / f"04{rno:02d}.json").touch()
        rows[cutoff, "04", rno] = {"result": {"finished": True}}
    with pytest.raises(ValueError, match="incomplete official archive.*07"):
        check_publish_inputs(rows, cutoff, date(2026, 11, 13), races_dir)


def test_official_cancellation_is_terminal_but_not_a_timing_sample(tmp_path):
    import json
    from scraper.parse import parse_result
    from scraper.research_snapshot import archive, archived_records

    result = parse_result("<h3>レース中止</h3>")
    assert result["cancelled"] is True and result["finished"] is False
    folder = tmp_path / "site" / "data" / "races" / "20261112"
    folder.mkdir(parents=True)
    (folder / "0401.json").write_text(json.dumps({
        "date": "20261112", "jcd": "04", "rno": 1, "result": result,
    }), encoding="utf-8")
    assert archive(tmp_path, ["20261112"])["added_or_updated"] == 1
    assert archived_records(tmp_path)["20261112", "04", 1]["result"]["cancelled"] is True
    assert archive(tmp_path, ["20261112"])["added_or_updated"] == 0


def test_rider_baseline_weights_recent_terms_and_shrinks_small_samples():
    from scraper.premium_motor import rider_baselines
    profiles = {"terms": {
        "old": {"available_from": "20250501", "players": {"1000": {"n": 100, "dev_sum": 10.0}, "2000": {"n": 2, "dev_sum": -0.2}}},
        "new": {"available_from": "20260501", "players": {"1000": {"n": 100, "dev_sum": -10.0}}},
        "future": {"available_from": "20270101", "players": {"1000": {"n": 1000, "dev_sum": 500.0}}},
    }}
    base = rider_baselines(profiles, "20261112")
    assert base["1000"] < 0                                   # the newer term decides the sign
    assert abs(base["1000"] - (-10 + .5 * 10) / (150 + 8)) < 1e-12
    assert abs(base["2000"]) < .03                            # two runs barely move the value
    assert "1000" in rider_baselines(profiles, "20250601") and rider_baselines(profiles, "20250601")["1000"] > 0


def test_adjusted_rating_removes_the_rider_from_the_motor(monkeypatch):
    from scraper import premium_motor
    riders = {m: [f"{1000 + m}", f"{2000 + m}", f"{3000 + m}"] for m in range(1, 13)}
    quick = {riders[1][0], riders[1][1], riders[1][2]}       # motor 1 always gets riders who are .10s quick
    def observations(race, venue=None):
        for motor in range(1, 13):
            rider = riders[motor][race["meet"]]
            true_motor = -.04 if motor == 2 else 0.0          # motor 2 is the genuinely quick one
            yield "exhibition", str(motor), rider, true_motor + (-.10 if rider in quick else 0.0)
    monkeypatch.setattr(premium_motor, "observations", observations)
    records = {}
    for meet, start in enumerate((20261012, 20261020, 20261028)):
        for offset in range(3):
            d = str(start + offset)
            records[d, "04", 1] = {"racelist": {"title": f"meet{meet}"}, "meet": meet}
    history = {"04": {"1": {"history_boundary": "20260618"}}}
    profiles = {"terms": {"t": {"available_from": "20260501", "players": {r: {"n": 400, "dev_sum": -40.0} for r in quick}}}}
    plain = premium_motor.build(records, history, "20261105")["venues"]["04"]["motors"]
    assert "adjusted" not in plain["1"] and plain["1"]["exhibition"]["grade"] in "SA"
    out = premium_motor.build(records, history, "20261105", rider_profiles=profiles)["venues"]["04"]["motors"]
    assert out["2"]["adjusted"]["grade"] in "SA" and out["2"]["adjusted"]["riders"] == 3
    assert abs(out["1"]["adjusted"]["delta"]) < .01           # the quick riders no longer flatter motor 1
    assert plain["1"]["exhibition"]["delta"] < -.09
    assert out["1"]["adjusted"]["delta"] > out["2"]["adjusted"]["delta"]
    # the member 展示 rating now carries the deduction too
    assert out["1"]["exhibition"]["delta"] > plain["1"]["exhibition"]["delta"] + .09
    assert abs(out["1"]["exhibition"]["rider_deduction"] - 40 / 408) < .001   # shrunk toward 0 by 8 runs


def test_rider_deduction_takes_off_quick_riders_and_never_credits_slow_ones(monkeypatch):
    from scraper import premium_motor
    riders = {m: [f"{1000 + m}", f"{2000 + m}", f"{3000 + m}"] for m in range(1, 13)}
    quick = set(riders[1])                 # motor 1: riders usually .10 s quick
    slow = set(riders[3])                  # motor 3: riders usually .10 s slow
    def observations(race, venue=None):
        for motor in range(1, 13):
            rider = riders[motor][race["meet"]]
            yield "exhibition", str(motor), rider, -.10 if rider in quick else .10 if rider in slow else 0.0
            yield "straight", str(motor), rider, -.10 if rider in quick else 0.0
    monkeypatch.setattr(premium_motor, "observations", observations)
    records = {}
    for meet, start in enumerate((20261012, 20261020, 20261028)):
        for offset in range(3):
            records[str(start + offset), "04", 1] = {"racelist": {"title": f"meet{meet}"}, "meet": meet}
    history = {"04": {"1": {"history_boundary": "20260618"}}}
    players = {**{r: {"n": 400, "dev_sum": -40.0} for r in quick}, **{r: {"n": 400, "dev_sum": 40.0} for r in slow}}
    profiles = {"terms": {"t": {"available_from": "20260501", "players": players}}}
    plain = premium_motor.build(records, history, "20261105", rider_deduction_profiles={})["venues"]["04"]["motors"]
    out = premium_motor.build(records, history, "20261105", rider_deduction_profiles=profiles)["venues"]["04"]["motors"]
    assert "rider_deduction" not in plain["1"]["exhibition"]
    assert abs(out["1"]["exhibition"]["delta"]) < .01 and out["1"]["exhibition"]["rider_deduction"] > .09
    assert out["3"]["exhibition"]["delta"] == plain["3"]["exhibition"]["delta"] > .09   # no credit for slow riders
    assert out["3"]["exhibition"]["rider_deduction"] == 0
    # 直線 uses the riders' runs on OTHER motors; these riders never rode another one
    assert out["1"]["straight"]["delta"] == plain["1"]["straight"]["delta"]
    assert out["1"]["straight"]["rider_deduction"] == 0


def test_item_baseline_uses_only_other_motors_and_never_credits():
    from scraper.premium_motor import ItemBaselines
    def race(motors_riders, values):
        boats = [{"frame": i + 1, "motor_no": m, "toban": r} for i, (m, r) in enumerate(motors_riders)]
        before = [{"frame": i, "exhibit_time": 6.7} for i in range(1, 7)]
        rows = {str(i + 1): [v] for i, v in enumerate(values)}
        return {"racelist": {"boats": boats}, "before": {"boats": before},
                "oriten": {"items": ["まわり足"], "rows": rows}}
    quick, slow = "1111", "2222"
    others = ["3333", "4444", "5555", "6666"]
    records = {}
    for k in range(16):    # quick rider: 0.12 s faster than the race on motor 1+k; slow rider 0.12 s slower
        records["20261101", "05", k + 1] = race([(k + 1, quick), (50 + k, slow)] + [(80 + i + k, r) for i, r in enumerate(others)],
                                                [5.38, 5.62, 5.5, 5.5, 5.5, 5.5])
    b = ItemBaselines(records, "20261105")
    cut = b.deduction("turn", quick, "05", "1")
    assert abs(cut - .12 * 15 / 23) < .002          # 15 runs on other motors, shrunk by 8
    assert b.deduction("turn", slow, "05", "50") == 0  # deduction only
    assert b.deduction("turn", quick, "05", "99") > cut  # all 16 runs are on other motors
    assert ItemBaselines(records, "20261031").deduction("turn", quick, "05", "1") == 0   # nothing after the cutoff


def test_lap_minus_turn_stands_in_for_straight_only_where_straight_is_not_published():
    from scraper.premium_motor import observations

    boats = [{"frame": i, "motor_no": i, "toban": str(1000 + i)} for i in range(1, 7)]
    before = [{"frame": i, "exhibit_time": 6.7} for i in range(1, 7)]
    # 一周 and まわり足: boat 1 loses 0.10 s outside the turn, boat 6 gains 0.10 s
    rows = {str(i): [37.0 + {1: .1, 6: -.1}.get(i, 0), 5.5] for i in range(1, 7)}
    race = {"racelist": {"boats": boats}, "before": {"boats": before},
            "oriten": {"items": ["一周", "まわり足"], "rows": rows}}
    straight = {m: round(v, 4) for k, m, _, v in observations(race, "12") if k == "straight"}
    assert straight["1"] == .1 and straight["6"] == -.1
    assert not any(k == "straight" for k, *_ in observations(race, "03"))
    assert not any(k == "straight" for k, *_ in observations(race, "04"))
    # A venue that publishes 直線 keeps the official value
    race["oriten"] = {"items": ["一周", "まわり足", "直線"], "rows": {k: v + [7.0] for k, v in rows.items()}}
    assert all(v == 0 for k, _, _, v in observations(race, "12") if k == "straight")


def test_mikuni_exit_side_straight_gives_acceleration():
    from scraper.premium_motor import observations

    boats = [{"frame": i, "motor_no": i, "toban": str(1000 + i)} for i in range(1, 7)]
    before = [{"frame": i, "exhibit_time": 6 + i / 100} for i in range(1, 7)]
    rows = {str(i): [5 + i / 100, 7 + i / 100] for i in range(1, 7)}
    race = {"racelist": {"boats": boats}, "before": {"boats": before},
            "oriten": {"items": ["まわり足", "直線"], "rows": rows}}
    assert any(k == "acceleration" for k, *_ in observations(race, "10"))
    assert not any(k == "acceleration" for k, *_ in observations(race, "11"))


# The replay fill is off at every venue (audit 2027-01-02). The mechanism tests below switch it on
# for the venues they use, so the fill still works the day a venue passes its check.
PASSED_BEFORE_AUDIT = frozenset({"02", "03", "04", "05", "06", "08", "09", "10", "11", "12", "13", "16", "17", "18", "22", "23"})


def test_edogawa_video_fills_straight_turn_and_overall_only_there(tmp_path, monkeypatch):
    import json
    from scraper import premium_motor
    from scraper.premium_motor import attach_video, load_video, observations
    monkeypatch.setattr(premium_motor, "VIDEO_VENUES", PASSED_BEFORE_AUDIT)

    boats = [{"frame": i, "motor_no": i, "toban": str(1000 + i)} for i in range(1, 7)]
    before = [{"frame": i, "exhibit_time": 6.7 + i / 100} for i in range(1, 7)]
    rows = [{"source": "video", "date": "20261114", "venue": v, "race": 6, "boat": b, "metric": m,
             "seconds": s + b / 10} for v in ("03", "01") for m, s in (("straight", 5.0), ("turn", 2.0))
            for b in (1, 2, 4, 6)]
    rows.append({"source": "video", "date": "20261114", "venue": "03", "race": 6, "boat": 3,
                 "metric": "turn", "seconds": 2.3})
    (tmp_path / "20261114-03.json").write_text(json.dumps({"rows": rows}))
    video = load_video(tmp_path)
    assert ("20261114", "01", 6) not in video          # 01 桐生はプロファイル不合格
    records = attach_video({("20261114", "03", 6): {"racelist": {"boats": boats},
                                                    "before": {"boats": before}}}, video)
    race = records["20261114", "03", 6]
    obs = {(k, m): v for k, m, _, v in observations(race, "03")}
    # straight: 4 boats measured, against their own mean (5.325)
    assert round(obs["straight", "1"], 4) == -.225 and ("straight", "3") not in obs
    # turn: 5 boats measured
    assert ("turn", "3") in obs and ("turn", "5") not in obs
    # overall only for boats with exhibition, straight and turn
    assert {m for k, m in obs if k == "overall"} == {"1", "2", "4", "6"}
    # a venue that is not in VIDEO_VENUES ignores the measurement
    assert not any(k in ("straight", "turn") for k, *_ in observations(race, "01"))


def test_video_is_off_at_every_venue_until_a_venue_passes_an_accuracy_check(tmp_path):
    # 監査 2027-01-02：プロファイルの合格は「測れた数」だけで、精度は見ていなかった。公式の直線との並び順の
    # 一致は 47〜58%（でたらめ 50%）、展示に足すと着順との関係が下がった。会員ページにも印が出ない。
    import json
    from scraper.premium_motor import VIDEO_VENUES, load_video, observations, video_keys
    assert VIDEO_VENUES == frozenset()
    rows = [{"source": "video", "date": "20261114", "venue": "03", "race": 6, "boat": b, "metric": "straight",
             "seconds": 5.0 + b / 10} for b in range(1, 7)]
    (tmp_path / "20261114-03.json").write_text(json.dumps({"rows": rows}))
    assert not load_video(tmp_path)
    boats = [{"frame": i, "motor_no": i, "toban": str(1000 + i)} for i in range(1, 7)]
    before = [{"frame": i, "exhibit_time": 6.7 + i / 100} for i in range(1, 7)]
    race = {"racelist": {"boats": boats}, "before": {"boats": before},
            "video": {"straight": {b: 5.0 + b / 10 for b in range(1, 7)}}}
    assert video_keys(race, "03") == set()
    assert {k for k, *_ in observations(race, "03")} == {"exhibition"}


def test_replay_never_doubles_the_lap_minus_turn_straight(monkeypatch):
    # 住之江・尼崎・徳山：一周−まわり足 がある レースで、映像の直線・総合を重ねて2回数えない
    from collections import Counter
    from scraper import premium_motor
    monkeypatch.setattr(premium_motor, "VIDEO_VENUES", PASSED_BEFORE_AUDIT)
    boats = [{"frame": i, "motor_no": i, "toban": str(1000 + i)} for i in range(1, 7)]
    before = [{"frame": i, "exhibit_time": 6.7 + i / 100} for i in range(1, 7)]
    official = {"items": ["一周", "まわり足"], "rows": {str(i): [37.0 + i / 10, 5.5 + i / 50] for i in range(1, 7)}}
    race = {"racelist": {"boats": boats}, "before": {"boats": before}, "oriten": official,
            "video": {"straight": {b: 5.0 + (7 - b) / 100 for b in range(1, 7)}}}
    for venue in ("12", "13", "18"):
        counts = Counter((k, m) for k, m, _, _ in premium_motor.observations(race, venue))
        assert max(counts.values()) == 1
        assert counts["straight", "1"] == 1 and counts["overall", "1"] == 1
        assert premium_motor.video_keys(race, venue) == set()


def test_video_fills_only_missing_items_and_only_those_carry_the_video_label(monkeypatch):
    from scraper import premium_motor
    from scraper.premium_motor import observations, video_keys
    monkeypatch.setattr(premium_motor, "VIDEO_VENUES", PASSED_BEFORE_AUDIT)
    boats = [{"frame": i, "motor_no": i, "toban": str(1000 + i)} for i in range(1, 7)]
    before = [{"frame": i, "exhibit_time": 6.7 + i / 100} for i in range(1, 7)]
    video = {"straight": {b: 5.0 + b / 10 for b in range(1, 7)}, "turn": {b: 2.0 + b / 10 for b in range(1, 7)}}
    official = {"items": ["一周", "まわり足", "直線"], "rows": {str(i): [37.0, 5.5 + i / 50, 7.0 + i / 50] for i in range(1, 7)}}
    with_official = {"racelist": {"boats": boats}, "before": {"boats": before}, "oriten": official, "video": video}
    # 11 (びわこ) publishes まわり足 and 直線: the official times are used, the video is not
    obs = {(k, m): v for k, m, _, v in observations(with_official, "11")}
    assert round(obs["straight", "1"], 4) == round(7.02 - sum(7.0 + i / 50 for i in range(1, 7)) / 6, 4)
    assert video_keys(with_official, "11") == set()
    # the same race without the official sheet: the video fills, and exactly those values are marked
    no_official = {k: v for k, v in with_official.items() if k != "oriten"}
    marked = video_keys(no_official, "11")
    assert {k for k, _, _ in marked} == {"straight", "turn", "overall"} and len(marked) == 18


def test_premium_function_is_deployed_when_it_changes_on_main():
    # PR #115 で関数の検証を変えたのに本番へ入れておらず、夜間の反映が HTTP 400 で止まった
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / ".github/workflows/supabase-deploy.yml").read_text(encoding="utf-8")
    on = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "  push:\n    branches: [main]\n    paths:\n" in on
    assert '"supabase/functions/premium/**"' in on and "  workflow_dispatch:" in on
    assert "node tests/test_premium_api.cjs" in text
