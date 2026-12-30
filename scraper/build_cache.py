"""Disposable cache of generated PUBLIC files; never a prediction input.

Git blob IDs cover even sparse, unhydrated archive inputs. Daily race inputs
are hashed separately. A missing/incomplete entry always rebuilds from source.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import time

VERSION = 'public-build-v1'
TMP_SUFFIX = '.build-cache-tmp'   # 戻すときの一時ファイル。公開には送らない（tools/deploy_site.py）


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                   separators=(',', ':')).encode()).hexdigest()


def source_revision(root, paths=None):
    """入力の版。paths を省くと scraper・history・site（site/data を除く）・requirements.txt 全部
    （どれか1つでも変われば、その鍵の入れ物は全部作り直し）。paths を渡すと、その範囲だけで版を作る。"""
    root = Path(root)
    # No credentials/configuration from .git are saved in the cache.
    paths = paths or ['scraper', 'history', 'site', 'requirements.txt']
    raw = subprocess.check_output(['git', 'ls-tree', '-rz', 'HEAD', '--', *paths], cwd=root)
    entries = {}
    for row in raw.split(b'\0'):
        if not row:
            continue
        info, name = row.split(b'\t', 1)
        name = name.decode()
        if name.startswith('site/data/'):
            continue
        entries[name] = info.decode().split()[2]
    # Also respect local edits when benchmarking/testing before a commit.
    dirty = subprocess.check_output(['git', 'diff', 'HEAD', '--name-only', '-z', '--', *paths], cwd=root)
    added = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard', '-z', '--', *paths], cwd=root)
    for name in (dirty + added).decode().split('\0'):
        if not name or name.startswith('site/data/'):
            continue
        p = root / name
        entries[name] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else 'deleted'
    return digest(entries)


# データの書き出し（選手の全出走結果・月ごとのレース結果。scraper/race_archive.py）が読むものだけ（2026-12-30）。
# 2026-12-30 に sitegen が開いたファイルを全部記録して確かめた：書き出しが読むのは history/*.jsonl.gz・
# scraper/database/player_history/*・scraper/database/races/* だけ。今までは scraper 全体の版を鍵にしていたので、
# オッズの後埋め（model_report.json）・優勝戦の記録・コードの変更（sitegen.py・run.py）のように、書き出しに関係のない
# コミットでも 2.5GB を書き直していた（手元で235秒。12/29 の 436〜540秒の回・12/30 09:08 の 451秒の大部分）。
ARCHIVE_CODE = ('scraper/race_archive.py', 'scraper/database_sources.py', 'scraper/build_cache.py', 'requirements.txt')


def blob_map(root, paths):
    """paths の下のファイル → git の blob（手元で書き換えたものは中身の sha256）。source_revision と同じ数え方"""
    root = Path(root)
    raw = subprocess.check_output(['git', 'ls-tree', '-rz', 'HEAD', '--', *paths], cwd=root)
    entries = {}
    for row in raw.split(b'\0'):
        if not row:
            continue
        info, name = row.split(b'\t', 1)
        entries[name.decode()] = info.decode().split()[2]
    dirty = subprocess.check_output(['git', 'diff', 'HEAD', '--name-only', '-z', '--', *paths], cwd=root)
    added = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard', '-z', '--', *paths], cwd=root)
    for name in (dirty + added).decode().split('\0'):
        if name:
            p = root / name
            entries[name] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else 'deleted'
    return entries


def archive_revisions(root):
    """{'players': 選手の全出走結果の版, 'month': 月 → その月の結果の版, 'months': 結果のある月の一覧}。git ls-tree は1回だけ。
    月の一覧も git から作る（GitHub の checkout は scraper/database/races/ を外しているので、ファイルを探すと古い月が抜ける）"""
    blobs = blob_map(root, ['history', 'scraper/database/player_history', 'scraper/database/races', *ARCHIVE_CODE])
    code = {k: v for k, v in blobs.items() if k in ARCHIVE_CODE}
    players = digest([code, {k: v for k, v in blobs.items() if k.startswith('scraper/database/player_history/')}])

    def month(m):
        return digest([code, {k: blobs.get(k) for k in (f'history/{m}.jsonl.gz', f'scraper/database/races/{m}.jsonl.gz')}])
    months = sorted({PurePosixPath(k).name[:6] for k in blobs
                     if k.startswith(('history/', 'scraper/database/races/')) and k.endswith('.jsonl.gz')
                     and PurePosixPath(k).name[:6].isdigit() and len(PurePosixPath(k).name) == len('YYYYMM.jsonl.gz')
                     and blobs[k] != 'deleted'}, reverse=True)
    return {'players': players, 'month': month, 'months': months}


_HYDRATED = set()


def hydrate(root, *folders):
    """GitHub の checkout（sparse）で外しているフォルダを取り出す。同じ生成の中では1つのフォルダを1回だけ
    （月ごとの入れ物（2026-12-30）は、作り直す月ごとに呼ぶため）"""
    if os.environ.get('SITEGEN_SPARSE') == '1':
        todo = [x for x in folders if (str(root), x) not in _HYDRATED]
        if not todo:
            return
        subprocess.run(['git', 'sparse-checkout', 'add', *('/' + x + '/' for x in todo)],
                       cwd=root, check=True)
        _HYDRATED.update((str(root), x) for x in todo)


def safe_path(name):
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name or not p.parts:
        raise ValueError('Invalid generated cache path')
    return name


def restore_file(source, target):
    """Generated restored outputs are read-only for the remainder of this build.

    Hard links avoid copying gigabytes of unchanged public JSON. Publishing
    only reads these files. A different filesystem falls back to a normal copy.
    Replace the target atomically; never truncate another link to cache data.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + TMP_SUFFIX)
    temporary.unlink(missing_ok=True)
    # 同じ回の2回目の生成（update の先の公開→通常の公開）では、target はもうキャッシュと同じファイル（ハードリンク）。
    # 同じファイルどうしの rename は何もしないので、一時ファイルが残る（2026-12-28：選手ページ・選手の全出走結果・
    # データバンクがそれぞれ2倍になり、送るファイルが 23,320 で Cloudflare の上限2万を超えた）。同じなら戻さない。
    try:
        if os.path.samefile(source, target):
            return
    except OSError:
        pass
    try:
        os.link(source, temporary)
    except OSError:
        shutil.copyfile(source, temporary)
    temporary.replace(target)
    temporary.unlink(missing_ok=True)   # 念のため（rename が何もしなかったときに残さない）


