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
    # 古い日の URL はその日の開催ページへ 301。作る日は入れない
    rules = files['_redirects'].splitlines()
    assert '/race/20260905/*  /races/20260905  301' in rules
    assert not any(r.startswith('/race/20260920/') or r.startswith('/race/20260925/') for r in rules)
    assert all(re.fullmatch(r'/race/\d{8}/\*  /races/\d{8}  301', r) for r in rules) and len(rules) <= 100   # 動的な規則の上限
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
