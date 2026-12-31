"""速い経路の公開で、ページと送るデータを同じ時点にそろえる（2026-12-31）。
今まで：生成（34〜104秒）の間に次の取得がレースのデータを書き換え、送るフォルダには新しいデータ、ページは古いデータのまま
（12/30 の見張りで「データ 直前・ページ 事前」が6回）。公開の始めにデータをハードリンクで固め、生成も送るフォルダもそれを使う。"""
import json
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scraper import race_days, sitegen  # noqa: E402
from tools import deploy_site as D  # noqa: E402
from tools import fast_loop as F  # noqa: E402
from test_fast_ingest import FakeRunner, loop_env  # noqa: E402

DAY = '20261230'


def put(p: Path, obj):
    """取得と同じ書き方（一時ファイル → 置き換え。scraper.run._save）"""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
    tmp.replace(p)


def race(stage):
    return {'date': DAY, 'jcd': '01', 'rno': 1, 'prediction': {'stage': stage}}


def data_dir(tmp_path):
    data = tmp_path / 'site' / 'data'
    put(data / 'index.json', {'date': DAY, 'venues': []})
    put(data / 'races' / DAY / '0101.json', race('事前'))
    put(data / 'races' / '20261229' / '0101.json', dict(race('直前'), date='20261229'))
    return data


def test_snapshot_keeps_the_contents_when_the_fetch_replaces_the_file(tmp_path):
    data = data_dir(tmp_path)
    snap = tmp_path / 'snap'
    assert F.snapshot_data(data, snap, [DAY]) == 2                       # index.json と今日のレース（前の日は入れない）
    assert (snap / 'races' / DAY / '0101.json').stat().st_ino == (data / 'races' / DAY / '0101.json').stat().st_ino   # ハードリンク
    assert not (snap / 'races' / '20261229').exists()
    put(data / 'races' / DAY / '0101.json', race('直前'))                  # 次の取得が書き換えた
    assert json.loads((snap / 'races' / DAY / '0101.json').read_text())['prediction']['stage'] == '事前'
    assert F.snapshot_data(data, snap, [DAY]) == 2                       # 次の公開では新しい中身
    assert json.loads((snap / 'races' / DAY / '0101.json').read_text())['prediction']['stage'] == '直前'


def test_sitegen_and_deploy_site_use_the_snapshot(tmp_path, monkeypatch):
    data = data_dir(tmp_path)
    site = data.parent
    snap = tmp_path / 'snap'
    F.snapshot_data(data, snap, [DAY])
    put(data / 'races' / DAY / '0101.json', race('直前'))                  # 生成の途中で、次の取得が書き換えた
    put(data / 'index.json', {'date': DAY, 'venues': [], 'updated_at': 'new'})
    monkeypatch.setattr(sitegen, 'DATA', data)
    path = data / 'races' / DAY / '0101.json'
    assert sitegen.load_json(path)['prediction']['stage'] == '直前'       # 固めたデータがなければ、今までどおり
    monkeypatch.setenv('PUBLISH_DATA_SNAPSHOT', str(snap))
    assert sitegen.load_json(path)['prediction']['stage'] == '事前'       # 固めたデータを読む
    assert 'updated_at' not in sitegen.load_json(data / 'index.json')
    assert sitegen.load_json(data / 'races' / '20261229' / '0101.json')['prediction']['stage'] == '直前'   # 固めていない日は site/data
    days = race_days.load_details(data, DAY, overlay=sitegen.snapshot_dir())
    assert [r['prediction']['stage'] for r in days[DAY]] == ['事前']
    assert [r['prediction']['stage'] for r in race_days.load_details(data, DAY)[DAY]] == ['直前']
    # 送るフォルダも、固めたデータ（ページを作ったときと同じ中身）
    dist = tmp_path / 'dist'
    D.build(site, dist, overlay=snap)
    assert json.loads((dist / 'data' / 'races' / DAY / '0101.json').read_text())['prediction']['stage'] == '事前'
    assert 'updated_at' not in json.loads((dist / 'data' / 'index.json').read_text())
    assert (dist / 'data' / 'races' / '20261229' / '0101.json').exists()
    D.build(site, dist)                                                  # 今までの手順（固めない）は site/data のまま
    assert json.loads((dist / 'data' / 'races' / DAY / '0101.json').read_text())['prediction']['stage'] == '直前'
    monkeypatch.setenv('PUBLISH_DATA_SNAPSHOT', str(tmp_path / 'gone'))  # 固めたフォルダがないときは site/data
    assert sitegen.load_json(path)['prediction']['stage'] == '直前' and sitegen.snapshot_dir() is None


class RacingFetch(FakeRunner):
    """取得のたびにレースのデータを書き換える（版 v を1つ進める）。生成・送るフォルダが読んだ版を記録する"""
    def __init__(self, data, **kw):
        super().__init__(**kw)
        self.data, self.v, self.seen, self.cmds = data, 0, [], []

    def __call__(self, cmd, label, env=None, timeout=None):
        self.cmds.append(cmd)
        if 'scraper.run' in cmd:
            with self.lock:
                self.v += 1
                put(self.data / 'index.json', {'date': self.day, 'v': self.v})
                put(self.data / 'races' / self.day / '0101.json', {'v': self.v})
        if 'scraper.sitegen' in cmd or 'tools/deploy_site.py' in cmd:
            snap = Path((env or {}).get('PUBLISH_DATA_SNAPSHOT', ''))
            kind = 'sitegen' if 'scraper.sitegen' in cmd else 'dist'
            self.seen.append((kind, json.loads((snap / 'races' / self.day / '0101.json').read_text())['v'],
                              json.loads((snap / 'index.json').read_text())['v'], self.v))
        return super().__call__(cmd, label, env, timeout)


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(F, 'STATE', tmp_path / 'state')
    monkeypatch.setattr(F, 'RECORD', tmp_path / 'monitor/fast.json')
    monkeypatch.setattr(F, 'WRANGLER_DIR', tmp_path / 'wrangler')
    monkeypatch.setattr(F, 'DATA', tmp_path / 'site' / 'data')


def test_loop_freezes_the_data_before_the_next_fetch(quiet, tmp_path):
    fake = RacingFetch(F.DATA, fetch=0.12, generate=0.08)
    fake.day = datetime.now(F.JST).strftime('%Y%m%d')
    loop = F.Loop(loop_env(), runner=fake)
    assert loop.run() == 0 and len(loop.cycles) >= 2 and fake.overlap >= 1
    gens = [s for s in fake.seen if s[0] == 'sitegen']
    dists = [s for s in fake.seen if s[0] == 'dist']
    assert len(gens) == len(dists) == len(loop.cycles)
    # 周 k の公開は、取得 k の版（k）だけを使う。生成の途中で取得 k+1 が書き換えても（live は k+1）、ページと送るデータは k のまま
    assert [s[1] for s in gens] == [s[1] for s in dists] == [s[2] for s in gens] == list(range(1, len(gens) + 1))
    assert any(live > v for _, v, _, live in fake.seen)                 # 本当に途中で書き換わった周がある
    envs = [e for k, _, e in fake.log if k in ('sitegen', 'dist')]
    assert all(e.get('PUBLISH_DATA_SNAPSHOT') == str(F.STATE / 'publish-data') for e in envs)
    mons = [c for c in fake.cmds if 'tools.delay_monitor' in c]
    assert mons and all(c[c.index('--site') + 1] == 'dist' for c in mons)   # 見張りは送るフォルダを読む
    assert not (F.STATE / 'publish-data').exists()                     # このあとの手順は site/data で作る