# 作り直しにかかった時間が分からない古い入れ物は、この秒数かかるとみなす（時間の上限があるときに、前の版を使うかの判断用）
UNKNOWN_SECONDS = 600.0


def _link_or_copy(src, dest):
    try:
        os.link(src, dest)
    except OSError:
        shutil.copyfile(src, dest)


def _run_token():
    """同じ実行の印（GitHub Actions の run）。手元（印なし）では、毎回中身を確かめる"""
    run = os.environ.get('GITHUB_RUN_ID', '')
    return f"{run}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}" if run else ''


def _same(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


class BuildCache:
    def __init__(self, directory, revision, rebuild_budget=None):
        """rebuild_budget：この回の生成で、作り直しに使ってよい秒数（None は上限なし＝今まで通り）。
        速い経路（tools/fast_loop.py・2026-12-30）は小さな値を渡す。入力が変わった入れ物でも、前の作り直しの時間が
        残りの上限より長ければ、前の版をそのまま使う（stale）。鍵は書き換えないので、次の回にまた作り直しを試みる。
        12/29 は、ほかのワークフローのコミット（コース別成績・選手データベース・オッズの後埋め）で鍵が変わるたびに
        全部の作り直し（436〜540秒）になり、その間は公開が止まっていた。"""
        self.directory = Path(directory)
        self.revision = revision
        self.changed = False
        self.hits = self.misses = self.stale = 0
        self.used = set()
        self.budget = None if rebuild_budget is None else max(0.0, float(rebuild_budget))
        self.rebuilt_seconds = 0.0
        self.stale_seconds = 0.0   # 前の版を使った入れ物を作り直すのに、あとでかかる見込みの秒数

    def phase(self, site, name, extra, produce, *, archive=False, racer=False, revision=None):
        """revision：この入れ物だけの入力の版（省くと全体の版 self.revision）"""
        key = digest([VERSION, self.revision if revision is None else revision, extra])
        self.used.add(name)
        folder = self.directory / safe_path(name)
        if folder.resolve() == self.directory.resolve() or not folder.resolve().is_relative_to(self.directory.resolve()):
            raise ValueError('Cache entry escaped cache directory')
        manifest_path = folder / 'manifest.json'
        started = time.monotonic()
        before = set(site.files)
        binaries = dict(site.bins)
        streamed = set(site._streamed)
        stale = False
        marker = folder / 'validated'
        token = _run_token()
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            # 同じ実行（GitHub の run）の前の生成で、この中身を確かめ終えていて、そのあと作り直しを始めていないか
            try:
                trusted = bool(token) and marker.read_text(encoding='utf-8') == manifest['key'] + ':' + token
            except OSError:
                trusted = False
            if manifest['key'] != key:
                seconds = manifest.get('seconds')
                estimate = float(UNKNOWN_SECONDS if seconds is None else seconds)
                if self.budget is None or estimate <= self.budget:
                    raise ValueError('Changed inputs')
                stale = True   # 上限の内に作り直せない：前の版を使う（中身の確かめ方は当たりと同じ）
            if racer and not isinstance(manifest.get('racers'), dict):
                raise ValueError('Missing roster state')
            # Validate the whole entry before restoring any file.
            for row in manifest['files']:
                p = folder / 'files' / safe_path(row['path'])
                if row['kind'] not in ('stream', 'archive', 'text', 'binary'):
                    raise ValueError('Invalid cache kind')
                if not (site.output_root / row['path']).resolve().is_relative_to(site.output_root.resolve()):
                    raise ValueError('Output escaped public directory')
                if not p.is_file() or not p.resolve().is_relative_to(folder.resolve()):
                    raise ValueError('Incomplete cache')
                if trusted and row['kind'] in ('stream', 'archive') and _same(p, site.output_root / row['path']):
                    continue   # この実行でもう確かめて戻したファイル（同じハードリンク）。速い経路では毎周 2.5GB を読み直していた
                with p.open('rb') as f:
                    if hashlib.file_digest(f, 'sha256').hexdigest() != row['sha256']:
                        raise ValueError('Incomplete cache')
            for row in manifest['files']:
                path = row['path']
                src, dest = folder / 'files' / path, site.output_root / path
                kind = row['kind']
                if kind in ('stream', 'archive'):
                    restore_file(src, dest)
                    if kind == 'stream':
                        site.files[path] = ''
                        site._streamed.add(path)
                elif kind == 'text':
                    site.files[path] = src.read_text(encoding='utf-8')
                else:
                    site.bins[path] = src.read_bytes()
            if racer:
                site.racers = manifest['racers']
            if token:
                try:
                    marker.write_text(manifest['key'] + ':' + token, encoding='utf-8')
                except OSError:
                    pass
            if stale:
                self.stale += 1
                self.stale_seconds += estimate
                print(f'build-cache {name}: stale (rebuild ~{estimate:.0f}s > budget {self.budget:.0f}s; '
                      f'previous version kept) {time.monotonic()-started:.2f}s', flush=True)
                return
            self.hits += 1
            print(f'build-cache {name}: hit {time.monotonic()-started:.2f}s', flush=True)
            return
        except (OSError, ValueError, KeyError, TypeError):
            for path in set(site.files) - before:
                del site.files[path]
            site._streamed = streamed
            site.bins = dict(binaries)
        self.misses += 1
        marker.unlink(missing_ok=True)   # 作り直しで出力（前の入れ物とハードリンク）を書き換えるので、確かめ済みの印を消す
        produce_started = time.monotonic()
        outputs = produce() or []
        produce_seconds = time.monotonic() - produce_started
        rows = []
        for path in sorted(set(site.files) - before):
            kind = 'stream' if path in site._streamed else 'text'
            rows.append((path, kind))
        rows.extend((p, 'binary') for p, value in site.bins.items() if binaries.get(p) != value)
        rows.extend((p, 'archive') for p in outputs)
        # This directory is exclusively our disposable cache entry. No source
        # files or public output files are removed on invalidation.
        if folder.exists():
            shutil.rmtree(folder)
        (folder / 'files').mkdir(parents=True)
        manifest = {'key': key, 'files': [], 'seconds': round(produce_seconds, 1)}
        for path, kind in rows:
            safe_path(path)
            dest = folder / 'files' / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            if kind == 'archive':
                _link_or_copy(site.output_root / path, dest)   # 2.5GB をコピーしていた（12/30）。書き出しは置き換えなので安全
            elif kind == 'stream':
                shutil.copyfile(site.output_root / path, dest)
            elif kind == 'text':
                dest.write_text(site.files[path], encoding='utf-8')
            else:
                dest.write_bytes(site.bins[path])
            with dest.open('rb') as f:
                sha = hashlib.file_digest(f, 'sha256').hexdigest()
            manifest['files'].append({'path': path, 'kind': kind, 'sha256': sha})
        if racer:
            manifest['racers'] = site.racers
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        self.changed = True
        spent = time.monotonic() - started
        self.rebuilt_seconds += spent
        if self.budget is not None:
            self.budget = max(0.0, self.budget - spent)
        print(f'build-cache {name}: rebuilt {spent:.2f}s', flush=True)

    def finish(self):
        if self.directory.is_dir():
            for folder in self.directory.iterdir():
                # races-日付・archive-（月ごと・選手・前の1つの入れ物 archive-assets）で、この回に使わなかったもの
                if folder.is_dir() and folder.name.startswith(('races-', 'archive-')) and folder.name not in self.used:
                    if not folder.resolve().is_relative_to(self.directory.resolve()):
                        raise ValueError('Cache cleanup escaped cache directory')
                    shutil.rmtree(folder)
                    self.changed = True
        output = os.environ.get('GITHUB_OUTPUT')
        if output:
            with open(output, 'a', encoding='utf-8') as f:
                f.write(f'cache_changed={str(self.changed).lower()}\n')
        print(f'build-cache total: {self.hits} hits / {self.misses} rebuilds'
              + (f' / {self.stale} stale (~{self.stale_seconds:.0f}s to rebuild later)' if self.stale else ''), flush=True)
        summary = os.environ.get('SITEGEN_CACHE_SUMMARY')
        if summary:
            try:
                Path(summary).parent.mkdir(parents=True, exist_ok=True)
                Path(summary).write_text(json.dumps({'hits': self.hits, 'rebuilds': self.misses, 'stale': self.stale,
                                                     'rebuilt_seconds': round(self.rebuilt_seconds, 1),
                                                     'stale_seconds': round(self.stale_seconds, 1)}), encoding='utf-8')
            except OSError:
                pass
