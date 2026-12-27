"""SEO入口（2026-12-27）：サイトマップに載せる範囲・lastmod・タイトルの重複・内部リンク・構造化データ。"""
import json
import re
import sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scraper import sitegen  # noqa: E402
from scraper.public_urls import public_url  # noqa: E402

NS = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}


def _entries(files):
    out = {}
    for k, v in files.items():
        if k.startswith('sitemap-') and k.endswith('.xml'):
            for u in ElementTree.fromstring(v).findall('s:url', NS):
                lm = u.find('s:lastmod', NS)
                out[u.find('s:loc', NS).text.replace(sitegen.SITE_URL, '')] = lm.text if lm is not None else None
    return out


def _title(html):
    return re.search(r'<title>(.*?)</title>', html)[1]


def test_sitemap_scope_and_lastmod(tmp_path):
    from test_sitegen import _site
    s, files = _site(tmp_path)
    # 7日より前のレースはサイトマップに載せない（ページは残す）。7日目までは載せる
    old, edge = 'race/20260918/kiryu-1.html', 'race/20260919/kiryu-1.html'
    s.files[old] = s.files[edge] = files['race/20260925/kiryu-12.html']
    s.sitemap()
    got = _entries(s.files)
    assert '/race/20260918/kiryu-1' not in got and old in s.files
    assert got['/race/20260919/kiryu-1'] == '2026-09-19'


def test_titles_are_unique(tmp_path):
    from test_sitegen import _site
    s, files = _site(tmp_path)
    titles = Counter(_title(v) for k, v in files.items() if k.endswith('.html') and 'content="noindex"' not in v.partition('</head>')[0])
    assert [t for t, n in titles.items() if n > 1] == []
    # 同じ名前の選手は登録番号で見分ける（テスト用に、いる選手と同じ名前の過去選手を1人足す）
    t0 = next(t for t in s.racers if re.fullmatch(r'\d{4}', t))
    s.racers['0013'] = {'name': s.racers[t0]['name'], 'historical': True}
    s.racer_pages()
    dup = s.plain_name(s.racers[t0]['name'])
    for t in (t0, '0013'):
        assert _title(s.files[f'racer/{t}.html']).startswith(f'{dup}（{t}）')
    # 記録集の決勝ページは年と優勝者が入る。歴代一覧は「歴代優勝者」（データバンクを作る環境のときだけ。本番の作りは監査で全件確認）
    champ = [v for k, v in files.items() if k.startswith('database/champion-')]
    assert all(re.search(r'（\d{4}年）優勝 \S', _title(v)) for v in champ)
    for k, gp in files.items():
        if k.startswith('database/title-'):
            assert '歴代優勝者・決勝結果｜' in _title(gp)


def test_results_titles_and_day_links(tmp_path):
    from test_sitegen import _site
    s, files = _site(tmp_path)
    s.day_races = {'20260923': [], '20260924': []}
    s.results_pages()
    today, past = s.files['results.html'], s.files['results/20260925.html']
    assert _title(today).startswith('今日の競艇結果・払戻金一覧｜') and _title(past).startswith('9月25日の競艇結果・払戻金一覧｜')
    assert '<h1>9月25日の競艇結果・払戻金一覧</h1>' in today
    d = lambda h: re.search(r'<meta name="description" content="([^"]*)"', h)[1]
    assert d(today) != d(past) and '確定オッズ' in d(today) and '確定オッズ' in d(past)
    # ほかの日へ1回で行ける（今日のページから、保存している全部の日へ）
    for x in ('20260923', '20260924'):
        assert f'href="/results/{x}"' in today and f'href="/results/{x}"' in past
    assert 'href="/results/20260925"' in s.files['results/20260924.html']


def test_entrance_links_and_structured_data(tmp_path):
    from test_sitegen import _site
    s, files = _site(tmp_path)
    # 場ページ → その場のデータバンク（ある場合）
    venue = files['venue/kiryu.html']
    if 'database/venue-01.html' in files:
        assert 'href="/database/venue-01"' in venue
    # 選手情報 → 記録集・年別の優勝戦（トップから3回で歴代優勝者の一覧へ）
    hub = files['players.html']
    assert 'href="/database/championships"' in hub and 'href="/database/events"' in hub
    assert _title(hub).startswith('競艇選手情報｜')
    # モーター一覧の冒頭に、実際の上位の号機（20走以上）。数字がないときは文を出さない
    motor = files['motor.html']
    lead = re.search(r'<p>2連対率の上位：<b>(.*?)</b>', motor)
    assert lead is None or re.search(r'\d+号機 \d+%', lead[1])
    # 構造化データ：トップだけ WebSite。ほかはパンくずだけ。評価・レビューは入れない
    blocks = lambda h: [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', h)]
    assert [b['@type'] for b in blocks(files['index.html'])] == ['BreadcrumbList', 'WebSite']
    assert blocks(files['index.html'])[1]['url'] == sitegen.SITE_URL + '/'
    assert [b['@type'] for b in blocks(files['venue/kiryu.html'])] == ['BreadcrumbList']
    assert not any(re.search(r'Rating|Review', v) for k, v in files.items() if k.endswith('.html') and 'ld+json' in v and k in ('index.html', 'venue/kiryu.html', 'motor.html'))


def test_fragment_pages_are_noindex_by_header():
    headers = (Path(__file__).resolve().parent.parent / 'site' / '_headers').read_text(encoding='utf-8')
    for path in ('/about_body', '/install_body'):
        block = headers.split('\n' + path + '\n', 1)[1].split('\n/', 1)[0]
        assert 'X-Robots-Tag: noindex' in block


def test_info_search_nav_and_hub(tmp_path):
    """情報検索（2026-12-27）：ナビは1項目、/racer/ と /players に同じ分類タイル。長い一覧は「もっと見る」。URL は変えない"""
    from test_sitegen import _site
    s, files = _site(tmp_path)
    nav = files['venue/kiryu.html'].split('<nav class="nav">', 1)[1].split('</nav>', 1)[0]
    assert nav.count('情報検索') == 2 and '選手情報' not in nav and 'href="/players"' not in nav
    assert 'href="/racer/" data-k="search"' in nav
    tiles = lambda h: re.findall(r'<nav class="info-tiles"[^>]*>(.*?)</nav>', h, re.S)[0]
    assert tiles(files['racer/index.html']) == tiles(files['players.html'])
    for href in ('/players-f', '/database/season', '/players-prizes', '/players-prizes-women', '/database/branches',
                 '/database/terms', '/database/championships', '/database/', '/racer/#motor'):
        assert f'href="{href}"' in tiles(files['racer/index.html']), href
    idx = files['racer/index.html']
    assert '<h1>情報検索 <small>選手・モーター検索</small></h1>' in idx and _title(idx).startswith('情報検索｜')
    assert 'sw-links' not in idx and 'もっと見る（' in idx
    assert 'action="/racer/"' in files['players.html'] and 'aria-current=page' in files['players.html'].split('data-k="search"', 1)[1][:20]
