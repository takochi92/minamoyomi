import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as fx  # noqa: E402
from scraper import fan, parse, predict as P, sitegen, run  # noqa: E402


def test_account_assets_refresh_cached_clients_only_when_content_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(sitegen, 'ROOT', tmp_path)
    assets = tmp_path / 'site'
    assets.mkdir()
    for name in ('style.css', 'config.js', 'clock.js', 'note-store.js', 'note-account.js', 'note.js'):
        (assets / name).write_text('initial-' + name, encoding='utf-8')
    page = sitegen.Page('racer/5037.html')
    before = page.asset('config.js')
    assert re.fullmatch(r'../config\.js\?v=[a-f0-9]{12}', before)
    assert page.asset('config.js') == before
    html = page.render('test', 'test', '')
    for name in ('style.css', 'config.js', 'clock.js', 'note-store.js', 'note-account.js', 'note.js'):
        assert page.asset(name) in html
    # A rollout/config change must bypass the old browser-cached script, while
    # untouched scripts keep their URL and can still use the browser cache.
    unchanged = page.asset('note.js')
    (assets / 'config.js').write_text('public account configuration', encoding='utf-8')
    assert page.asset('config.js') != before
    assert page.asset('note.js') == unchanged
    assert sitegen.Page('mynote.html').asset('config.js').startswith('config.js?v=')


def test_cached_build_matches_full_build_including_player_roster_and_links(tmp_path):
    from scraper.build_cache import BuildCache
    first, expected = _site(tmp_path)
    expected = dict(expected)
    expected_bins = dict(first.bins)
    cold = sitegen.Site(first.now)
    cold.build(BuildCache(tmp_path / 'build-cache', 'same-inputs'))
    assert cold.files == expected and cold.bins == expected_bins
    warm = sitegen.Site(first.now)
    cache = BuildCache(tmp_path / 'build-cache', 'same-inputs')
    warm.build(cache)
    assert cache.hits >= 1
    assert warm.files == expected and warm.bins == expected_bins
    assert warm.racers == cold.racers


def test_missing_detailed_exhibition_is_explicit_and_public_revision_is_checked():
    s = sitegen.Site.__new__(sitegen.Site)
    s.day_means = lambda *_: {}
    race = {'racelist': {'boats': [{'frame': 1, 'name': '確認選手'}]},
            'before': {'boats': [{'frame': 1, 'exhibit_time': 6.80}]}}
    html = s.oriten_block(race)
    assert '詳細展示は未取得' in html and '6.80' in html
    assert 'ex-data-status' in html
    race['oriten'] = {'items': ['一周', '直線'], 'rows': {'1': [36.20, 6.90]}}
    html = s.oriten_block(race)
    assert '詳細展示は未取得' not in html and '36.20' in html and '直線' in html
    fresh = s.freshness_block(sitegen.Page('race/20261026/kiryu-1.html'),
                               '2026-10-26T09:00', '20261026-01-1')
    assert 'data-revision="2026-10-26T09:00"' in fresh
    assert '../../freshness.json' in fresh and 'data-key="20261026-01-1"' in fresh
    assert '<div hidden ' in fresh and 'データ更新' not in fresh and '<span' not in fresh


