"""Resolve the active fleet from official notices and official racecards."""
import json
from functools import lru_cache
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data"
NOTICES = Path(__file__).with_name("motor_renewals.json")
FILENAME = "motor-periods.json"
PENDING_DAYS = 3    # 切り替え確認中がこれより長く続くのは異常（本物の入れ替えは初日の番組表で確定する）
YOUNG_DAYS = 45     # 新モーターの節を数える期間（day-index は約1か月残る）
YOUNG_CARD_DAYS = 180  # 新モーターの最初の半年は、2連率0%の号機が番組表に多くても入れ替えではない
STUCK_MEETINGS = 2  # 新モーター2節目以降でも号機一覧が空なら、集計が止まっている


def _day(s):
    return datetime.strptime(s, "%Y%m%d").date()


def _days(a, b):
    try:
        return (_day(b) - _day(a)).days
    except (TypeError, ValueError):
        return None


def read(path, default):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=4)
def notices(path):
    return read(path, {})


def choose(periods, candidate):
    """Keep the newest fleet, preferring a notice over a matching inference."""
    if not periods:
        return candidate
    if candidate["date"] == periods["date"]:
        return candidate if candidate["source"] == "official_confirmed" else periods
    return max(periods, candidate, key=lambda p: p["date"])


def boundaries(through, inferred=None, published=None):
    result = {venue: {"date": date, "source": "zero_rate_inferred"}
              for venue, date in (inferred or {}).items() if date <= through}
    for venue, value in (published or {}).items():
        if value["date"] <= through:
            result[venue] = choose(result.get(venue), value)
    for venue, value in notices(NOTICES).items():
        if value["date"] <= through:
            result[venue] = choose(result.get(venue), {**value, "source": "official_confirmed"})
    return result


def card_counts(boats):
    # An absent number or rate is not evidence of a reset.
    rates = [b.get("motor_2") for b in boats]
    motors = {b.get("motor_no") for b in boats}
    if (len(boats) != 6 or len(motors) != 6 or any(type(m) is not int or m <= 0 for m in motors)
            or any(type(rate) not in (int, float) or not 0 <= rate <= 100 for rate in rates)):
        return None
    return sum(rate == 0 for rate in rates)


def meeting_start(date, label):
    match = re.search(r"(\d{1,2})/(\d{1,2})\s*[-〜～]\s*(\d{1,2})/(\d{1,2})", label)
    if not match:
        return date
    try:
        current = datetime.strptime(date, "%Y%m%d").date()
        sm, sd, em, ed = map(int, match.groups())
        start = current.replace(month=sm, day=sd)
        if start > current:
            start = start.replace(year=start.year - 1)
        end = start.replace(year=start.year + (em < sm), month=em, day=ed)
    except ValueError:
        return date
    return start.strftime("%Y%m%d") if start <= current <= end else date


def live_periods(data, through, inferred=None):
    old = read(data / FILENAME, {})
    active = boundaries(through, inferred, published=old.get("venues"))
    candidate_days = Counter()
    zero_counts = Counter()
    # Raw cards are retained for two weeks; the published ledger preserves earlier resets.
    earliest = min([old.get("date", ""), *old.get("pending", {}).values()])
    current_starts = set()
    dates = {p.name for p in (data / "races").iterdir()} if (data / "races").is_dir() else set()
    for date in sorted(dates | {through}):
        folder = data / "races" / date
        if not re.fullmatch(r"20\d{6}", date) or date > through or (earliest <= through and date < earliest):
            continue
        index = read(data / "day-index" / f"{date}.json", {})
        starts = {v["jcd"]: meeting_start(date, v.get("day", "")) for v in index.get("venues", [])
                  if not v.get("cancelled")}
        if date == through:
            current_starts = {venue for venue, start in starts.items() if start == date}
        for path in folder.glob("????.json"):
            race = read(path, {})
            venue = race.get("jcd")
            number = race.get("rno")
            if (race.get("date") != date or not isinstance(venue, str)
                    or not re.fullmatch(r"(0[1-9]|1[0-9]|2[0-4])", venue)
                    or type(number) is not int or not 1 <= number <= 12 or path.stem != f"{venue}{number:02d}"
                    or date < active.get(venue, {}).get("date", "")):
                continue
            zeros = card_counts((race.get("racelist") or {}).get("boats") or [])
            if zeros is not None:
                key = (venue, date, starts.get(venue, date))
                candidate_days[key] += 6
                zero_counts[key] += zeros
    pending = {venue: start for venue, start in old.get("pending", {}).items()
               if active.get(venue, {}).get("date", "") < start <= through}
    for (venue, date, start), total in sorted(candidate_days.items()):
        if start <= active.get(venue, {}).get("date", ""):
            continue
        zeros = zero_counts[venue, date, start]
        if total >= 24 and zeros * 10 >= total * 9:
            active[venue] = {"date": start, "source": "zero_rate_inferred"}
            pending.pop(venue, None)
        elif total >= 24:
            # 4R分以上そろって入れ替えの形でない日は、入れ替えではない。
            # 2節目以降の新モーターは2連率0%の号機がふつうにあるので、0%の数だけでは保留にしない。
            if pending.get(venue) == start:
                pending.pop(venue)
        elif date == through and zeros >= 5 and zeros * 6 >= total * 5:
            pending[venue] = start
    for venue in current_starts:
        if through > active.get(venue, {}).get("date", "") and candidate_days[venue, through, through] < 24:
            pending.setdefault(venue, through)
    for venue, start in list(pending.items()):
        if (_days(start, through) or 0) > PENDING_DAYS:
            # 本物の入れ替えなら初日の番組表で確定している。長く残る保留は捨てて、止まったままにしない。
            print(f"motor: pending {venue} {start} expired after {PENDING_DAYS} days", flush=True)
            pending.pop(venue)
    return {"date": through, "venues": active, "pending": pending,
            "meetings": meetings(data, through, active, pending, old.get("meetings"))}


