"""Cloudflare Pages の2万ファイル（2026-12-28：「Pages only supports up to 20,000 files in a deployment」で公開が止まった）。

- レースのページは直近 RACE_PAGE_DAYS 日だけ作る。古い日のレースの URL は、その日の開催ページへ 301（_redirects）
- 送るフォルダ（tools/deploy_site.py）は、古い日の生のレースデータを送らず、数をログに出し、上限以上なら止める
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _add_race(tmp_path, date, rno=1):
    src = json.loads((tmp_path / 'data' / 'races' / '20260925' / '0112.json').read_text(encoding='utf-8'))
    src.update(date=date, rno=rno, deadline='15:00')
    src['result'] = {'finished': True, 'trifecta': '1-2-3', 'trifecta_payout': 1230, 'order': [], 'start': []}
    p = tmp_path / 'data' / 'races' / date / f'01{rno:02d}.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(src, ensure_ascii=False), encoding='utf-8')


def test_race_pages_only_for_recent_days_and_old_urls_redirect(tmp_path):
    import test_sitegen as T
    from scraper import sitegen
    from scraper.race_days import RACE_PAGE_DAYS
    assert RACE_PAGE_DAYS == 14
    T._site(tmp_path)   # 今日は 20260925
    _add_race(tmp_path, '20260905')   # 20日前（1か月の開催ページの範囲・レースのページは作らない）
    _add_race(tmp_path, '20260920')   # 5日前（作る）
    s = sitegen.Site(datetime(2026, 9, 25, 20, 0, tzinfo=sitegen.JST))
    files = s.build()
    assert s.race_page_from() == '20260912'
    assert 'race/20260920/kiryu-1.html' in files
    assert 'race/20260905/kiryu-1.html' not in files
    # 古い日の URL は、その日の結果・払戻金のページ（登録できる）へ 301。作る日は入れない
    # （前は登録しない開催ページ races/日付 へ移していて、登録済みが毎日減っていた。2027-01-01）
    rules = files['_redirects'].splitlines()
    assert '/race/20260905/*  /results/20260905  301' in rules
    assert 'results/20260905.html' in files and 'content="noindex"' not in files['results/20260905.html'].partition('</head>')[0]
    assert not any(r.startswith('/race/20260920/') or r.startswith('/race/20260925/') for r in rules)
    assert all(re.fullmatch(r'/race/(\d{8})/\*  /(?:results|races)/\1  301', r) for r in rules) and len(rules) <= 100   # 動的な規則の上限
    # 開催ページ：古い日はレースへのリンクを出さず（作らないので）、結果と6人はカードで見せる
    day = files['races/20260905.html']
    assert 'race/20260905/' not in day and '1,230' in day   # リンクなし・払戻はカードに出る
    assert f'レースごとのページは直近{RACE_PAGE_DAYS}日分です' in day
    assert 'race/20260920/kiryu-1' in files['races/20260920.html']
    # どこからでも、古い日のレースへのリンクは開催ページの場の位置になる
    assert s.race_link(sitegen.Page('index.html'), '20260905', '01', 1) == '/races/20260905#v01'   # 公開の URL（.html なし）
    assert s.race_link(sitegen.Page('index.html'), '20260920', '01', 1) == '/race/20260920/kiryu-1'


def _site_dir(tmp_path):
    site = tmp_path / 'site'
    (site / 'data').mkdir(parents=True)
    (site / 'data' / 'index.json').write_text(json.dumps({'date': '20261228'}), encoding='utf-8')
    for day in ('20261214', '20261215', '20261228'):
        d = site / 'data' / 'races' / day
        d.mkdir(parents=True)
        (d / '0101.json').write_text('{}', encoding='utf-8')
    (site / 'index.html').write_text('<html>', encoding='utf-8')
    (site / '_headers').write_text('/*\n', encoding='utf-8')
    (site / 'race' / '20261228').mkdir(parents=True)
    (site / 'race' / '20261228' / 'kiryu-1.html').write_text('<html>', encoding='utf-8')
    return site


def test_deploy_site_links_files_and_leaves_old_race_data(tmp_path):
    sys.path.insert(0, str(ROOT))
    from tools import deploy_site as D
    site, dist = _site_dir(tmp_path), tmp_path / 'dist'
    r = D.build(site, dist)
    assert r['oldest_race_data'] == '20261215'   # 今日を含む14日
    assert not (dist / 'data' / 'races' / '20261214').exists()
    assert (dist / 'data' / 'races' / '20261215' / '0101.json').exists() and (dist / 'data' / 'races' / '20261228' / '0101.json').exists()
    assert (dist / '_headers').exists() and (dist / 'race' / '20261228' / 'kiryu-1.html').exists()
    assert r['total'] == 6 and r['skipped_old_race_data'] == 1
    assert (site / 'data' / 'races' / '20261214' / '0101.json').exists()   # site/ の中は消さない（このあとデータをコミットする）
    assert (dist / 'index.html').stat().st_ino == (site / 'index.html').stat().st_ino   # ハードリンク（コピーしない）
    assert D.main([str(site), str(dist)]) == 0


def test_deploy_site_stops_before_the_cloudflare_limit(tmp_path, monkeypatch, capsys):
    sys.path.insert(0, str(ROOT))
    from tools import deploy_site as D
    site = _site_dir(tmp_path)
    monkeypatch.setattr(D, 'LIMIT', 5)
    assert D.main([str(site), str(tmp_path / 'dist')]) == 1
    out = capsys.readouterr().out
    assert 'deploy files: 6 (limit 5)' in out and 'ERROR' in out and 'data/races/' in out   # 内訳がログに残る


def test_update_workflow_deploys_the_counted_folder():
    wf = (ROOT / '.github' / 'workflows' / 'update.yml').read_text(encoding='utf-8')
    assert 'pages deploy site' not in wf
    assert wf.count('pages deploy dist') == 2
    assert wf.count('python tools/deploy_site.py site dist') == 2
    # どちらの公開も、送るフォルダを作る手順のあと
    prev = 0
    for m in re.finditer(r'pages deploy dist', wf):
        assert wf.find('tools/deploy_site.py site dist', prev, m.start()) != -1   # 直前に数える手順がある
        prev = m.end()
    early = wf.index('締切が近いレースを先に公開（送るフォルダを作る）')
    assert early < wf.index('締切が近いレースを先に公開（Cloudflare Pages）')
    assert "steps.dist_near.outcome == 'success'" in wf
    gi = (ROOT / '.gitignore').read_text(encoding='utf-8')
    assert '/dist/' in gi and 'site/_redirects' in gi


def test_deploy_site_drops_only_leftovers_of_an_earlier_build_when_over_the_limit(tmp_path, monkeypatch, capsys):
    """12/28 昼：先の公開があった回だけ、最後の公開がこの手順で止まった（先の公開のときは1万8千未満）。
    最後の生成が作っておらず、git も追跡しておらず、data/ でもないもの（前の生成の残り）は、上限を超えるときだけ送らない。"""
    sys.path.insert(0, str(ROOT))
    from tools import deploy_site as D
    site = _site_dir(tmp_path)
    (site / 'race' / '20261228' / 'old-1.html').write_text('<html>', encoding='utf-8')   # 前の生成の残り
    (site / 'race' / '20261228' / 'old-2.html').write_text('<html>', encoding='utf-8')
    made = {'index.html', 'race/20261228/kiryu-1.html'}
    tracked = {'_headers'}
    # 上限の下：今まで通り全部送る（残りは数えて注記に出すだけ）
    r = D.build(site, tmp_path / 'dist', made, tracked)
    assert r['total'] == 8 and r['leftovers'] == 2 and r['dropped_leftovers'] == 0
    assert dict(r['leftovers_by_category']) == {'race/': 2}
    # 上限以上：残りだけ送らない。data/（取得したデータ）・git の追跡・この回に作ったものは送る
    r = D.build(site, tmp_path / 'dist', made, tracked, limit=8)
    assert r['total'] == 6 and r['dropped_leftovers'] == 2
    dist = tmp_path / 'dist'
    assert not (dist / 'race' / '20261228' / 'old-1.html').exists()
    assert (dist / 'race' / '20261228' / 'kiryu-1.html').exists() and (dist / '_headers').exists()
    assert (dist / 'data' / 'races' / '20261228' / '0101.json').exists() and (dist / 'data' / 'index.json').exists()
    assert (site / 'race' / '20261228' / 'old-1.html').exists()   # site/ の中は消さない
    # 一覧が読めないときは、今まで通り（残りを見分けない）
    r = D.build(site, tmp_path / 'dist', None, tracked, limit=8)
    assert r['leftovers'] == 0 and r['total'] == 8
    # main：上限を超えても残りを除けば下回るなら公開する。注記（権限なしで読める）に数と内訳
    monkeypatch.setattr(D, 'read_made', lambda path=None: made)
    monkeypatch.setattr(D, 'git_tracked', lambda s: tracked)
    monkeypatch.setattr(D, 'LIMIT', 8)
    assert D.main([str(site), str(dist)]) == 0
    out = capsys.readouterr().out
    assert '::warning title=前の生成の残りを送りませんでした::6 / 8（前の生成の残り 2・送らなかった 2）' in out and 'race/ 2' in out
    # 残りを除いても上限以上なら止める（エラーの注記に内訳）
    monkeypatch.setattr(D, 'LIMIT', 5)
    assert D.main([str(site), str(dist)]) == 1
    out = capsys.readouterr().out
    assert '::error title=Cloudflare Pages の上限を超えます::6 / 5' in out
    # ふだん：数と内訳を notice の注記に出す
    monkeypatch.setattr(D, 'LIMIT', 20000)
    assert D.main([str(site), str(dist)]) == 0
    assert '::notice title=Cloudflare Pages に送るファイル::8 / 20000（前の生成の残り 2・送らなかった 0）' in capsys.readouterr().out


def test_deploy_site_reports_a_crash_as_an_annotation(tmp_path, monkeypatch, capsys):
    sys.path.insert(0, str(ROOT))
    from tools import deploy_site as D
    def boom(*a, **k):
        raise PermissionError('dist/x を消せません')
    monkeypatch.setattr(D, 'build', boom)
    assert D.main([str(tmp_path / 'site'), str(tmp_path / 'dist')]) == 1
    assert '::error title=送るフォルダを作れません::PermissionError: dist/x を消せません' in capsys.readouterr().out


def test_git_tracked_lists_paths_relative_to_site(tmp_path):
    import subprocess
    sys.path.insert(0, str(ROOT))
    from tools import deploy_site as D
    repo = tmp_path / 'repo'
    (repo / 'site' / 'img').mkdir(parents=True)
    (repo / 'site' / 'img' / 'a.png').write_bytes(b'x')
    (repo / 'site' / 'index.html').write_text('x', encoding='utf-8')
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'add', 'site/img/a.png'], check=True)
    assert D.git_tracked(repo / 'site') == {'img/a.png'}
    assert D.git_tracked(tmp_path / 'not-a-repo') is None


def test_sitegen_records_what_it_made(tmp_path):
    from types import SimpleNamespace
    from scraper import sitegen
    s = SimpleNamespace(files={'index.html': '<html>', 'racer/1.html': ''}, bins={'og/20261228/kiryu-1.png': b'x'})
    path = tmp_path / '.cache' / 'sitegen-made.txt'
    assert sitegen.record_made(s, path) == 3
    sys.path.insert(0, str(ROOT))
    from tools import deploy_site as D
    assert D.read_made(path) == {'index.html', 'racer/1.html', 'og/20261228/kiryu-1.png'}
    assert sitegen.MADE_LIST == D.MADE   # 書く場所と読む場所が同じ
    assert '.cache/' in (ROOT / '.gitignore').read_text(encoding='utf-8')   # 一覧はコミットしない（build_cache の鍵の外）
    src =(ROOT / 'scraper' / 'sitegen.py').read_text(encoding='utf-8')
    main = src[src.index('def main():'):]
    assert main.index('s.write()') < main.index('record_made(s)')   # 書いたあとに一覧を残す


def test_deploy_site_never_sends_build_cache_temporary_files(tmp_path, monkeypatch, capsys):
    """12/28 #18433：deploy files 23,320。racer/ 6,918・data/players/ 6,846・database/ 3,447・data/database/ 744 が
    それぞれ本当の数の2倍（build_cache の一時ファイル）。build_cache で直したうえで、残っていても送らない。"""
    sys.path.insert(0, str(ROOT))
    from tools import deploy_site as D
    site = _site_dir(tmp_path)
    for rel in ('racer/1.html', 'racer/1.html.build-cache-tmp', 'data/players/1.json', 'data/players/1.json.build-cache-tmp',
                'database/a.html.build-cache-tmp'):
        p = site / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('x', encoding='utf-8')
    r = D.build(site, tmp_path / 'dist')
    assert r['tmp_not_sent'] == 3 and dict(r['tmp_by_category']) == {'racer/': 1, 'data/players/': 1, 'database/': 1}
    assert r['total'] == 8   # 6（_site_dir）＋ racer/1.html ＋ data/players/1.json
    dist = tmp_path / 'dist'
    assert (dist / 'racer' / '1.html').exists() and not (dist / 'racer' / '1.html.build-cache-tmp').exists()
    assert not list(dist.rglob('*.build-cache-tmp'))
    assert D.main([str(site), str(dist)]) == 0
    out = capsys.readouterr().out
    assert 'build_cache temporary files not sent: 3' in out and '一時ファイル（送らない）3' in out
