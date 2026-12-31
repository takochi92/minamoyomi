"""外の見張りが止まったら、homesv から ntfy へ直接知らせる（tools/watchdog_alive.py。2026-12-31）。
わざと止めた形（時刻が古い・読めない）で、1回だけ知らせ、戻ったら1回だけ知らせるか。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import watchdog_alive as W  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 31, 18, 0, tzinfo=JST)


def alive(minutes_ago, state='fresh'):
    return {'checkedAt': (NOW - timedelta(minutes=minutes_ago)).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'), 'state': state}


def test_down_once_and_up_once():
    st, kind = W.decide({}, NOW, alive(1))
    assert kind is None and not st['down']
    st, kind = W.decide(st, NOW, alive(12))                     # わざと止める：最後に見たのが12分前
    assert kind == 'down' and '12分前' in st['why']
    st, kind = W.decide(st, NOW, alive(20))                     # 止まったまま → もう知らせない
    assert kind is None and st['down']
    st, kind = W.decide(st, NOW, alive(0))                      # 戻った → 1回だけ
    assert kind == 'up' and not st['down']


def test_unreadable_twice_is_down():
    st, kind = W.decide({}, NOW, None)                           # 1回読めないだけでは知らせない
    assert kind is None and st['fails'] == 1
    st, kind = W.decide(st, NOW, None)
    assert kind == 'down' and '2回続けて' in st['why']
    st, kind = W.decide(st, NOW, {'checkedAt': None, 'state': None})   # 読めたが時刻がない → 止まったまま
    assert kind is None and st['down']


def test_hours_and_missing_settings(monkeypatch, tmp_path, capsys):
    assert W.operating(datetime(2026, 12, 31, 7, 0, tzinfo=JST)) and W.operating(datetime(2026, 12, 31, 1, 59, tzinfo=JST))
    assert not W.operating(datetime(2026, 12, 31, 3, 0, tzinfo=JST)) and not W.operating(datetime(2026, 12, 31, 23, 0, tzinfo=JST))
    monkeypatch.setattr(W, 'STATE', tmp_path / 'state.json')
    monkeypatch.delenv('WATCHDOG_URL', raising=False)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(W, 'datetime', Clock)
    assert W.main() == 0 and 'WATCHDOG_URL がない' in capsys.readouterr().out
    monkeypatch.setenv('WATCHDOG_URL', 'https://w.example')
    monkeypatch.setenv('NTFY_TOPIC', 'topic-x')
    sent = []
    monkeypatch.setattr(W, 'read_alive', lambda url: alive(30))
    monkeypatch.setattr(W, 'notify', lambda topic, kind, why: sent.append((topic, kind)) or 200)
    W.main()
    W.main()
    assert sent == [('topic-x', 'down')]                        # 2回見ても、知らせは1回
    out = capsys.readouterr().out
    assert 'topic-x' not in out                                  # 知らせる先はログに出さない
    assert json.loads((tmp_path / 'state.json').read_text())['down'] is True
