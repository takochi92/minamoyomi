"""検索の受け皿（2026-12-28・艇ろぐ優先2027計画の項目3）：検索した人の答えが見出しの一番上に出る。新しいページは作らない。"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _t(h):
    return re.search(r'<title>(.*?)</title>', h)[1]


def _h1(h):
    return re.sub(r'<[^>]+>', '', re.search(r'<h1[^>]*>(.*?)</h1>', h, re.S)[1]).strip()


def test_receiver_headings(tmp_path):
    from test_sitegen import _site
    s, files = _site(tmp_path)
    assert _h1(files['index.html']).startswith('今日の競艇予想')
    assert '水面の変化を、穴の根拠へ。' in files['index.html']  # 今までの一言は残す
    assert _h1(files['venue/kiryu.html']) == '桐生競艇場 今日の予想・結果'
    assert _h1(files['players.html']).startswith('競艇選手情報') and 'ボーダー' in _h1(files['players.html'])
    st = files['stats.html']
    assert _t(st).startswith('的中率・回収率（実績と根拠）｜') and '<div id="app"><h1>実績と根拠' in st  # JS の前にも h1
    if 'database/championships.html' in files:
        ch = files['database/championships.html']
        assert '歴代優勝者' in _t(ch) and '歴代優勝者' in _h1(ch)


def test_racer_h1_is_name_only(tmp_path):
    from test_sitegen import _site
    s, files = _site(tmp_path)
    t = next(k for k in files if re.fullmatch(r'racer/\d{4}\.html', k))
    h = files[t]
    h1 = re.search(r'<h1[^>]*>(.*?)</h1>', h, re.S)[1]
    assert 'fav-btn' not in h1 and '☆' not in h1  # お気に入りのボタンは見出しの外
    assert re.search(r'<div class="rd-name"><h1>[^<]+</h1><button type="button" class="fav-btn"', h)
