"""JS が作る選手リンクの文字の字間スペース（2026-12-28）：「江 口 晃 生」→「江口晃生」。URL・検索の当て方は変えない。
静的なページは sitegen の tight_racer_names が詰める。ここでは検索（search.js）・データバンク（database.js）・お気に入り（note.js）を見る。"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parent.parent / 'site'


def _src(name):
    return (SITE / name).read_text(encoding='utf-8')


def test_racer_link_text_goes_through_tight():
    s = _src('search.js')
    assert "'racer/' + r.t + '\"><b>' + esc(tight(r.n)) + '</b></a>" in s  # 検索結果・一覧
    assert 'esc(tight(F[t].name))' in s  # お気に入りタブ
    assert "esc(tight(e[10]||data.names[e[1]]||e[1]))" in _src('database.js')
    assert 'esc(tight(D.fav[t].name))' in _src('note.js')
    # 検索の当て方（norm）はそのまま：空白を無視して当てる
    assert 'replace(/[\\s　・]/g, "")' in s


@pytest.mark.skipif(not shutil.which('node'), reason='node がない')
def test_tight_matches_sitegen_rule():
    from scraper.public_urls import tight_racer_names
    fn = re.search(r'function tight\(s\) \{.*?\}\n', _src('search.js'), re.S)[0]
    names = ['江 口 晃 生', '峰 竜 太', '平 田 健之佑', '山下 流心', '桐生　順平', 'ﾐﾈ ﾘｭｳﾀ']
    js = fn + f'process.stdout.write(JSON.stringify({json.dumps(names, ensure_ascii=False)}.map(tight)));'
    got = json.loads(subprocess.run(['node', '-e', js], capture_output=True, text=True, check=True).stdout)
    want = [re.search(r'>(.*)</a>', tight_racer_names(f'<a href="/racer/4320">{n}</a>'))[1] for n in names]
    assert got == want
    assert got[:4] == ['江口晃生', '峰竜太', '平田健之佑', '山下流心']
