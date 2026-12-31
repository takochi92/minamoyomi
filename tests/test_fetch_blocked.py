"""速い経路：1回の取得で公式への読みがほとんど失敗したら、この回は早めに終える（2026-12-31 16:54 の回：47回全部失敗で12分止まった）"""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tools import fast_loop as F  # noqa: E402
from test_fast_ingest import FakeRunner, loop_env  # noqa: E402


def test_fetch_blocked_rule(tmp_path):
    p = tmp_path / 'run-fast.json'
    since = time.time()
    p.write_text(json.dumps({'phase': 'fast', 'requests': 94, 'errors': 47}))
    assert F.fetch_blocked(p, since) == '公式への読み 94回・失敗 47回'           # 全部失敗
    p.write_text(json.dumps({'requests': 40, 'errors': 3}))
    assert F.fetch_blocked(p, since) is None                                  # ふつうの取りこぼし
    p.write_text(json.dumps({'requests': 30, 'errors': 12}))                  # 失敗12・成功6 → 2/3 は止めない
    assert F.fetch_blocked(p, since) is None
    p.write_text(json.dumps({'requests': 24, 'errors': 11}))                  # 失敗11・成功2 → 85%
    assert F.fetch_blocked(p, since)
    p.write_text(json.dumps({'requests': 16, 'errors': 8}))                   # 少なすぎる（10回未満）は見ない
    assert F.fetch_blocked(p, since) is None
    assert F.fetch_blocked(p, since + 60) is None                             # この取得より前の記録は見ない
    assert F.fetch_blocked(tmp_path / 'none.json', since) is None


class BlockedRunner(FakeRunner):
    """取得のたびに run-fast.json を書く。bad に入っている回（1から数える）は、読みが全部失敗"""
    def __init__(self, record, bad, **kw):
        super().__init__(**kw)
        self.record, self.bad, self.n = record, set(bad), 0

    def __call__(self, cmd, label, env=None, timeout=None):
        out = super().__call__(cmd, label, env, timeout)
        if 'scraper.run' in cmd:
            self.n += 1
            self.record.parent.mkdir(parents=True, exist_ok=True)
            errors = 40 if self.n in self.bad else 0
            rec = {'phase': 'fast', 'requests': 80 if errors else 35, 'errors': errors}
            if errors:
                rec['error_kinds'] = {'HTTP 403': 78, 'DNS': 2}
            self.record.write_text(json.dumps(rec))
        return out


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(F, 'STATE', tmp_path / 'state')
    monkeypatch.setattr(F, 'RECORD', tmp_path / 'monitor/fast.json')
    monkeypatch.setattr(F, 'FETCH_RECORD', tmp_path / 'monitor/run-fast.json')
    monkeypatch.setattr(F, 'WRANGLER_DIR', tmp_path / 'wrangler')
    monkeypatch.setattr(F, 'DATA', tmp_path / 'site' / 'data')
    monkeypatch.setattr(F, 'egress_info', lambda: '公式の名前解決 104.87.67.178・runner の IP 20.1.2.3（SJC）')   # 外へは読まない


def test_loop_ends_after_a_blocked_first_fetch(quiet, capsys):
    fake = BlockedRunner(F.FETCH_RECORD, bad={1})
    loop = F.Loop(loop_env(), runner=fake)
    assert loop.run() == 0
    assert len(loop.fetches) == 1 and loop.cycles == [] and loop.fetches[0]['blocked']
    out = capsys.readouterr().out
    assert '公式への読みがほとんど失敗しました（公式への読み 80回・失敗 40回（HTTP 403×78・DNS×2）・公式の名前解決 104.87.67.178・runner の IP 20.1.2.3（SJC））' in out
    assert any('fetch blocked' in e for e in loop.errors)


def test_loop_ends_when_a_later_fetch_is_blocked(quiet):
    fake = BlockedRunner(F.FETCH_RECORD, bad={2})
    loop = F.Loop(loop_env(), runner=fake)
    assert loop.run() == 0
    assert len(loop.fetches) == 2 and len(loop.cycles) == 1                   # 1回目のデータは公開して、2回目で終える
    ok = BlockedRunner(F.FETCH_RECORD, bad=set())
    full = F.Loop(loop_env(), runner=ok)
    assert full.run() == 0 and len(full.fetches) > 2                          # 失敗がなければ今までどおり続く