def meetings(data, through, active, pending, old=None):
    """新モーターの場ごとに、切り替え後の節の初日の一覧。○節目の表示に使う。
    保留中の場は、保留の日を1節目とする。day-index が消えた日は、前回の台帳の値を引き継ぐ。"""
    starts = {venue: p["date"] for venue, p in active.items()
              if 0 <= (_days(p["date"], through) or -1) <= YOUNG_DAYS}
    starts.update(pending)
    out = {}
    for venue, start in starts.items():
        prev = (old or {}).get(venue) or {}
        seen = set(prev.get("starts", [])) if prev.get("fleet") == start else set()
        seen.add(start)
        out[venue] = {"fleet": start, "starts": seen}
    folder = data / "day-index"
    if out and folder.is_dir():
        for path in folder.glob("20??????.json"):
            date = path.stem
            if date > through:
                continue
            for v in read(path, {}).get("venues", []):
                row = out.get(v.get("jcd"))
                if row and not v.get("cancelled") and date >= row["fleet"]:
                    row["starts"].add(max(meeting_start(date, v.get("day", "")), row["fleet"]))
    return {venue: {"fleet": row["fleet"], "starts": sorted(row["starts"])} for venue, row in out.items()}


def meeting_no(ledger, venue, date):
    """その日が新モーター切り替え後の何節目か（わからなければ None）。"""
    row = (ledger or {}).get("meetings", {}).get(venue)
    if not row or not date or date < row["fleet"]:
        return None
    return sum(s <= date for s in row["starts"]) or None


def collecting_note(ledger, venue, date):
    n = meeting_no(ledger, venue, date)
    return f"新モーター切り替え{n}節目のため、集計中" if n else ""


def collecting_since(ledger, venue, date):
    """collecting_note と同じ条件のときだけ、新モーターの切り替え日（YYYYMMDD）を返す。"""
    return ledger["meetings"][venue]["fleet"] if meeting_no(ledger, venue, date) else ""


def stuck(ledger, data, through):
    """集計が止まっている場の一覧（理由つき）。止まり方に気づくための見張り。"""
    out = []
    for venue, start in (ledger or {}).get("pending", {}).items():
        if (_days(start, through) or 0) > PENDING_DAYS:
            out.append((venue, f"切り替え確認中が{start}から続いている"))
    shown = for_display(data, {"venues": ledger.get("venues", {}), "pending": ledger.get("pending", {})})
    for venue in (ledger or {}).get("meetings", {}):
        n = meeting_no(ledger, venue, through)
        if n and n >= STUCK_MEETINGS and not shown.get(venue):
            out.append((venue, f"新モーター{n}節目なのに号機一覧が空"))
    return out


def for_display(data, periods):
    """Drop stale generation rows before rendering the motor list or search."""
    clean = dict(data)
    for venue in periods["pending"]:
        clean.pop(venue, None)
    for venue, period in periods["venues"].items():
        if venue in periods["pending"]:
            continue
        rows = clean.get(venue) or {}
        clean[venue] = {motor: row for motor, row in rows.items()
                        if row.get("history_boundary") == period["date"]}
    return clean


def saved_starts(data):
    return {venue: next(iter(starts)) for venue, rows in data.items()
            if len(starts := {row["history_boundary"] for row in rows.values()
                              if row.get("history_boundary")}) == 1}


def for_race(data, venue, date, boats, ledger):
    if ledger.get("pending", {}).get(venue, "99999999") <= date:
        return {}
    period = boundaries(date, published=ledger.get("venues")).get(venue)
    if period and period["date"] == date:
        return {}
    # 入れ替えの形の番組表は前のモーターの値を使わない。ただし新モーターの最初の半年は、
    # 2連率0%の号機が多いのはふつうなので見ない（児島 2026-12 の2節目で機力が中立になった原因）。
    young = period and 0 <= (_days(period["date"], date) or -1) < YOUNG_CARD_DAYS
    if not young and sum(not b.get("motor_2") for b in boats) >= 5:
        return {}
    rows = data.get(venue, {})
    return {motor: row for motor, row in rows.items()
            if (not period or row.get("history_boundary") == period["date"])
            and (row.get("history_boundary") or "") <= date}
