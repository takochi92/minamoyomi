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
    # 昔に引退した選手（保存レースが5年より前まで・または0）は載せない。いまの名簿の選手は載せる
    s.racers['0013'] = {'name': '昔 の 選手', 'historical': True, 'period': '公式大会記録 1980/01/01'}
    s.racer_pages()
    s.sitemap()
    got = _entries(s.files)
    files = s.files
    racers = [k for k in files if re.fullmatch(r'racer/\d+\.html', k)]
    assert 'racer/0013.html' in s.sitemap_skip and 'racer/0013.html' in files
    skipped = [k for k in racers if k in s.sitemap_skip]
    kept = [k for k in racers if k not in s.sitemap_skip]
    assert skipped and kept and len(kept) > 1000
    assert all('過去の公式記録に掲載' in files[k] for k in skipped[:50])
    assert not any(s.racers[k[6:-5]].get('historical') is not True for k in skipped)
    assert all(public_url('/' + k) not in got for k in skipped)
    # 選手の lastmod は最後の保存レースの日（今日より先にはならない）
    lms = [got[public_url('/' + k)] for k in kept]
    assert sum(v is not None for v in lms) > 1000 and max(v for v in lms if v) <= '2026-09-25'


def test_titles_are_unique(tmp_path):
    from test_sitegen import _site
    s, files = _site(tmp_path)
    titles = Counter(_title(v) for k, v in files.items() if k.endswith('.html') and 'content="noindex"' not in v.partition('</head>')[0])
    assert [t for t, n in titles.items() if n > 1] == []
    # 同じ名前の選手は登録番号で見分ける
    names = Counter(s.plain_name(i['name']) for i in s.racers.values())
    dup = next(n for n, c in names.items() if c > 1)
    tobans = [t for t, i in s.racers.items() if s.plain_name(i['name']) == dup]
    assert all(_title(files[f'racer/{t}.html']).startswith(f'{dup}（{t}）') for t in tobans)
    # 記録集の決勝ページは年と優勝者が入る。歴代一覧は「歴代優勝者」
    champ = [v for k, v in files.items() if k.startswith('database/champion-')]
    assert champ and all(re.search(r'（\d{4}年）優勝 \S', _title(v)) for v in champ)
    gp = files['database/title-2300.html'] if 'database/title-2300.html' in files else next(v for k, v in files.items() if k.startswith('database/title-'))
    assert '歴代優勝者・決勝結果｜' in _title(gp)
    desc = re.search(r'<meta name="description" content="([^"]*)"', gp)[1]
    assert '大会分' in desc and '公式成績の保存分' not in desc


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
