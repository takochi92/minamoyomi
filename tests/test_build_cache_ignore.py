"""作ったページは、build_cache の鍵（source_revision）を変えてはいけない（2026-12-28 展示の遅れ）。

update.yml は1回の更新でページを2回作る（締切が近いレースの先の公開と、通常の公開）。作ったページが .gitignore に
なく「追跡していないファイル」に見えると、2回目は鍵が変わって全部作り直しになり、その鍵で保存したキャッシュは次の回の
1回目（まっさらな checkout）とも合わない。12/25〜12/28 は先の公開が約9分かかり、更新の間隔が約8分→約22分になった。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _outputs(tmp_path):
    import test_sitegen as T
    s, files = T._site(tmp_path)
    return s, sorted(set(files) | set(getattr(s, 'bins', {}) or {}) | set(getattr(s, '_streamed', set()) or set()))


def test_every_generated_page_is_gitignored_or_unchanged_source(tmp_path):
    s, paths = _outputs(tmp_path)
    # site/data/ は source_revision に入らない（毎回のデータ）。それ以外の作ったファイルを確かめる
    paths = [p for p in paths if not p.startswith('data/')]
    assert len(paths) > 1000
    names = ['site/' + p for p in paths]
    out = subprocess.run(['git', 'check-ignore', '--no-index', '--stdin'], cwd=ROOT, input='\n'.join(names),
                         capture_output=True, text=True).stdout
    ignored = set(out.split('\n'))
    tracked = set(subprocess.run(['git', 'ls-files', '-z', '--', 'site'], cwd=ROOT, capture_output=True,
                                 text=True).stdout.split('\0'))
    bad = []
    for p, name in zip(paths, names):
        if name in ignored:
            continue
        if name in tracked:
            # 追跡しているファイルを作り直すなら、中身が同じでないと「変更あり」に見えて鍵が変わる
            made = s.files.get(p, (getattr(s, 'bins', {}) or {}).get(p))
            made = made.encode('utf-8') if isinstance(made, str) else made
            if made is None or made == (ROOT / name).read_bytes():
                continue
        bad.append(name)
    assert not bad, '.gitignore に足す（作ったページが build_cache の鍵を変える）: ' + ' '.join(bad[:20])


def test_source_revision_ignores_generated_pages(tmp_path):
    from scraper.build_cache import source_revision
    made = [ROOT / 'site' / 'odds.html', ROOT / 'site' / 'players.html', ROOT / 'site' / 'races.html',
            ROOT / 'site' / 'img' / 'slit-boat-1.svg']
    if any(p.exists() for p in made):  # 手元で作ったページが残っているときは確かめない（消さない）
        return
    before = source_revision(ROOT)
    try:
        for p in made:
            p.write_text('generated', encoding='utf-8')
        assert source_revision(ROOT) == before
    finally:
        for p in made:
            p.unlink(missing_ok=True)