def _site(tmp_path):
    rl = parse.parse_racelist(fx.racelist_html())
    bi = parse.parse_beforeinfo(fx.beforeinfo_html())
    race = {"date": "20260925", "jcd": "01", "venue": "桐生", "rno": 12, "deadline": "20:35", "race_name": rl["race_name"],
            "racelist": {"boats": rl["boats"]}, "before": bi, "prediction": P.predict("01", {"boats": rl["boats"]}, bi)}
    d = tmp_path / "data"
    (d / "races" / "20260925").mkdir(parents=True)
    (d / "races" / "20260925" / "0112.json").write_text(json.dumps(race, ensure_ascii=False), encoding="utf-8")
    idx = {"date": "20260925", "updated_at": "2026-09-25T20:00", "venues": [
        {"jcd": "01", "name": "桐生", "title": "t", "grade": "一般", "timezone": "", "day": "", "races": [run.summarize(race)]}]}
    (d / "index.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    sitegen.OUT, sitegen.DATA = tmp_path, d
    s = sitegen.Site(datetime(2026, 9, 25, 20, 0, tzinfo=sitegen.JST))
    return s, s.build()


def test_pages_and_links(tmp_path):
    s, files = _site(tmp_path)
    assert "race/20260925/kiryu-12.html" in files and "venue/omura.html" in files and "targets.html" in files
    race_html=files['race/20260925/kiryu-12.html']
    assert race_html.index('pick.js?v=') < race_html.index('live.js?v=')
    assert race_html.index('data-t="yoso"') < race_html.index('data-t="kaiseki"') < race_html.index('data-t="tenji"')
    assert 'data-p="kaiseki"' in race_html and 'data-t="setsukan"' not in race_html   # 節間タブは解析タブの「くわしく」へ
    assert race_html.index('id="kuwashiku"') < race_html.index('id="setsukan"')
    assert 'data-t="premium"' in race_html and 'data-premium-gate="race"' in race_html
    assert 'href="/premium"' in race_html
    assert 'data-premium-gate="motors"' in files['premium.html'] and 'data-premium-plan' not in files['premium.html']
    assert 'id="premium-chart" data-premium-chart' in files['mynote.html']
    assert len([p for p in files if p.startswith("racer/")]) > 1000
    assert 'id="page-freshness"' in files['venue/kiryu.html']
    assert 'data-revision="2026-09-25T20:00"' in files['venue/kiryu.html']
    # 場ページ：決まり手は1つずつの並び（%は見出し）、全国は1着率の下。モーター一覧は下線リンクではなくボタン
    vk = files['venue/shimonoseki.html']
    assert '<th>決まり手（%）</th>' in vk and 'class="vc-kim"' in vk and 'class="vc-nat">全国 ' in vk and '<th class="r">全国</th>' not in vk
    assert 'class="pill-link pill-link-sm" href="/venue/shimonoseki-motor">モーター一覧</a>' in vk and 'モーター一覧 →' not in vk
    assert 'id="page-freshness"' not in files['venue/omura.html']
    # トップ v4：見出し1行→締切3枚→24場グリッド→バフ・狙い目の2列→入口ボタン2×2。説明文・ヒーロー画像は置かない
    top = files['index.html']
    assert '<body class="home">' in top
    main = top[top.index('<main'):top.index('</main>')]
    assert '<h1>今日の競艇予想<small>水面の変化を、穴の根拠へ。</small></h1>' in main
    assert 'insight-hero' not in main and 'この予想について' not in main and '判定済み' not in main
    # 旧ヒーローのボートは見出しの横に小さく（縮小版 boat-sm.webp）
    assert 'class="home-boat" src="img/boat-sm.webp"' in main
    assert (Path(__file__).resolve().parent.parent / 'site/img/boat-sm.webp').stat().st_size < 20000
    # トップの専用パレットにダーク版がある（両方の仕組み）
    css = (Path(__file__).resolve().parent.parent / 'site/style.css').read_text(encoding='utf-8')
    assert ':root:not([data-theme="light"]) body.home{--h-bg:#0A141C' in css and ':root[data-theme="dark"] body.home{--h-bg:#0A141C' in css
    # 12/19 並び替え：締切3枚 → 開催場 → ボタン3つ（オッズ一覧・払戻金・モーター相場）→ バフ・狙い目 → ほかの入口
    assert (main.index('<h2>まもなく締切 <a class="pill pill-s" href="/odds">オッズ一覧</a></h2>') < main.index('id="held-races"')
            < main.index('class="home-entry home-main3"') < main.index('class="home-pair"') < main.index('data-tap="menu"'))
    main3 = re.search(r'<nav class="home-entry home-main3"[^>]*>(.*?)</nav>', main)[1]
    assert re.findall(r'<a class="hbtn" data-tap="([a-z]+)" href="([^"]+)">([^<]+)</a>', main3) == [
        ('odds', '/odds', 'オッズ一覧'), ('results', '/results', '払戻金'), ('motor', '/motor', 'モーター相場')]
    menu = re.search(r'<nav class="home-entry" data-tap="menu"[^>]*>(.*?)</nav>', main)[1]
    assert '/results' not in menu and '/motor' not in menu and 'href="/targets"' in menu
    assert 'data-soon-max="3"' in main and main.count('class="hbtn"') == 5
    # 開催場の並びは公式の場番号順（下の test_top_venue_grid_keeps_official_order）
    assert main.count('class="vt ') == 24 and main.count('class="vt off"') == 23
    tile = re.search(r'<a class="vt on[^"]*" href="/venue/kiryu">.*?</a>', main)[0]
    assert '<b>桐生</b><span class="vt-d">' in tile and '12R <span class="num">20:35</span>' in tile
    assert 'data-end="本日終了"' in tile and 'g-一般' not in main  # 格のバッジはG1以上だけ
    assert re.search(r'<a class="vt off" href="/venue/omura#next-meeting"><b>大村</b><span class="vt-d">次回</span>', main)
    assert 'href="/about#yoso"' in main and 'href="/racer/"' in main and 'href="/install"' in main
    # 下線リンクにせずボタンにする（入口・読みもの・見出し横）
    assert 'class="pill" href="/guide/"' in main
    # まもなく締切は /race/… へ（dwell.js の clicked_race の対象）
    soon = main[main.index('class="soon3"'):main.index('id="held-races"')]
    assert re.search(r'<a class="sc" data-dl="20260925 20:35" data-soon="1" href="/race/20260925/kiryu-12">', soon)
    assert all(h.startswith('/race/') for h in re.findall(r'<a class="hl"[^>]* href="([^"]+)"', main))
    # 直帰・滞在ビーコンはトップだけ（defer で表示を遅くしない）
    assert re.search(r'<script src="/?dwell\.js\?v=[^"]+" defer></script>', top)
    assert all('dwell.js' not in files[p] for p in ('race/20260925/kiryu-12.html', 'venue/kiryu.html', 'stats.html', 'mynote.html'))
    # 流入の内訳（site/land.js）はどのページにも（外から来た最初の1表示だけ送る・2027-01-01）
    assert all('land.js?v=' in files[p] for p in ('index.html', 'odds.html', 'race/20260925/kiryu-12.html', 'venue/kiryu.html', 'stats.html'))
    # 入口別タップ：トップの各まとまりに data-tap（名前は site/dwell.js の TAPS と同じ）。ほかのページには付けない
    taps = re.findall(r'data-tap="([a-z]+)"', main)
    assert {'soon', 'venue', 'odds', 'results', 'motor', 'buff', 'target', 'menu', 'past', 'guide'} <= set(taps) and len(taps) == len(set(taps))
    known = re.search(r"var TAPS = \[([^\]]+)\]", (Path(__file__).resolve().parent.parent / 'site' / 'dwell.js').read_text(encoding='utf-8'))[1]
    assert set(taps) <= set(re.findall(r"'([a-z]+)'", known))
    assert all('data-tap=' not in files[p] for p in ('race/20260925/kiryu-12.html', 'venue/kiryu.html', 'stats.html'))
    stats=files['stats.html']; logic=files['logic.html']
    assert 'id="logic-details" class="evidence-fold"' in stats
    assert '<summary>締切前に固定した研究券の成績</summary>' in stats
    assert 'window.__ROUTE__="stats"' in stats and 'app.js?v=' in stats
    assert 'window.__ROUTE__="stats"' in logic and 'window.__OPEN_LOGIC__=true' in logic
    assert 'content="noindex"' in logic
    # Public page links go directly to generated routes.
    routes = {sitegen.public_url('/' + path) for path in files if path.endswith('.html')}
    for path in ["index.html", "race/20260925/kiryu-12.html", "targets.html", "venue/kiryu.html"]:
        for href in re.findall(r'<a\b[^>]*\shref="(/[^"]*)"', files[path]):
            target = urlsplit(href).path
            assert target in routes or target == '/about', (path, href)
    assert 'href="/racer/4872">山下流心</a>' in race_html


def test_st_page_uses_saved_local_estimate_and_separates_meeting(tmp_path):
    s, _ = _site(tmp_path)
    path = tmp_path / 'data/races/20260925/0112.json'
    race = json.loads(path.read_text(encoding='utf-8'))
    b = race['racelist']['boats'][0]
    c = next(x['course'] for x in race['before']['start_exhibition'] if x['frame'] == b['frame'])
    race['start_timing'] = {'boats': {str(b['frame']): {'toban': b['toban'], 'course': c, 'st': .15, 'sd': .04,
        'course_mean': .16, 'n': 50, 'local_mean': .13, 'local_n': 12, 'meeting_mean': .12, 'meeting_n': 3}}}
    path.write_text(json.dumps(race), encoding='utf-8')
    s.st_pages()
    html = s.files['race/20260925/kiryu-12-st.html']
    assert '0.15秒' in html and '0.13秒・12走' in html
    assert '0.12秒・3走（全コース・前日まで）' in html
    assert '今節平均は参考表示のみ' in html
    race_html=s.files['race/20260925/kiryu-12.html']
    assert 'slit-animation' in race_html and 'slit.js' in race_html
    assert 'data/races/20260925/0112.json' in race_html
    assert 'img/slit-boat-1.svg' in s.bins and 'img/slit-boat-6.svg' in s.bins
    assert 'slit-zoom' in race_html and '到達差を拡大' in race_html


def test_exhibition_mobile_labels_preserve_all_values_and_missing_items():
    s = sitegen.Site()
    race = {'date': '20261025', 'jcd': '03', 'rno': 1, 'deadline': '23:59',
            'racelist': {'boats': [{'frame': f, 'name': '長い名前の選手', 'toban': str(4000 + f)} for f in range(1, 7)]},
            'before': {'boats': [{'frame': f, 'exhibit_time': 6.80, 'tilt': 3.0} for f in range(1, 7)]},
            'oriten': {'items': ['一周', 'まわり足', '直線', '半周'], 'rows': {'1': [36.72, 5.12, 7.63, None]}}}
    html = s.oriten_block(race)
    assert 'class="panel ex-compact ex-primary"' in html
    for label in ['展示タイム', '一周', 'まわり足', '直線', '半周']:
        assert html.count(f'data-label="{label}"') == 6
    assert '36.72' in html and '7.63' in html
    html = s.ex_tab('20261025', '03', 1, race, {})
    for label in ['展示タイム', 'いつもの1位率', 'チルト']:
        assert f'data-label="{label}"' in html
    assert html.count('data-label="展示タイム"') == 6
    assert '<details class="panel ex-reference ex-compact"' in html
    assert 'id="ex-reference" open' not in html
    assert html.index('<table class="t-ori') < html.index('id="ex-reference"')
    waiting = dict(race, before={}, oriten=None)
    fallback = s.oriten_block(waiting, {'boats': [{'frame': 1, 'exhibit_time': 6.79}]})
    assert fallback.count('data-label="展示タイム"') == 6 and '6.79' in fallback
    official = s.oriten_block(race, {'boats': [{'frame': 1, 'exhibit_time': 6.79}]})
    assert '6.79' not in official  # Existing official beforeinfo takes priority.


def test_motor_history_has_all_users_dates_and_official_result_links():
    from scraper.motor import build
    from tests.test_motor_history import race
    rows = [race('20260525', '5082'), race('20261008'), race('20261022', '4925')]
    s = sitegen.Site()
    s._motor_page('03', sitegen.VENUES['03'], build(rows, []))
    html = s.files['venue/edogawa-motor.html']
    assert '西田 和加' in html and '2026/10/08' in html and '2026/05/25' in html
    assert '全使用履歴' in html and '公式の節区分ではありません' in html
    assert 'hd=20261008&amp;jcd=03&amp;rno=1' in html
    assert '2026/05/11' in html and '公式確認済み' in html


def test_seo_basics(tmp_path):
    s, files = _site(tmp_path)
    page = files["race/20260925/kiryu-12.html"]
    assert "<title>桐生12R 予想" in page and 'rel="canonical"' in page and "BreadcrumbList" in page
    assert "20歳未満" in page and "保証するものではありません" in page
    assert "山下 流心" in page
    canonical = sitegen.SITE_URL + '/race/20260925/kiryu-12'
    assert f'<link rel="canonical" href="{canonical}">' in page
    assert f'<meta property="og:url" content="{canonical}">' in page
    assert '<meta name="google-site-verification" content="u6sE4KPLKHHUt4FLbl3alvE1NNQr2HX5pfEkxxjivM8"' in files['index.html']
    ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
    children = [loc.text.rsplit('/', 1)[1]
                for loc in ElementTree.fromstring(files['sitemap.xml']).findall('s:sitemap/s:loc', ns)]
    assert {'sitemap-races.xml', 'sitemap-racers.xml', 'sitemap-venues.xml'} <= set(children)
    entries = [loc.text for child in children
               for loc in ElementTree.fromstring(files[child]).findall('s:url/s:loc', ns)]
    assert len(entries) == len(set(entries))
    # 2026-12-27：載せないのは7日より前のレースだけ（テストのデータは今日の分だけ）。ページ自体は残る
    expected = {sitegen.SITE_URL + sitegen.public_url('/' + p)
                for p, markup in files.items()
                if p.endswith('.html') and p != '404.html' and 'content="noindex"' not in markup}
    assert set(entries) == expected
    assert sitegen.SITE_URL + '/guide/' in entries
    assert all(not urlsplit(url).path.endswith('.html') for url in entries)
    assert '/mynote' not in {urlsplit(url).path for url in entries}
    # lastmod は確かな日だけ（レースはその日、トップは今日）。読みものには書かない。今日より先の日付はない
    lastmod = {loc.text: (u.find('s:lastmod', ns).text if u.find('s:lastmod', ns) is not None else None)
               for child in children for u in ElementTree.fromstring(files[child]).findall('s:url', ns) for loc in [u.find('s:loc', ns)]}
    assert lastmod[sitegen.SITE_URL + '/race/20260925/kiryu-12'] == '2026-09-25'
    assert lastmod[sitegen.SITE_URL + '/'] == '2026-09-25'
    assert lastmod[sitegen.SITE_URL + '/guide/'] is None
    assert all(v is None or (re.fullmatch(r'\d{4}-\d{2}-\d{2}', v) and v <= '2026-09-25') for v in lastmod.values())
    assert f'Sitemap: {sitegen.SITE_URL}/sitemap.xml' in files['robots.txt']

    directory = set(re.findall(r'href="(/racer/list/\d+)"', files['racer/index.html']))
    profiles = {sitegen.public_url('/' + p) for p in files if re.fullmatch(r'racer/\d+\.html', p)}
    found = []
    for route in directory:
        links = re.findall(r'href="(/racer/\d+)"', files[route[1:] + '.html'])
        assert 1 <= len(links) <= 100
        found.extend(links)
    assert len(found) == len(profiles) and set(found) == profiles


def test_fan_parse():
    rec = "4872山下　流心　　　　　　　ﾔﾏｼﾀ ﾘｭｳｼﾝ    広島B1".encode("cp932")
    assert rec[:4] == b"4872"
    racers = json.loads((Path(fan.__file__).parent / "racers.json").read_text(encoding="utf-8"))["racers"]
    assert racers["4872"]["name"] == "山下 流心" and racers["4872"]["branch"] == "広島"


def test_overperf_score_shrinks():
    from scraper import overperf
    assert overperf.score(0, 0) == 1.0
    assert overperf.score(6, 2.0) == 2.0           # 期待2回のところ6勝
    assert overperf.score(1, 0.2) < overperf.score(6, 2.0)   # 少ない出走は1に寄せる


def test_targets_not_just_strong(tmp_path):
    s, files = _site(tmp_path)
    cour, _, _ = s.rankings()
    # 4コース上位20人のスコアは、実力（期待1着率）で割った値。A1ばかりにならない
    cls = [s.racers[t]["class"] for _, t, *_ in cour[4][1]]
    assert sum(c.startswith("B") for c in cls) >= 5
    assert "実力どおりなら" in files["targets.html"]


def test_today_targets_all_on_targets_page(tmp_path):
    # まとめページは上位5人＋「ほか◯人を見る」で全員。自分へのリンクは出さない
    s, _ = _site(tmp_path)
    v = s.idx["venues"][0]
    r = v["races"][0]
    b = {"frame": 4, "toban": "4872", "name": "山下 流心", "class": "B1", "nat_win": 5.1}
    s._targets = items = [(2.0 - i / 100, v, r, b, 4, (30, 9, 3.0, 2.0 - i / 100)) for i in range(8)]
    s.targets_page()
    t = s.files["targets.html"]
    today = t[t.index('id="today"'):]
    today = today[:today.index("</section>")]
    assert today.count("<tr><td>") == len(items)
    assert f"ほか{len(items) - s.TODAY_TOP}人を見る" in today
    assert 'href="/targets' not in today
    assert today.index(f"ほか{len(items) - s.TODAY_TOP}人") > [m.start() for m in re.finditer("<tr><td>", today)][s.TODAY_TOP - 1]
    # トップの「狙い目レーサー ◯人」は、まとめページの今日の欄へ
    assert 'href="/targets#today">8人</a>' in s.home_targets(sitegen.Page("index.html"))


def test_in_worry_block():
    import numpy as np
    from scraper.model import FEATS
    X = np.zeros((6, len(FEATS)))
    X[0, FEATS.index("rc_win")] = -0.5          # インのコース成績が悪い
    X[2, FEATS.index("mu")] = 1.5               # 3コースの攻め手がかみ合う
    w = P.in_worry(X, {f: f for f in range(1, 7)}, [1, 2, 3, 4, 5, 6], ["1コースAの逃げ率30%（全国平均55%・20走）。"])
    assert w["level"] == 2 and w["attacker"] == 3 and w["hist_in_win"] < 0.3 and w["reasons"]
    X[0, FEATS.index("rc_win")] = 0.2
    assert P.in_worry(X, {f: f for f in range(1, 7)}, [1, 2, 3, 4, 5, 6], []) is None


def _fan_line(toban, ki, sex, win=550):
    name = "山田　太郎".encode("cp932").ljust(16, b" ")
    kana = "ﾔﾏﾀﾞ ﾀﾛｳ".encode("cp932").ljust(15, b" ")
    rec = (str(toban).encode() + name + kana + "広島".encode("cp932") + b"A1" + b"S" + b"600101" + str(sex).encode() + b"30"
           + b"170" + b"52" + b"A " + str(win).zfill(4).encode())
    rec = rec.ljust(fan.KI_AT, b"0") + str(ki).zfill(3).encode()
    return rec.ljust(400, b"0") + "広島".encode("cp932").ljust(6, b" ")


def test_fan_ki_and_lady():
    lines = [_fan_line(3000 + i * 10, 40 + i // 3, 2 if i % 7 == 0 else 1) for i in range(200)]
    out = fan.parse_fan(b"\r\n".join(lines))
    assert out["3000"]["ki"] == 40 and out["3990"]["ki"] == 40 + 99 // 3
    assert out["3000"].get("lady") and not out["3010"].get("lady")
    assert out["3000"]["name"].startswith("山田") and out["3000"]["win"] == 5.5
    # 期がばらばら（登番と合わない）なら入れない
    bad = [_fan_line(3000 + i * 10, (i * 37) % 120 + 1, 1) for i in range(200)]
    assert "ki" not in fan.parse_fan(b"\r\n".join(bad))["3000"]


def test_racer_search_and_fav(tmp_path):
    _, files = _site(tmp_path)
    page = files["racer/index.html"]
    assert 'id="sx-data"' in page and "search.js" in page and 'id="racer-directory"' in page
    data = json.loads(re.search(r'<script id="sx-data" type="application/json">(.*?)</script>', page, re.S).group(1))
    assert len(data["racers"]) > 1000 and data["date"] == "20260925"
    fav = json.loads(files["fav-today.json"])
    assert fav["racers"] and all(x[2].startswith("race/20260925/") for v in fav["racers"].values() for x in v)
    assert 'class="fav-btn"' in files["racer/4872.html"] and 'id="fav-today"' not in files["index.html"]


def test_ex_counts_and_meet(tmp_path, monkeypatch):
    from scraper import history
    E = [[f, f"40{f}0", f, 15, "", f, 670 + (f > 2) * f, None] for f in range(1, 7)]
    c = history.ex_counts([["20260920", "01", 1, "逃げ", "", 0, 0, 1, "", 0, 0, E]])
    assert c["4010"] == [1, 1] and c["4020"] == [1, 1] and c["4030"] == [1, 0]   # 同タイム1位は両方1位
    s, files = _site(tmp_path)
    rl = {b["frame"]: b for b in json.loads((sitegen.DATA / "races" / "20260925" / "0112.json").read_text(encoding="utf-8"))["racelist"]["boats"]}
    t = rl[1]["toban"]
    rec = lambda d, jcd, x: [d, jcd, 1, "", "", 0, 0, 1, "", 0, 0, [[1, t, 1, 15, "", 1, x, None]]]
    # 9/24・9/23 は今節、9/20（3日あき）と別の場は入れない
    s._mx = None
    monkeypatch.setattr(sitegen, "load_all", lambda since: [rec("20260924", "01", 680), rec("20260923", "01", 690),
                                                           rec("20260920", "01", 600), rec("20260924", "02", 600)])
    m = s.meet_ex("20260925", "01", t, 12)
    assert m and m[1] == 2 and abs(m[0] - 6.85) < 1e-9
    assert s.meet_ex("20260925", "01", t, 1)[1] == 2   # 当日の展示は、そのレースより前の分だけ
    s.exs = {t: [100, 31]}
    race = json.loads((sitegen.DATA / "races" / "20260925" / "0112.json").read_text(encoding="utf-8"))
    tab = s.ex_tab("20260925", "01", 12, race, race["prediction"])
    assert "31%" in tab and "スタート展示" in tab
    assert 'data-label="今節平均"' not in tab  # 今節平均は節間タブへ移動
    page = files["race/20260925/kiryu-12.html"]
    assert 'data-t="tenji"' in page and "このコースの成績" in page


def test_coursest():
    from scraper import coursest
    wm = {"01": {"offset": 0}}
    # 対応表のずれ0：東（アイコン5＝右向き）は追い風、西は向かい風、2m以下は弱い
    assert coursest.hist_wind("01", "東", 5, wm) == "追い風" and coursest.hist_wind("01", "西", 5, wm) == "向かい風"
    assert coursest.hist_wind("01", "北", 5, wm) == "横風" and coursest.hist_wind("02", "東", 1, wm) == "弱い"
    assert coursest.hist_wind("02", "東", 5, wm) is None
    E = [[f, f"40{f}0", f, 10 + f, "F" if f == 6 else "", f, 670, None] for f in range(1, 7)]
    j = coursest.build([["20260920", "01", 1, "逃げ", "東", 5, 4, 1, "", 0, 0, E]], wm)
    assert j["r"]["4010"]["1"]["w追い風"] == [1, 1, 1, 11, 1] and j["r"]["4010"]["1"]["h1"][0] == 1
    assert j["r"]["4060"]["6"]["a"] == [1, 0, 0, 0, 0]          # F は ST に入れない
    assert j["all"]["1"]["v01"][0] == 1


def test_race_og_image(tmp_path):
    s, files = _site(tmp_path)
    assert "og/20260925/kiryu-12.png" in s.bins and s.bins["og/20260925/kiryu-12.png"][:4] == b"\x89PNG"
    assert 'og/20260925/kiryu-12.png"' in files["race/20260925/kiryu-12.html"]


def test_share_texts(tmp_path):
    from scraper import share
    assert share.weight("あa https://example.com/very/long/path") == 2 + 1 + 1 + 23
    vs = [{"name": "桐生", "jcd": "01", "races": [{"rno": i, "deadline": f"1{i % 10}:00", "level": i % 4, "confidence": "本命",
                                                  "honmei": ["1-2-3"]} for i in range(1, 13)]}]
    t = share.morning("20261008", vs, "https://teilog.pages.dev/")
    assert share.weight(t) <= 280 and "【10/8(木) AI予想】" in t and "必ず" not in t
    h = {"20260929": {"races": 10, "hits": 4, "invest": 1000, "return": 800, "best": [{"venue": "桐生", "rno": 1, "combo": "1-2-3", "payout": 5000, "jcd": "01"}]},
         "20261005": {"races": 5, "hits": 1, "invest": 500, "return": 100}}
    ws = share.weeks(h, "20261008", 2)
    assert ws[0][0] == "20260928" and ws[0][2]["races"] == 10 and len(ws) == 1 and share.weight(share.week_text(*ws[0], "u")) <= 280
    s, files = _site(tmp_path)
    assert "share.html" in files and "weekly.html" in files and "twitter.com/intent/tweet" not in files["race/20260925/kiryu-12.html"]


def test_grade_page(tmp_path):
    s, files = _site(tmp_path)
    assert "grade.html" in files and "今日は重賞の開催がありません" in files["grade.html"]
    s.idx["venues"][0]["grade"] = "G1"
    s.grade_page()
    assert "今日のG1 結果" in s.files["grade.html"] and 'href="/race/20260925/kiryu-12' in s.files["grade.html"]
    r = s.idx['venues'][0]['races'][0]
    r.update(result='1-3-2', payout=2460, honmei=['6-5-4'], confidence='本命')
    s.grade_page()
    grade = s.files['grade.html']
    assert '24.6倍' in grade and '確定オッズ' in grade
    assert '<th>本線</th>' not in grade and 'AIの見込み' not in grade
    assert 'class="grade-results-table"' in grade
    assert "今日の重賞" in s.grade_banner(sitegen.Page("index.html"))
    brief=s.grade_banner(sitegen.Page('index.html'))
    assert 'img/grades/g1.png' in brief and '#grade-01' in brief and 'class="grade-brief-row"' in brief
    assert 'class="panel"' not in brief and '重賞レースだけの予想まとめ' not in brief
    assert 'id="grade-01"' in s.files['grade.html']


def test_buffs_and_ai_block(tmp_path):
    parts = {"展示タイム": 0.45, "モーター": 0.2, "選手のコース別成績": 0.2, "当地勝率": 0.09, "平均ST": -0.2}
    bf = sitegen.buffs(parts)
    assert bf[0] == ("展示", 2) and ("モーター", 1) in bf and ("スタート", -1) in bf
    s, files = _site(tmp_path)
    page = files["race/20260925/kiryu-12.html"]
    assert "AIの見立て" in page and 'class="ai1"' in page
    p = {"stage": "直前", "boats": [{"frame": 1, "course": 1, "p_win": 0.5, "p_top2": 0.7, "p_top3": 0.8, "parts": parts}]}
    html = s.ai_block(p, {1: "山田 太郎"})
    # ▲4つ以上は「全部のせ」の表示のまま。金・銀とは別（2026-12-12 から金・銀は ▲モーター＋▲展示 だけで決める）
    assert "全部のせ（▲4つ以上）" in html and "金バフ・全部のせ" not in html
    assert 'tier-tag">銀バフ' in html    # ▲モーター＋▲▲展示、級が分からない1コース
    p["boats"][0]["class"] = "A1"
    assert "銀バフ" not in s.ai_block(p, {1: "山田 太郎"}).split("<p class=")[0]    # 1コースのA1には付けない
    T = sitegen.buff_tier
    assert T([("モーター", 2), ("展示", 1)]) == "gold" and T([("モーター", 1), ("展示", 2)]) == "silver"
    assert T([("モーター", 1), ("得意コース", 2)]) is None and T([("展示", 2)]) is None
    assert T([("モーター", 2), ("得意コース", 2), ("得意場", 2), ("スタート", 2)]) is None    # 得意コース・得意場・スタートは数えない
    assert T([("モーター", 2), ("展示", 2)], 1, "A1") is None and T([("モーター", 2), ("展示", 2)], 1, "A2") == "gold" and T([("モーター", 2), ("展示", 2)], 2, "A1") == "gold"
    assert T([("モーター", 1), ("展示", 1), ("スタート", -1)], 3, "B1") == "silver"
    from scraper import share
    t = share.buff_all([("桐生", 1, "10:00", 1, 1, ["展示", "モーター", "得意コース", "得意場"])], "u")
    assert share.weight(t) <= 280 and "1号艇" in t


def test_arechu_shown_on_race_and_top(tmp_path):
    s, _ = _site(tmp_path)
    p = tmp_path / "data" / "races" / "20260925" / "0112.json"
    race = json.loads(p.read_text(encoding="utf-8"))
    for b in race["racelist"]["boats"]:        # 1号艇A1で外との差が小さい
        b["class"] = "A1" if b["frame"] == 1 else "B1"
        b["nat_win"] = 6.0 if b["frame"] == 1 else 5.6
    race["before"]["weather"] = {"wave_cm": 5, "wind_speed": 4}
    for b in race["before"]["boats"]:
        b["exhibit_time"] = 6.9 if b["frame"] == 1 else 6.75
    race.pop("primary_slip", None)
    race.pop("result", None)
    # 厳選に当てはまらない荒れ注意：注意だけで、荒れ用の買い目は出さない
    block = s.arechu_block(race, sitegen.Page("race/20260925/x.html"))
    assert "荒れ注意" in block and "本線・押さえ" in block and "厳選" not in block and "pick-tickets" not in block
    # 厳選荒れレース：理由（総評）とプレミアムへの案内、台帳の成績
    head = sitegen.arechu.from_race(race)["head"]
    race["arechu_pick"] = {"head": head, "reasons": [{"frame": 1, "name": "谷津 幸宏", "class": "A1", "p_win": 0.29, "grade": "D", "role": "in"}]}
    race["primary_slip"] = {"policy": "single_slip_v1", "kind": "ana", "source": "arechu", "tickets": sitegen.arechu.from_race(race)["tickets"]}
    p.write_text(json.dumps(race, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "data" / "arechu_pick.json").write_text(json.dumps({"races": {"x": {"date": "20260924", "hit": True, "invest": 1200, "return": 3000}}}), encoding="utf-8")
    s._arechu_rec = None
    block = s.arechu_block(race, sitegen.Page("race/20260925/x.html"))
    assert "PICK UP" in block and "AI 29%" in block and "総評D" in block and "プレミアムとは" in block and "回収250%" in block
    assert "20歳未満" in block and "のめり込み" in block
    for r in s.idx["venues"][0]["races"]:
        r.pop("result", None)
    s._arechu = None
    top = s.arechu_top(sitegen.Page("index.html"))
    assert "PICK UP" in top and "pu-row" in top and "まだなし" not in top and "総評" not in top
    race["racelist"]["boats"][0]["class"] = "B1"
    assert s.arechu_block(race) == ""
    # 厳選が無い日は「まだなし」だけ
    s._arechu = []
    assert "まだなし" in s.arechu_top(sitegen.Page("index.html"))
    # 4件以上は3件だけ出して「ほか◯件」
    item = ("10:00", {"jcd": "01", "name": "桐生"}, {"rno": 1, "deadline": "10:00"}, {"head": 3, "reasons": []}, False)
    s._arechu = [item] * 5
    top = s.arechu_top(sitegen.Page("index.html"))
    assert top.count("pu-row") == 3 and "ほか2件 →" in top
    # 行の左は艇番カラーの「③頭」チップ（選手名・根拠はトップに出さない）
    assert top.count('<span class="pu-head bt3"><b>3</b><small>頭</small></span>') == 3


def test_course_swap_block_is_closed_and_keeps_the_entry_table(tmp_path):
    """進入の入れ替えは閉じたボタンだけを足す。出走表そのものは変えない。"""
    import re
    s, files = _site(tmp_path)
    html = next(v for k, v in (files if isinstance(files, dict) else s.files).items() if k.startswith("race/"))
    assert '<details class="course-swap" data-course-swap><summary>進入を入れ替えて見る</summary>' in html
    assert '<details class="course-swap" data-course-swap open' not in html
    table = re.search(r'<table class="rl-tbl".*?</table>', html, re.S).group(0)
    assert len(re.findall(r'<tr class="b\d[^"]*" data-frame=', table)) == 6 and "course-swap" not in table
    data = json.loads(re.search(r'<script type="application/json" class="course-swap-data">(.*?)</script>', html, re.S).group(1))
    assert [b["f"] for b in data] == [1, 2, 3, 4, 5, 6]
    assert sorted(b["k"] for b in data) == [1, 2, 3, 4, 5, 6]
    for b in data:
        for row in b["c"].values():
            assert len(row) == 6 and row[0] > 0 and row[1] + row[2] + row[3] <= row[0]
    assert "買い目・バフは元の進入が前提です。" in html


def test_premium_note_url_is_the_live_membership_and_reaches_the_lock_screen(tmp_path):
    """note メンバーシップ（艇ろぐPREMIUM、2026-12-16 公開）の URL を、本物の設定のままロック画面に渡す。"""
    import json as _json
    feats = _json.loads((Path(sitegen.__file__).with_name('features.json')).read_text(encoding='utf-8'))
    url = 'https://note.com/teilog_pre/membership'
    assert feats['premium_note_url'] == url and sitegen.PREMIUM_NOTE_URL == url
    s, files = _site(tmp_path)
    race = next(v for k, v in s.files.items() if k.startswith('race/') and 'data-premium-gate="race"' in v)
    for page in (s.files['premium.html'], race):
        assert f'data-note-url="{url}"' in page
    js = (Path(sitegen.__file__).resolve().parent.parent / 'site/premium-gate.js').read_text(encoding='utf-8')
    assert "'noteメンバーシップのご案内はこちら'" in js and 'root.dataset.noteUrl' in js


def test_premium_tab_follows_the_flag_and_shows_no_numbers_before_the_gate(tmp_path, monkeypatch):
    """プレミアムタブは表示フラグで出し分ける（2026-12-07 から出す）。ページ自体には評価の数字を書かない。"""
    import json as _json
    feats = _json.loads((Path(sitegen.__file__).with_name('features.json')).read_text(encoding='utf-8'))
    # note のURLは開設後にオーナーが入れる。空（ボタンなし）か https:// で始まるURLだけ（入れても CI が落ちないように）
    assert feats['premium_tab'] is True and (feats['premium_note_url'] == '' or feats['premium_note_url'].startswith('https://'))
    assert 'password' not in _json.dumps(feats).lower().replace('teilog_premium_password', '')
    monkeypatch.setattr(sitegen, 'PREMIUM_TAB', False)
    s, files = _site(tmp_path / 'off')
    html = next(v for k, v in s.files.items() if k.startswith('race/'))
    assert 'data-t="premium"' not in html and 'data-p="premium"' not in html and 'premium-gate.js' not in html
    monkeypatch.setattr(sitegen, 'PREMIUM_TAB', True)
    monkeypatch.setattr(sitegen, 'PREMIUM_NOTE_URL', '')                  # 未設定のときの形（本物の設定値には寄らない）
    s, files = _site(tmp_path / 'on')
    html = next(v for k, v in s.files.items() if k.startswith('race/'))
    assert 'data-t="premium"' in html and 'data-premium-gate="race"' in html and 'premium-gate.js' in html
    assert 'premium.js' not in html                                    # マイノート（Googleログイン）とは別
    tab = html[html.index('data-p="premium"'):]
    tab = tab[:tab.index('</div>\n<script')]
    assert not re.search(r'data-grade|>[SABCD]<', tab)                 # ロック中は評価を出さない
    assert 'data-note-url' not in tab                                  # URL 未設定ならリンクを出さない
    prem = s.files['premium.html']
    assert 'data-premium-gate="motors"' in prem and 'premium-gate.js' in prem and 'premium.js' not in prem
    gate = prem[prem.index('data-premium-gate="motors"'):]
    gate = gate[:gate.index('</section>')]
    assert not re.search(r'data-grade|>[SABCD]<', gate)
    assert '20歳未満' in prem and 'のめり込み' in prem
    assert '毎晩、前日分まで更新' in prem and '江戸川は公式の数字が展示タイムだけのため、展示のみです。' in prem   # 取れない項目を全場対応と読ませない
    assert 'id="premium-chart" data-premium-chart' in s.files['mynote.html'] and 'premium.js' in s.files['mynote.html']
    # note の案内 URL は設定値だけで差し替わる
    monkeypatch.setattr(sitegen, 'PREMIUM_NOTE_URL', 'https://note.com/example/membership')
    s, files = _site(tmp_path / 'note')
    assert 'data-note-url="https://note.com/example/membership"' in s.files['premium.html']
    js = (Path(sitegen.__file__).resolve().parent.parent / 'site/premium-gate.js').read_text(encoding='utf-8')
    for text in ('ここから先はプレミアムです',
                 'プレミアム版モーター相場（展示・直線・総合・まわり足のS〜D評価。江戸川は展示のみ）、各レースのモーター評価、マイノートの収支グラフが見られます。',
                 '江戸川は公式の数字が展示タイムだけのため、展示のみの評価です。',
                 '月額500円。お支払いはnoteメンバーシップで受け付けています。参加すると、メンバー限定記事で今月のパスワードが確認できます。',
                 'noteメンバーシップのご案内はこちら'):
        assert text in js
    assert '場ごと' not in js and '買い目別' not in js                 # まだ無い画面は約束しない


def test_venue_title_sitemap_and_racer_links(tmp_path):
    """場ページのタイトル、サイトマップの正規URL、選手ページ間のリンク。"""
    import re
    from scraper.public_urls import public_url
    s, files = _site(tmp_path)
    files = files if isinstance(files, dict) else s.files
    title = re.search(r'<title>(.*?)</title>', files['venue/edogawa.html']).group(1)
    assert title == '江戸川競艇場 1コース勝率・モーター・今日の予想｜艇ろぐ'
    venue_html = files['venue/edogawa.html']
    assert '<h1>江戸川競艇場 <small>今日の予想・結果</small></h1>' in venue_html and '江戸川競艇場の水面の特徴とコース別1着率</h2>' in venue_html
    desc = re.search(r'<meta name="description" content="(.*?)">', venue_html)[1]
    og = re.search(r'<meta property="og:title" content="(.*?)">', venue_html)[1]
    assert og == title and desc.startswith('江戸川競艇場（ボートレース江戸川）の') and '0.0%' not in desc
    motor_html = files['venue/edogawa-motor.html']
    assert re.search(r'<title>(.*?)</title>', motor_html)[1] == '江戸川 モーター 2連対率一覧｜江戸川競艇場｜艇ろぐ'
    assert '<h1>江戸川のモーター一覧（2連対率順）</h1>' in motor_html and 'href="/venue/edogawa"' in motor_html
    assert re.search(r'<title>(.*?)</title>', files['motor.html'])[1] == '競艇モーター相場 2連対率 全24場一覧｜艇ろぐ'
    assert '<h1>競艇モーター 2連対率 全24場一覧</h1>' in files['motor.html']
    pages = {public_url('/' + k) for k in files if k.endswith('.html')}
    urls = [u for k, v in files.items() if k.startswith('sitemap-') for u in re.findall(r'<loc>https://[^/]+(/[^<]*)</loc>', v)]
    assert urls and not any(u.endswith('.html') for u in urls), 'Sitemap lists only canonical URLs'
    assert all(u in pages for u in urls), 'Every sitemap URL is a generated page'
    racer = next(v for k, v in files.items() if re.fullmatch(r'racer/\d{4}\.html', k) and v.count('racer-neighbors') == 2)
    assert '支部の選手' in racer and '期（同期）の選手' in racer
    assert '今日出走する選手' in files['racer/index.html'] or '勝率の高い選手' in files['racer/index.html']


def test_race_page_shows_final_odds_after_result(tmp_path):
    s, files = _site(tmp_path)
    race = json.loads((tmp_path / 'data/races/20260925/0112.json').read_text(encoding='utf-8'))
    main = race['prediction']['bets']['main'][0]['combo']
    j = sitegen.COMBO_LIST.index(main)
    pre, fin = [11.1] * 120, [99.9] * 120
    race['odds_pre'] = {'at': '20:30', 'v': pre, 'ex': {}}

    def live(html):
        return json.loads(re.search(r'window.__RACE__=(\{.*?\});</script>', html).group(1))

    # 締切前：今までどおり締切前オッズ（取得時刻つき）
    s.race_page('20260925', '01', dict(race))
    html = s.files['race/20260925/kiryu-12.html']
    assert '11.1倍' in html and 'オッズ 20:30時点' in html and '・確定オッズ' not in html
    assert live(html)['odds'][j] == 11.1 and live(html)['odds_final'] is False
    # 確定オッズがあっても、結果が出るまでは締切前オッズのまま
    s.race_page('20260925', '01', dict(race, odds_final=fin))
    assert 'オッズ 20:30時点' in s.files['race/20260925/kiryu-12.html']
    # 終わったレース：確定オッズで表示し、「確定」と分かる表記を付ける
    done = dict(race, odds_final=fin, result=parse.parse_result(fx.RESULT))
    s.race_page('20260925', '01', done)
    html = s.files['race/20260925/kiryu-12.html']
    assert '99.9倍' in html and '・確定オッズ' in html and 'オッズ 20:30時点' not in html
    assert live(html)['odds'][j] == 99.9 and live(html)['odds_final'] is True
    # 採用予想（primary_slip）の見出しにも付く
    s.race_page('20260925', '01', dict(done, primary_slip={'kind': 'standard', 'final': True, 'tickets': [main]}))
    assert '1点・確定・確定オッズ' in s.files['race/20260925/kiryu-12.html']
    # 表示だけ。保存している締切前オッズ（買い目の計算の入力）は変えない
    assert done['odds_pre']['v'] == pre
    pick = (Path(__file__).resolve().parent.parent / 'site/pick.js').read_text(encoding='utf-8')
    assert 'R.odds_final ? "確定"' in pick and 'if (R.odds_final) return;' in pick


def test_race_page_shows_early_odds_until_odds_pre(tmp_path):
    s, files = _site(tmp_path)
    race = json.loads((tmp_path / 'data/races/20260925/0112.json').read_text(encoding='utf-8'))
    race.pop('odds_pre', None); race.pop('odds_final', None); race.pop('result', None)
    main = race['prediction']['bets']['main'][0]['combo']
    j = sitegen.COMBO_LIST.index(main)
    early = {'at': '09:05', 'v': [22.2] * 120, 'ex': {}}

    def live(html):
        return json.loads(re.search(r'window.__RACE__=(\{.*?\});</script>', html).group(1))

    # odds_pre が無い朝：odds_early を時刻つきで出す
    assert sitegen.Site.shown_odds(dict(race, odds_early=early)) is early
    s.race_page('20260925', '01', dict(race, odds_early=early))
    html = s.files['race/20260925/kiryu-12.html']
    assert '22.2倍' in html and 'オッズ 09:05時点' in html
    assert live(html)['odds'][j] == 22.2 and live(html)['odds_at'] == '09:05' and live(html)['odds_final'] is False
    # 締切35分前からは odds_pre を優先
    pre = {'at': '20:30', 'v': [11.1] * 120, 'ex': {}}
    assert sitegen.Site.shown_odds(dict(race, odds_early=early, odds_pre=pre)) is pre
    s.race_page('20260925', '01', dict(race, odds_early=early, odds_pre=pre))
    html = s.files['race/20260925/kiryu-12.html']
    assert '11.1倍' in html and 'オッズ 20:30時点' in html and '09:05' not in html
    # 発売前の公式ページは全部 0.0。それしか無いときは数字の無い表を出さない（2026-12-20 大村12R が朝の「-」のままだった）
    zero = {'at': '07:17', 'v': [0.0] * 120, 'ex': {}}
    assert sitegen.Site.shown_odds(dict(race, odds_early=zero)) == {}
    s.race_page('20260925', '01', dict(race, odds_early=zero))
    html = s.files['race/20260925/kiryu-12.html']
    assert '07:17時点' not in html and live(html)['odds'] is None
    # 終わったレースは確定オッズ
    done = dict(race, odds_early=early, odds_final=[99.9] * 120, result=parse.parse_result(fx.RESULT))
    assert sitegen.Site.shown_odds(done)['final'] is True


def test_result_table_column_never_grows_past_panel_on_mobile():
    # 結果表と払戻は同じ1列に積む。列は panel の幅で止め（minmax(0,1fr)）、3連単の「○番人気」は次の行に回す
    css = (Path(__file__).resolve().parent.parent / 'site/style.css').read_text(encoding='utf-8')
    mobile = re.search(r'@media \(max-width:720px\)\{\.rres\{([^}]*)\}(.*?)\}\n', css, re.S)
    assert mobile and 'grid-template-columns:minmax(0,1fr)' in mobile.group(1)
    assert '.rpay>span:last-child{grid-column:1/-1' in mobile.group(2)
    assert '.rpay>span:last-child:empty{display:none}' in mobile.group(2)


def _absent_5(html, tag):
    """5つ目の選手の行（5号艇）に、公式と同じ is-miss を付ける"""
    parts = html.split(tag)   # parts[5] が5号艇の行
    return tag.join(parts[:5]) + tag.replace('class="', 'class="is-miss ') + tag.join(parts[5:])


def test_absent_boat_is_marked_and_left_out_of_the_prediction(tmp_path):
    rl_html = _absent_5(fx.racelist_html(), '<tbody class=" is-fs12">')
    bi_html = _absent_5(fx.beforeinfo_html(), '<tbody class="is-fs12 ">')
    rl, bi = parse.parse_racelist(rl_html), parse.parse_beforeinfo(bi_html)
    # 公式の行の is-miss だけで決める。ほかの艇には何も付かない
    assert [b["frame"] for b in rl["boats"] if b.get("absent")] == [5]
    assert [b["frame"] for b in bi["boats"] if b.get("absent")] == [5]
    assert all("absent" not in b for b in parse.parse_racelist(fx.racelist_html())["boats"])
    p = P.predict("01", {"boats": rl["boats"]}, bi)
    b5 = next(b for b in p["boats"] if b["frame"] == 5)
    assert b5["absent"] and b5["p_win"] == 0 and b5["p_top3"] == 0
    assert abs(sum(b["p_win"] for b in p["boats"]) - 1) < 0.01
    from scraper import odds as O
    assert all(v == 0 for k, v in zip(O.COMBOS, p["p3"]) if "5" in k)
    bets = [x["combo"] for k in ("main", "sub", "ana") for x in (p.get("bets") or {}).get(k) or []]
    assert bets and not any("5" in c for c in bets)
    assert "5" not in p["marks"]
    assert not any(s["frame"] == 5 for s in p.get("specialists") or [])
    # 欠場の無いレースは今までどおり
    q = P.predict("01", {"boats": parse.parse_racelist(fx.racelist_html())["boats"]}, parse.parse_beforeinfo(fx.beforeinfo_html()))
    assert all("absent" not in b for b in q["boats"]) and next(b for b in q["boats"] if b["frame"] == 5)["p_win"] > 0
    # レースページ：行を薄く・打ち消し線・欠場バッジ。ほかの行はそのまま
    race = {"date": "20260925", "jcd": "01", "venue": "桐生", "rno": 12, "deadline": "20:35", "racelist": {"boats": rl["boats"]}, "before": bi, "prediction": p}
    s, files = _site(tmp_path)
    s.race_page("20260925", "01", race)
    html = s.files["race/20260925/kiryu-12.html"]
    assert html.count('<tr class="b5 is-absent"') == 1 and html.count(' is-absent"') == 2 and html.count('absent-tag">欠場') >= 1 and "<s>" in html  # 出走表の行とAIの見立ての行
    assert sitegen.absent_frames(race) == {5}
    assert sitegen.absent_frames({"result": {"order": [{"place": "欠", "frame": 3}]}}) == {3}
    ai = s.ai_block(p, {b["frame"]: b["name"] for b in rl["boats"]})
    assert ai.count("is-absent") == 1 and "欠場" in ai


def test_odds_list_page_shows_top3_before_deadline_and_links(tmp_path):
    from scraper.odds import COMBOS
    s, files = _site(tmp_path)
    page = files["odds.html"]
    head = page[:page.index("</head>")]
    # Search Console のクエリ（競艇オッズ一覧・オッズ表・本日開催・単勝オッズ・予想オッズ）に合わせた title と説明
    assert "<title>今日の競艇オッズ一覧｜本日開催の全場 3連単・単勝オッズ表｜艇ろぐ</title>" in head
    desc = re.search(r'name="description" content="([^"]+)"', head)[1]
    assert all(k in desc for k in ("競艇", "本日開催", "オッズ一覧", "3連単", "単勝オッズ", "AI予想"))
    assert "<h1>今日の競艇オッズ一覧</h1>" in page and "最終更新 20:00" in page
    assert '<section class="rcard panel" id="kiryu">' in page              # 場ページから #kiryu で飛べる
    # オッズがまだ無い締切前のレースは「オッズ発売前」、行はレースページへ
    assert 'href="/race/20260925/kiryu-12#odds"' in page and "オッズ発売前" in page and "本日開催 1場・締切前 1R" in page
    # 表示の順は既存どおり：締切35分前からの odds_pre → 朝の odds_early。人気上位3つを安い順に
    race = s.day_races["20260925"][0]
    early = [500.0] * 120
    early[COMBOS.index("1-2-3")] = 4.2
    race["odds_early"] = {"at": "07:10", "v": early}
    s.odds_page()
    p = s.files["odds.html"]
    assert "07:10時点" in p and "4.2" in p
    pre = [300.0] * 120
    for c, x in (("2-1-3", 9.9), ("1-2-3", 3.1), ("1-3-2", 6.5), ("1-2-4", 12.0)):
        pre[COMBOS.index(c)] = x
    race["odds_pre"] = {"at": "19:58", "v": pre}
    s.odds_page()
    p = s.files["odds.html"]
    row = p[p.index("<tbody>"):p.index("</tbody>")]
    assert "19:58時点" in row and "07:10" not in row and "20:35締切" in row
    assert [m for m in re.findall(r'<b class="num">([\d.,]+)</b>', row)] == ["3.1", "6.5", "9.9"]
    assert row.index(sitegen.combo("1-2-3")) < row.index(sitegen.combo("1-3-2")) < row.index(sitegen.combo("2-1-3"))
    assert 'class="owin"' not in row                                         # 単勝がまだ無いときは行を出さない
    # 単勝（1〜6号艇）：同じレースの下の行。値の無い艇（欠場など）は「-」
    race["win_odds"] = {"at": "19:57", "v": [1.5, 4.0, 8.2, None, 22.1, 35.0]}
    s.odds_page()
    p = s.files["odds.html"]
    row = p[p.index("<tbody>"):p.index("</tbody>")]
    assert 'class="owin"' in row and "19:57" in row
    assert re.findall(r'<b class="num wv(?: sub)?">([^<]+)</b>', row) == ["1.5", "4.0", "8.2", "-", "22.1", "35.0"]
    assert [m for m in re.findall(r'<b class="num">([\d.,]+)</b>', row)] == ["3.1", "6.5", "9.9"]   # 3連単の数はそのまま
    # 発売前（全部0）は出さない
    race["win_odds"] = {"at": "07:00", "v": [0.0] * 6}
    s.odds_page()
    assert 'class="owin"' not in s.files["odds.html"]
    race["win_odds"] = {"at": "19:57", "v": [1.5, 4.0, 8.2, None, 22.1, 35.0]}
    line = s.race_win_line(race)                                             # レースのページ：出走表の下に同じ一列
    assert "単勝オッズ" in line and "19:57時点" in line and line.count('class="wo"') == 6
    assert s.race_win_line({**race, "result": {"finished": True}}) == ""    # 終わったレースは出さない（払戻は結果に）
    # 締切を過ぎた・結果の出たレースは載せない（払戻金一覧へ）
    s.now = s.now.replace(hour=20, minute=40)
    s.odds_page()
    assert "締切前のレースはありません" in s.files["odds.html"] and 'href="/results"' in s.files["odds.html"]
    # 入口：トップ（まもなく締切の横）と払戻金一覧。サイトマップ
    assert 'href="/odds"' in files["index.html"] and 'href="/odds"' in files["results.html"]
    assert "/odds</loc>" in files["sitemap-pages.xml"]
    # 全ページの下の案内からも /odds へ（場・選手・レースのページにも入る）
    for k in ("venue/kiryu.html", "race/20260925/kiryu-12.html", "results.html"):
        assert '<a href="/odds">今日の競艇オッズ一覧</a>' in files[k], k
    assert next(v for k, v in files.items() if re.fullmatch(r'racer/\d{4}\.html', k)).count('href="/odds"') >= 1
    # 払戻金一覧のタイトル・説明に「確定オッズ」
    rh = files["results.html"][:files["results.html"].index("</head>")]
    assert "確定オッズ" in re.search(r"<title>([^<]+)", rh)[1] and "確定オッズ" in re.search(r'name="description" content="([^"]+)"', rh)[1]

def test_venue_and_racer_pages_link_each_other_and_past_races_skip_the_st_page(tmp_path):
    """場ページ→その場のモーター一覧・今日のオッズ・結果、選手ページ→出走レース・場ページ。
    「本番STの目安」ページは今日の分だけあるので、過去のレースからは張らない（リンク切れ防止）。"""
    import copy
    s, files = _site(tmp_path)
    venue = files["venue/kiryu.html"]
    nav = venue[venue.index('<nav class="home-pills" aria-label="桐生のページ">'):]
    nav = nav[:nav.index('</nav>')]
    for href in ('/venue/kiryu-motor', '/odds#kiryu', '/results#kiryu'):
        assert f'href="{href}"' in nav, href
    assert '<section class="rcard panel" id="kiryu">' in files["results.html"]
    # 今日開催のない場は、モーター一覧だけ
    off = files["venue/edogawa.html"]
    nav = off[off.index('<nav class="home-pills" aria-label="江戸川のページ">'):]
    assert 'href="/venue/edogawa-motor"' in nav[:nav.index('</nav>')] and 'href="/odds#edogawa"' not in nav[:nav.index('</nav>')]
    # 選手ページ：今日の出走に場ページとレース、場別成績の場名から場ページへ
    racer = next(v for k, v in files.items() if re.fullmatch(r'racer/\d{4}\.html', k) and 'href="/race/20260925/kiryu-12"' in v)
    assert '<a href="/venue/kiryu">桐生</a> <a href="/race/20260925/kiryu-12">12R</a>' in racer
    title = re.search(r'<title>(.*?)</title>', racer)[1]
    assert re.fullmatch(r'\S+ 1コース勝率・コース別成績｜艇ろぐ', title)        # 選手名は字間スペースなし
    name = title.split(' ')[0]
    assert f'<div class="rd-name"><h1>{name}</h1><button' in racer and f'{name}のコース別成績' in racer
    rdesc = re.search(r'<meta name="description" content="(.*?)">', racer)[1]
    assert rdesc.startswith(name) and '0.0%（' not in rdesc and '%（直近1年・0走）' not in rdesc
    # 場ページの今日のレース：選手名から選手ページへ
    assert re.search(r'<ul class="names"><li>.*?<span><a href="/racer/\d{4}">', files['venue/kiryu.html'])
    from scraper.racer_views import stats_table
    table = stats_table({'01': {'n': 3, 'places': [1, 1, 0, 0, 0, 1], 'st': None, 'st_n': 0, 'f': 0, 'l': 0}},
                        lambda j: '桐生', lambda j: '../venue/kiryu.html')
    assert '<a href="../venue/kiryu.html">桐生</a>' in table
    js = (Path(sitegen.__file__).resolve().parent.parent / 'site/racer.js').read_text(encoding='utf-8')
    assert "data.root+'venue/'+data.slugs[j]" in js                      # 期間を切りかえてもリンクを残す
    # 今日のレースは「本番STの目安」へ張る。過去のレースは張らない
    today = files["race/20260925/kiryu-12.html"]
    assert 'href="/race/20260925/kiryu-12-st"' in today and "race/20260925/kiryu-12-st.html" in files
    race = copy.deepcopy(s.day_races["20260925"][0])
    race["date"] = "20260924"
    s.race_page("20260924", "01", race)
    past = s.files["race/20260924/kiryu-12.html"]
    assert "スタート展示" in past and not re.search(r'href="[^"]*-st"', past) and "本番STの目安" not in past


def test_top_venue_grid_keeps_official_order(tmp_path):
    # トップの開催場グリッド：開催中・本日終了・中止・開催なしに関係なく、公式の場番号順（01桐生〜24大村）
    s, files = _site(tmp_path)
    kiryu = s.idx["venues"][0]
    done = dict(kiryu, races=[dict(r, result={"order": [1, 2, 3]}) for r in kiryu["races"]])
    live = lambda jcd, name: dict(kiryu, jcd=jcd, name=name, races=[dict(r, deadline="20:50") for r in kiryu["races"]])
    s.idx["venues"] = [done, live("05", "多摩川"), dict(live("09", "津"), cancelled=True), live("12", "住之江")]
    s.index_page()
    main = s.files["index.html"]
    names = re.findall(r'<a class="vt [^"]*" href="[^"]+"><b>([^<]+)</b>', main[main.index('id="held-races"'):])
    assert names == [sitegen.VENUES[j]["name"] for j in sorted(sitegen.VENUES)]
    assert names[0] == "桐生" and names[-1] == "大村" and len(names) == 24
    # 開催中かどうかは並びではなく見た目（開催中は vt on、開催なしは vt off）
    assert re.search(r'<a class="vt on[^"]*" href="/venue/tamagawa"', main) and re.search(r'<a class="vt off" href="/venue/toda#next-meeting"', main)


def test_race_tabs_two_rows_summary_and_analysis_order(tmp_path):
    """2026-12-23 タブ再編：要約帯・2段タブ（出走表／解析／展示／オッズ／結果／プレミアム）・素の出走表・解析タブの並び。"""
    import re
    s, files = _site(tmp_path)
    files = files if isinstance(files, dict) else s.files
    html = files['race/20260925/kiryu-12.html']
    tabs = re.findall(r'<button data-t="(\w+)" role="tab">([^<]+)', html)
    assert [t for t, _ in tabs][:5] == ['yoso', 'kaiseki', 'tenji', 'odds', 'kekka']
    assert [x.strip() for _, x in tabs][:2] == ['出走表', '解析'] and (not sitegen.PREMIUM_TAB or tabs[5] == ('premium', 'プレミアム'))
    assert 'class="rtabs race-tabs rt2"' in html
    # 要約帯はタブの上。AI本命の％は予想の1着確率の最大（欠場は除く）。荒れ度は 70%以上=低・50%以上=中・それ未満=高
    band = re.search(r'<section class="sumband".*?</section>', html, re.S).group(0)
    assert html.index('class="sumband"') < html.index('class="rtabs race-tabs rt2"')
    race = s.day_races['20260925'][0]
    p = race['prediction']
    top = max((b for b in p['boats'] if not b.get('absent')), key=lambda b: (b['p_win'], -b['frame']))
    assert f'{top["p_win"] * 100:.0f}<i>%</i>' in band
    rough = '低' if top['p_win'] >= 0.7 else '中' if top['p_win'] >= 0.5 else '高'
    assert f'荒れ度 <b>{rough}</b>' in band and '締切 <b class="num">20:35</b>' in band
    # 出走表タブ：6行・ブラシ下線・数字は全国／当地／モーター（号機は下）。解析系のブロックは置かない
    yoso = html[html.index('data-p="yoso"'):html.index('data-p="kaiseki"')]
    assert yoso.count('<tr class="b') == 6 and yoso.count('class="rl-brush"') == 6 and '号機</small>' in yoso
    for x in ('AIの見立て', 'class="slip', 'id="evidence"', 'このコースの成績', '1コースの負け方', 'course-swap'):
        assert x not in yoso, x
    # 解析タブ：AIの見立て → 採用予想（買い目） → 見立て → 円グラフ（根拠） → コース成績 → 1コースの負け方 → くわしく（節間）
    kai = html[html.index('data-p="kaiseki"'):html.index('data-p="tenji"')]
    order = [kai.index(x) for x in ('AIの見立て', 'class="slip', 'id="evidence"', 'このコースの成績', 'id="kuwashiku"', 'id="setsukan"')]
    assert order == sorted(order)
    assert '穴・攻めの材料' in kai[kai.index('id="kuwashiku"'):]          # 穴の根拠は「くわしく」の中
    assert 'class="prob-ring"' in kai[:kai.index('id="kuwashiku"')]      # 円グラフは「くわしく」の外（消さない）
    # 旧ハッシュ：#setsukan・#evidence は解析タブへ
    assert "old=h==='evidence'||h==='setsukan'" in html and "sh(old?'kaiseki'" in html
    # 解析タブのプレミアムの案内は1行だけ（AIの見立ての下・中身と値段だけ）
    line = re.findall(r'<p class="pm-line">.*?</p>', kai)
    assert len(line) == 1 and 'href="/premium"' in line[0] and '月500円' in line[0] and 'S〜D' in line[0]
    assert kai.index('AIの見立て') < kai.index('class="pm-line"') < kai.index('id="kuwashiku"')
    assert 'class="pm-line"' not in yoso


def test_summary_band_is_not_shown_without_ai():
    """AIの見立てがないレースでは要約帯を出さない（空欄・0%・推測値を出さない）。"""
    s = sitegen.Site.__new__(sitegen.Site)
    assert s.summary_band({'deadline': '10:00'}, {}, {'boats': []}) == ''
    assert s.summary_band({'deadline': '10:00'}, {'boats': [{'frame': 1, 'p_win': None}]}, {'boats': []}) == ''
    band = s.summary_band({'deadline': '10:00'}, {'boats': [{'frame': 1, 'p_win': .9, 'absent': True}, {'frame': 2, 'p_win': .45}]}, {'boats': [{'frame': 2, 'name': '選手'}]})
    assert '<span class="bt bt2">2</span>選手' in band and '45<i>%</i>' in band and '荒れ度 <b>高</b>' in band and '買い目' not in band
