"""検索エンジンに読まれる「普通のHP」を静的HTMLで書き出す。

  python -m scraper.sitegen          # 全ページを site/ に生成（5分おきの更新ごとに実行）

ページ
  index.html                         トップ（今日の推奨・開催場・狙い目）
  race/YYYYMMDD/{場}-{R}.html         レースごとの予想・オッズ・展示・結果
  venue/{場}.html                     レース場の特徴とコース別成績（24場）
  racer/{登番}.html / racer/index.html 選手のコース別成績（約1,600人）
  targets.html                       狙い目レーサーまとめ
  tools/composite.html               合成オッズ計算
  guide/*.html                       初心者向け解説
  stats.html / logic.html            的中実績・予想の根拠（data/*.json を読む小さなJS）
  sitemap.xml / robots.txt

公開ページのURLと、Cloudflare Pagesに渡すファイル名は別に扱う。
"""
from __future__ import annotations

import html
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from functools import lru_cache

import numpy as np
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import arechu, coursest, fstart, ogimg, overperf, share, target_methods
from .brush import brush_svg
from .history import load_all, load_exstats
from .model import KIM, load_stats
from .predict import VENUES
from .public_urls import html_links, public_url, tight_racer_names
from .race_status import ALERT_DELAY_MIN, alerts, delay_min   # 天候などの遅れ・中止の帯（2026-12-28）

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site"
DATA = OUT / "data"
SITE_NAME = "艇ろぐ"
SITE_URL = __import__("os").environ.get("SITE_URL", "https://example.com").rstrip("/")
X_PROFILE_LINK = '<a href="https://x.com/hanahana78787" rel="noopener" target="_blank">X（艇ろぐ速報）</a>'
SLUG = {"01": "kiryu", "02": "toda", "03": "edogawa", "04": "heiwajima", "05": "tamagawa", "06": "hamanako", "07": "gamagori",
        "08": "tokoname", "09": "tsu", "10": "mikuni", "11": "biwako", "12": "suminoe", "13": "amagasaki", "14": "naruto",
        "15": "marugame", "16": "kojima", "17": "miyajima", "18": "tokuyama", "19": "shimonoseki", "20": "wakamatsu",
        "21": "ashiya", "22": "fukuoka", "23": "karatsu", "24": "omura"}
RACE_KEEP_DAYS = 30
# サイトマップに載せる範囲（2026-12-27 SEO入口）。ページは消さず、リンクもそのまま。サイトマップに載せないだけ。
#  レース：今日を含む直近7日（30日で消えるので、古い分は 404 の元になる）
#  選手の絞り込み（名簿＋直近5年）は、ビルドキャッシュで選手ページを作り直さない回にも同じ結果になる作りが要るので保留
SITEMAP_RACE_DAYS = 7
from .race_days import RACE_PAGE_DAYS  # noqa: E402  レースのページを作る日数（Cloudflare Pages の2万ファイル。race_days.py に説明）
# AIの「バフ」：予想の各要素（prediction.boats[].parts、1着の強さへの寄与）を5つにまとめる。
# しきい値は確定オッズのある期間の展示ありレースで、上位15%（▲）と上位4%（▲▲）（モーターは乗り手を差し引いた評価のモデルで計算）。4つ以上そろうのは約0.8%の艇（20レースに1回ほど）
BUFF = {"展示": (["展示タイム", "展示のいつもとの差", "展示で壁より速い"], 0.257, 0.400),
        "モーター": (["モーター", "ボート"], 0.160, 0.281),
        "得意コース": (["選手のコース別成績", "インでの成績", "インの負け方×攻め手"], 0.187, 0.324),
        "得意場": (["当地勝率", "選手のこの場の得意・苦手", "選手のこの場でのイン"], 0.084, 0.130),
        "スタート": (["平均ST", "壁よりスタートが早い", "F持ち", "壁がF持ち", "壁の叩かれやすさ"], 0.146, 0.267)}
BUFF_ALL = 4
# 金・銀（2026-12-12 の検証で見直し。作り方は tools/buff_eval.py と同じ。確定オッズのある 2025/9/25〜2026/12/10 の約5.2万レース）
#   市場（オッズ）より上乗せがあったのは ▲モーター と ▲展示 だけ。得意コース・得意場・スタートは強い選手に付きやすいだけで、
#   市場が織り込み済み（得意コースは A1 が67%、1コースA1を除くと上乗せ0）。1コースのA1はバフが無くても強く、新しい情報にならない
#   金：▲▲モーター＋▲展示（1コースA1を除く）。1着 26.0%、オッズの見込み 23.3% の1.12倍（前半1.15倍・後半1.08倍）。n=1,686
#   銀：▲モーター＋▲展示で金でない（1コースA1を除く）。1着 21.5%、オッズの見込み 21.0% の1.02倍。n=5,160
#   ▲なしの艇の1着は11.7%
BUFF_STATS = {"gold": (0.260, 0.233, 1686), "silver": (0.215, 0.210, 5160), "none": 0.117}


def buff_tier(bf, course=None, cls=None) -> str | None:
    """金・銀。bf は buffs() の結果。1コースのA1選手には付けない"""
    if course == 1 and cls == "A1":
        return None
    lv = {k: v for k, v in bf if v > 0}
    if "モーター" in lv and "展示" in lv:
        return "gold" if lv["モーター"] >= 2 else "silver"
    return None


def _has_exhibit(before) -> bool:
    return any(b.get("exhibit_time") for b in (before or {}).get("boats", []))


def shown_before(race) -> dict:
    """展示タブの表示に使う直前情報。通常の取得（before）に展示タイムがまだなければ、
    公開直前の再確認（before_live）を使う。予想・バフ・オッズの計算は before だけを使う（run.recheck_exhibition）。"""
    before = race.get("before") or {}
    if _has_exhibit(before):
        return before
    live = race.get("before_live") or {}
    return live if _has_exhibit(live) else before


def absent_frames(race) -> set:
    """欠場の艇（公式データだけ：出走表・直前情報の行の is-miss、結果の「欠」）。推測では決めない"""
    out = {b["frame"] for b in ((race.get("racelist") or {}).get("boats") or []) if b.get("absent")}
    out |= {b["frame"] for b in ((race.get("before") or {}).get("boats") or []) if b.get("absent")}
    out |= {x["frame"] for x in ((race.get("result") or {}).get("order") or []) if str(x.get("place")) == "欠"}
    return out


def buffs(parts: dict) -> list[tuple[str, int]]:
    """[(名前, +2/+1/-1)]。強い順"""
    out = []
    for k, (names, t1, t2) in BUFF.items():
        v = sum((parts or {}).get(n, 0) for n in names)
        if v >= t1:
            out.append((k, 2 if v >= t2 else 1, v))
        elif v <= -t1:
            out.append((k, -1, v))
    out.sort(key=lambda x: -x[2])
    return [(k, lv) for k, lv, _ in out]
MIN_STARTS = 20
OP_MIN = 15          # 実力補正スコアを出す最低出走数（そのコースで）
OP_MARK = 1.6        # 狙い目とみなすスコア

e = html.escape


# ---------------------------------------------------------------- 小道具
def pct(v, d=0):
    return "-" if v is None else f"{v * 100:.{d}f}%"


def yen(v):
    return "-" if v is None else f"¥{int(v):,}"


def bt(n):
    return f'<span class="bt bt{n}">{n}</span>'


def combo(c):
    return '<span class="combo">' + '<span class="sep">-</span>'.join(bt(x) for x in str(c).split("-")) + "</span>"


def day_parts(dd):
    """'9/22-9/274日目' → ('9/22〜9/27', '4日目')"""
    import re as _re
    dd = dd or ""
    m = _re.search(r"(初日|最終日|\d日目)$", dd)
    suf = m.group(1) if m else ""
    period = dd[: len(dd) - len(suf)].replace("-", "〜")
    return period, suf


def jdate(d):
    return f"{int(d[4:6])}月{int(d[6:8])}日"


def snapshot_dir():
    """速い経路の公開の始めに固めたデータ（tools/fast_loop.py が PUBLISH_DATA_SNAPSHOT で渡す・2026-12-31）。なければ None"""
    d = __import__("os").environ.get("PUBLISH_DATA_SNAPSHOT")
    return Path(d) if d and Path(d).is_dir() else None


def data_file(p):
    """site/data の中のファイルで、固めたデータにあるものはそちらを読む（ページと送るデータを同じ時点にそろえる）"""
    snap = snapshot_dir()
    if snap is not None:
        try:
            q = snap / Path(p).relative_to(DATA)
        except ValueError:
            return p
        if q.is_file():
            return q
    return p


def load_json(p, default=None):
    try:
        return json.loads(Path(data_file(p)).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


# 表示の出し分け。scraper/features.json を変えると、ソースの版が変わるので全ページが作りなおされる
FEATURES = load_json(Path(__file__).with_name('features.json'), {}) or {}
PREMIUM_TAB = FEATURES.get('premium_tab') is True
# ロック画面の「noteメンバーシップのご案内」リンク。https の URL のときだけ出す（features.json で差し替え）
PREMIUM_NOTE_URL = FEATURES.get('premium_note_url') if str(FEATURES.get('premium_note_url') or '').startswith('https://') else ''
PREMIUM_GATE_ITEMS = ('展示', '直線', 'まわり足', '総合')


@lru_cache(maxsize=4)
def _read_ledger(path: str, mtime: float) -> dict:
    return load_json(Path(path), {}) or {}


def _motor_ledger() -> dict:
    """モーターの台帳（motor-periods.json）。○節目の表示に使う。"""
    from . import motor_generation
    path = DATA / motor_generation.FILENAME
    try:
        return _read_ledger(str(path), path.stat().st_mtime)
    except OSError:
        return {}


def premium_gate(kind, title, attrs=''):
    """プレミアムの入口。中身は premium-gate.js がサーバーで照合してから出す。ここには数字を書かない。"""
    note = f' data-note-url="{html.escape(PREMIUM_NOTE_URL)}"' if PREMIUM_NOTE_URL else ''
    items = ''.join(f'<span>{x}<b>—</b></span>' for x in PREMIUM_GATE_ITEMS)
    return (f'<section class="panel premium-panel" data-premium-gate="{kind}"{attrs}{note}><h2>{title}</h2>'
            f'<div class="premium-content" aria-live="polite"><div class="premium-sample" aria-hidden="true">{items}</div>'
            f'<p>ここから先はプレミアムです。</p></div></section>')


def display_confidence(label):
    """Old saved confidence labels remain intact; soften only the UI wording."""
    return '1着軸強め' if label == '鉄板' else label


from itertools import permutations as _perm
COMBO_LIST = [f"{a}-{b}-{c}" for a, b, c in _perm(range(1, 7), 3)]


@lru_cache(maxsize=64)
def _asset_fingerprint(path: Path, modified_ns: int, size: int) -> str:
    """Read each asset once per revision, rather than once per generated page."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


class Page:
    """1ページ分。path はサイトルートからの相対パス（例 race/20260925/kiryu-12.html）"""

    def __init__(self, path: str, absolute: bool = False):
        self.path = path
        self.depth = path.count("/")
        # 404 は深い URL（/race/日付/場-R など）でもそのまま出るので、相対パスだと
        # style.css などがその階層を探して崩れる。absolute のページはルートから書く
        self.absolute = absolute

    def u(self, target: str) -> str:
        if re.search(r'\.html(?:[?#]|$)', target):
            return public_url('/' + target)
        if self.absolute:
            return '/' + target
        return "../" * self.depth + target

    def asset(self, target: str) -> str:
        path = ROOT / 'site' / target
        try:
            stat = path.stat()
            version = _asset_fingerprint(path, stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            return self.u(target)
        return self.u(target) + '?v=' + version

    def render(self, title, desc, body, crumbs=(), script="", noindex=False, og=None):
        nav = [("index.html", "本日のレース", "レース", '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>'),
               ("targets.html", "狙い目レーサー", "狙い目", '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/><circle cx="12" cy="12" r=".8"/>'),
               ("racer/index.html", "情報検索", "情報検索", '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>'),
               ("stats.html", "実績と根拠", "実績", '<path d="M4 20h16M6 16l4-5 3 3 5-7"/>'),
               ("mynote.html", "マイノート", "ノート", '<path d="M6 3h10l3 3v15H6z"/><path d="M9 9h7M9 13h7M9 17h4"/>')]
        nav_keys = {'index.html':'home', 'stats.html':'stats', 'targets.html':'targets', 'racer/index.html':'search', 'mynote.html':'note'}
        navh = "".join(f'<a href="{self.u(h)}" data-k="{nav_keys[h]}"{" aria-current=page" if h == self.path or h == "stats.html" and self.path == "logic.html" or h == "racer/index.html" and (self.path.startswith("players") or self.path == "database/season.html") else ""}><svg class="ic" viewBox="0 0 24 24" aria-hidden="true">{ic}</svg><span class="l">{t}</span><span class="s">{st}</span></a>' for h, t, st, ic in nav)
        crumbs = [("index.html", "トップ")] + list(crumbs)
        bc = " › ".join(f'<a href="{self.u(h)}">{e(t)}</a>' if h else e(t) for h, t in crumbs)
        canonical = SITE_URL + self.u(self.path)
        body = tight_racer_names(html_links(body, self.path, SITE_URL))
        ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": t, **({"item": SITE_URL + self.u(h)} if h else {})} for i, (h, t) in enumerate(crumbs)]}
        return f"""<!doctype html>
<html lang="ja" data-theme="dark"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<meta name="google-site-verification" content="u6sE4KPLKHHUt4FLbl3alvE1NNQr2HX5pfEkxxjivM8" />
<link rel="canonical" href="{e(canonical)}">
<meta property="og:url" content="{e(canonical)}">
{'<meta name="robots" content="noindex">' if noindex else ''}
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc)}"><meta property="og:type" content="website">
<meta property="og:image" content="{SITE_URL}/{og or 'img/og.jpg'}"><meta name="twitter:card" content="summary_large_image"><meta property="og:site_name" content="{SITE_NAME}">
<meta name="theme-color" content="#05080B">
<link rel="manifest" href="{self.asset('manifest.webmanifest')}">
<link rel="apple-touch-icon" sizes="180x180" href="{self.u('img/pwa-180-v2.png')}">
<meta name="apple-mobile-web-app-title" content="艇ろぐ">
<meta name="apple-mobile-web-app-capable" content="yes">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600;700&family=Noto+Sans+JP:wght@400;500;700;900&display=swap">
<link rel="stylesheet" href="{self.asset('style.css')}">
<script>window.SITE_ROOT = "{self.u('')}";</script>
<script src="{self.asset('config.js')}"></script>
<script src="{self.asset('clock.js')}" defer></script>
<script src="{self.asset('note-store.js')}" defer></script>
<script src="{self.asset('note-account.js')}" defer></script>
<script src="{self.asset('note.js')}" defer></script>
{f'<script src="{self.asset("premium.js")}" defer></script>' if self.path == 'mynote.html' else ''}
{f'<script src="{self.asset("premium-gate.js")}" defer></script>' if (self.path.startswith('race/') and PREMIUM_TAB) or self.path == 'premium.html' else ''}
<script src="{self.asset('race-notifications.js')}" defer></script>
<script src="{self.asset('pwa.js')}" defer></script>
<script src="{self.asset('freshness.js')}" defer></script>
{f'<script src="{self.asset("dwell.js")}" defer></script>' if self.path == 'index.html' else ''}
<script src="{self.asset('land.js')}" defer></script>
<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>
{'<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@type": "WebSite", "name": SITE_NAME, "alternateName": "teilog", "url": SITE_URL + "/", "inLanguage": "ja"}, ensure_ascii=False) + '</script>' if self.path == 'index.html' else ''}
</head><body{' class="guide"' if self.path in ('premium.html', 'mynote.html') else ' class="home"' if self.path == 'index.html' else ''}>
<header class="top"><div class="wrap">
  <a class="brand" href="{self.u('index.html')}"><img src="{self.u('img/boat-v2.webp')}" width="58" height="34" alt=""><span>{SITE_NAME}</span></a>
  {f'<span class="tagline">{e(TAGLINE)}</span>' if TAGLINE else ''}
  <nav class="nav">{navh}<a class="nav-login" href="{self.u('mynote.html')}#note-account"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M10 17l5-5-5-5M15 12H3M14 4h5a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-5"/></svg><span class="l" data-login-link>ログイン</span><span class="s" data-login-link>ログイン</span></a></nav>
</div></header>
<main class="wrap">
{'' if self.path == 'index.html' else f'<p class="crumbs">{bc}</p>'}
{body}
{f'<p class="sub"><a href="{self.u("install.html")}">ホーム画面に追加 →</a></p>' if self.path == 'mynote.html' else ''}
</main>
<footer><div class="wrap">
  <p>掲載している買い目・データは過去の公式データと直前情報にもとづく参考情報で、的中や利益を保証するものではありません。舟券の購入はご自身の判断と責任でお願いします。</p>
  <p>20歳未満の方は舟券を購入できません。のめり込みに注意し、無理のない範囲でお楽しみください。</p>
  <p>レースデータ出典：<a href="https://www.boatrace.jp/" rel="noopener" target="_blank">BOAT RACE オフィシャルウェブサイト</a>　／　<a href="{self.u('weekly.html')}">週ごとの成績</a>　／　<a href="{self.u('premium.html')}">プレミアム</a>　／　<a href="{self.u('about.html')}">運営者情報・プライバシーポリシー</a>　／　{X_PROFILE_LINK}</p>
  <p><a href="{self.u('odds.html')}">今日の競艇オッズ一覧</a>　／　<a href="{self.u('results.html')}">結果・払戻金一覧</a>　／　<a href="{self.u('motor.html')}">モーター一覧</a>　／　<a href="{self.u('install.html')}">ホーム画面に追加する方法</a></p>
</div></footer>
{script}
</body></html>"""


def _tagline():
    rep = load_json(Path(__file__).parent / "model_report.json", {}) or {}
    n = (rep.get("n_train") or 0) + (rep.get("n_test") or 0)
    per = rep.get("period") or {}
    try:
        y0 = int(per["train"][0][:4]); y1 = int(per["test"][1][:4])
        years = max(1, round((datetime.strptime(per["test"][1], "%Y%m%d") - datetime.strptime(per["train"][0], "%Y%m%d")).days / 365))
    except Exception:
        return "全場の出走表・展示・オッズから買い目を判定"
    man = f"約{n // 10000}万" if n >= 10000 else f"{n:,}"
    return f"過去{years}年・{man}レースのデータで予想"


TAGLINE = _tagline()


class Site:
    def __init__(self, now: datetime | None = None):
        self.now = now or datetime.now(JST)
        self.files: dict[str, str] = {}
        self.bins: dict[str, bytes] = {}   # 画像（OGP）
        self.S = load_stats()
        self.racers = (load_json(Path(__file__).parent / "racers.json", {}) or {}).get("racers", {})
        self.idx = load_json(DATA / "index.json", {"date": self.now.strftime("%Y%m%d"), "venues": []})
        self.next_meetings = load_json(DATA / 'next_meetings.json', {}) or {}
        self.report = load_json(Path(__file__).parent / "model_report.json", {})
        op_report = overperf.load() or {}
        self.op = op_report.get("oe", {})
        self.op_methods = op_report.get("course_methods", {})
        self.op_since = op_report.get("since", "")
        self.op_through = op_report.get("methods_through", "")
        self.exs = load_exstats()
        self.cst = coursest.load()
        from .exhibition_views import catalog
        self.exhibition_records = catalog(load_json(DATA / 'exhibition/index.json', {}) or {})
        self.exhibition_research = (load_json(DATA / 'exhibition/research.json', {}) or {}).get('records', [])

    def put(self, path, text):
        if getattr(self, 'stream_output', False) and path.startswith(('racer/', 'database/')):
            f=OUT/path
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_text(text,encoding='utf-8')
            self.files[path]=''
            self._streamed.add(path)
            return
        self.files[path] = text

    # ------------------------------------------------------------ 共通の計算
    def nat(self, c):
        n = self.S.nc[c]
        return [n[i] / n[0] if n[0] else 0 for i in range(10)]

    def racer_course(self, toban, c):
        me = self.S.rc[toban][c]
        return me

    def shrunk_ratio(self, toban, c):
        me, nt = self.S.rc[toban][c], self.S.nc[c]
        p = nt[1] / nt[0] if nt[0] else 0.1
        return ((me[1] + 20 * p) / (me[0] + 20)) / p if p else 1

    def op_of(self, toban, c):
        """(出走, 実際の1着, 実力どおりなら取れた1着, 実力補正スコア)"""
        v = self.op.get(toban, {}).get(str(c))
        if not v:
            return None
        return v[0], v[1], v[2], overperf.score(v[1], v[2])

    def race_page_from(self):
        """レースのページを作るいちばん古い日（race_days.RACE_PAGE_DAYS）"""
        from .race_days import race_page_from
        return race_page_from((getattr(self, "idx", None) or {}).get("date") or self.now.strftime("%Y%m%d"))

    def race_link(self, page, d, jcd, rno):
        if d < self.race_page_from():   # ページを作らない古い日は、その日の開催ページの場の位置へ
            return page.u(f"races/{d}.html") + f"#v{jcd}"
        return page.u(f"race/{d}/{SLUG[jcd]}-{rno}.html")

    def databank_ready(self):
        """データバンクのページ（database/）を作るか。racer_database.load と同じ条件（集計済みの catalog が今日以前）"""
        if not hasattr(self, '_databank_ready'):
            from .database_sources import BASE as DB_BASE, read_json as db_read
            catalog = db_read(DB_BASE / 'catalog.json.gz') or {}
            self._databank_ready = bool(catalog) and catalog.get('as_of', '9') <= self.now.strftime('%Y%m%d')
        return self._databank_ready

    def racer_link(self, page, toban):
        return page.u(f"racer/{toban}.html") if toban in self.racers else None

    def racer_name(self, toban, fallback=""):
        return self.racers.get(toban, {}).get("name") or fallback

    @staticmethod
    def plain_name(name):
        """title・見出し用の選手名。公式データの字間スペース（「桐 生 順 平」など）を詰める。名簿のデータ自体は変えない。"""
        return re.sub(r'\s+', '', str(name or ''))

    # ------------------------------------------------------------ レース
    def reco_block(self, race, res):
        if race.get('primary_slip'):
            return '<section class="panel"><h2>採用予想のオッズ</h2><p class="primary-note">買い目は出走表タブの採用予想に一本化しています。以下でオッズの変動を確認できます。</p></section>'
        r = race.get("reco")
        if not r or r["verdict"] in ("推奨", "見送り"):
            # 基本は上の「本線・押さえ」。合成5倍に絞るのは自信ありのときだけ
            return ""
        head = f'<small>{e(r.get("at", ""))}時点のオッズ{"（暫定。締切7分前以降で確定）" if r.get("final") is False else ""}</small>'
        if r["verdict"] == "購入非推奨" and (race.get("prediction") or {}).get("in_worry"):
            return (f'<section class="panel vp skip"><h2>見送り（イン人気過剰） {head}</h2>'
                    f'<p>本命 {combo(r["top"]["combo"])} が <b class="num">{r["top"]["odds"]}倍</b> まで売れていて、人気はインの逃げに集中しています。'
                    f'一方で下の「イン不安」の材料があり、この人気ほどインが安泰とは言えません。本命を買うには安すぎ、外から組むには根拠が足りないため、このレースは見送りにしています。</p>'
                    + (f'<p class="sub">結果 {combo(res["trifecta"])} {yen(res["trifecta_payout"])}</p>' if res else "") + "</section>")
        if r["verdict"] == "購入非推奨":
            return (f'<section class="panel vp skip"><h2>購入非推奨（ガチガチ） {head}</h2>'
                    f'<p>AIの本命 {combo(r["top"]["combo"])} が <b class="num">{r["top"]["odds"]}倍</b>。人気が集中していて、合成オッズ{r["rule"]["min_comp"]:g}倍以上で組むと本命を外すことになるため、購入をおすすめしません。</p>'
                    + (f'<p class="sub">結果 {combo(res["trifecta"])} {yen(res["trifecta_payout"])}</p>' if res else "") + "</section>")
        if not r["bets"]:
            return f'<section class="panel vp skip"><h2>見送り {head}</h2><p>条件を満たす買い目が組めませんでした。</p></section>'
        total = sum(r["alloc"].values())
        fin = race.get("odds_final")
        def fo(c):
            if not fin:
                return ""
            j = COMBO_LIST.index(c)
            return f'{fin[j]}倍' if fin[j] else "-"
        rows = "".join(
            f'<tr class="{"won" if res and res["trifecta"] == b["combo"] else ""}"><td>{combo(b["combo"])}</td><td class="r num">{b["odds"]}倍</td>'
            + (f'<td class="r num"><b>{fo(b["combo"])}</b></td>' if fin else "")
            + f'<td class="r num">{yen(r["alloc"].get(b["combo"]))}</td>'
            + ("" if fin else f'<td class="r num">{yen(round(r["alloc"].get(b["combo"], 0) * b["odds"]))}</td>')
            + f'<td class="r num sub">{pct(b["p"], 1)}</td></tr>' for b in r["bets"])
        result = ""
        if res:
            hit = race.get("r_hit")
            ret = race.get("r_return", 0)
            inv = race.get("r_invest", total)
            result = (f'<p><span class="pill {"hit" if hit else "miss"}">{"的中" if hit else "不的中"}</span> 結果 {combo(res["trifecta"])} {yen(res["trifecta_payout"])}</p>'
                      f'<p><b>実際の払戻 {yen(ret)}</b>（{yen(inv)}で購入・回収率 {pct(ret / inv if inv else 0)}）。'
                      f'<span class="sub">上の配分は{e(r.get("at", ""))}時点のオッズで組んだもので、締切までに人気の目ほどオッズが下がるため、確定オッズでの払戻は見込みより少なくなることがあります。</span></p>')
        conf = r["verdict"] == "自信あり"
        return f"""<section class="panel vp go"><h2><span class="chip cf">自信あり</span> 本線・押さえから合成{r['rule']['min_comp']:g}倍以上に絞った買い目 {head}</h2>
<div class="tiles"><div class="tile"><small>合成オッズ</small><b>{r['comp']:.2f}倍</b></div><div class="tile"><small>点数</small><b>{len(r['bets'])}点</b></div>
<div class="tile"><small>的中見込み（オッズから）</small><b>{pct(r['market_hit'])}</b></div><div class="tile"><small>AIの見込み</small><b>{pct(r['ai_hit'])}</b></div></div>
<div class="tbl-wrap"><table><thead><tr><th>3連単</th><th class="r">{e(r.get("at", ""))}時点</th>{'<th class="r">確定オッズ</th>' if fin else ''}<th class="r">配分（計{yen(total)}）</th>{'' if fin else '<th class="r">当たれば</th>'}<th class="r">AI確率</th></tr></thead><tbody>{rows}</tbody></table></div>
{f'<p>この配分なら、{e(r.get("at", ""))}時点のオッズで、どれが当たっても <b class="num">{yen(r["alloc_min_return"])}</b> 以上（実質 <b class="num">{r["alloc_min_return"] / total:.2f}倍</b>）。<span class="sub">締切直前は人気の目のオッズが下がりやすいので、購入直前のオッズで確かめてください。</span></p>' if r.get('alloc_min_return') and not res else ''}
{result}
<p class="sub">本線・押さえの中から、AIの確率が高い順に合成オッズが{r['rule']['min_comp']:g}倍を下回らない範囲で選び、AIの的中見込みが{r['rule']['confident_ai'] * 100:.0f}%以上、かつオッズから見た見込みの{r['rule'].get('confident_edge', 1):g}倍以上ある（市場よりAIが強く見ている）レースだけ「自信あり」として出しています（本線・押さえ以外の目は使いません）。合成オッズ ＝ 1 ÷（1/オッズ① ＋ 1/オッズ② ＋ …）。</p></section>"""

    def day_means(self, d, jcd):
        """その日・その場で、ここまでに出た展示タイム／オリジナル展示の平均（項目ごと）"""
        key = (d, jcd)
        cache = getattr(self, "_dm", None)
        if cache is None:
            cache = self._dm = {}
        if key in cache:
            return cache[key]
        acc = {}
        for p in (DATA / "races" / d).glob(f"{jcd}*.json"):
            r = load_json(p, {}) or {}
            for b in (r.get("before") or {}).get("boats", []):
                if b.get("exhibit_time"):
                    acc.setdefault("展示タイム", []).append(b["exhibit_time"])
            ot = r.get("oriten")
            if ot:
                for i, it in enumerate(ot.get("items", [])):
                    for v in ot.get("rows", {}).values():
                        if i < len(v) and v[i]:
                            acc.setdefault(it, []).append(v[i])
        cache[key] = {k: (sum(v) / len(v), len(v)) for k, v in acc.items() if len(v) >= 12}
        return cache[key]

    def meet_ex(self, d, jcd, toban, rno):
        """今節（その場で日をあけずに続いている開催）のこれまでの展示タイム平均と走数。このレースより前の分だけ"""
        if not d or not toban:
            return None
        if getattr(self, "_mx", None) is None:
            self._mx = defaultdict(list)
            since = (self.now - timedelta(days=RACE_KEEP_DAYS + 8)).strftime("%Y%m%d")
            for r in load_all(since):
                for x in r[11]:
                    if len(x) > 6 and x[6]:
                        self._mx[(x[1], r[1])].append((r[0], x[6] / 100))
        tk = ("today", d, jcd)
        if tk not in self._mx:
            for p in (DATA / "races" / d).glob(f"{jcd}*.json"):
                r = load_json(p, {}) or {}
                tb = {b["frame"]: b.get("toban") for b in (r.get("racelist") or {}).get("boats", [])}
                for b in (r.get("before") or {}).get("boats", []):
                    if b.get("exhibit_time") and tb.get(b.get("frame")):
                        self._mx[tk].append((tb[b["frame"]], r.get("rno", 99), b["exhibit_time"]))
        xs = [x for t, n, x in self._mx[tk] if t == toban and n < rno]
        cur = datetime.strptime(d, "%Y%m%d")
        for day, x in sorted(self._mx.get((toban, jcd), []), reverse=True):
            if day >= d:
                continue
            dt = datetime.strptime(day, "%Y%m%d")
            if (cur - dt).days > 2:
                break
            cur = dt
            xs.append(x)
        return (sum(xs) / len(xs), len(xs)) if xs else None

    def ex_top(self, toban):
        """過去2年で展示タイムが6艇中1位だった割合（30走以上の選手だけ）"""
        v = self.exs.get(toban)
        return (v[1] / v[0], v[0]) if v and v[0] >= 30 else None

    @staticmethod
    def buff_chips(bf):
        return "".join(f'<span class="buff {"up" if lv > 0 else "dn"}">{"▲▲" if lv == 2 else ("▲" if lv == 1 else "▼")}{e(k)}</span>' for k, lv in bf)

    # AIの見立て：要因5つを、全艇で同じ位置に並べて点灯させる（コース／場／スタート／展示／モーター）
    SLOTS = (("得意コース", "コース"), ("得意場", "場"), ("スタート", "スタート"), ("展示", "展示"), ("モーター", "モーター"))

    @classmethod
    def buff_slots(cls, bf):
        lv = dict(bf)
        out = []
        for key, label in cls.SLOTS:
            v = lv.get(key, 0)
            state, mark = {2: ("up2", "▲▲"), 1: ("up", "▲"), -1: ("dn", "▼")}.get(v, ("off", ""))
            name = f'{mark}{key}' if mark else f'{key}（該当なし）'
            out.append(f'<span class="slot slot-{state}" aria-label="{e(name)}" title="{e(name)}">{e(label)}</span>')
        return '<div class="ai-slots">' + "".join(out) + '</div>'

    def ai_block(self, p, names):
        """AIの見立て：1着・2着以内・3着以内の確率を棒で。各艇を押し上げている要素（バフ）を下に"""
        boats = sorted(p.get("boats") or [], key=lambda b: b["frame"])
        if not boats or boats[0].get("p_win") is None:
            return ""
        rows, full = [], []
        for b in boats:
            w1, w2, w3 = (round((b.get(k) or 0) * 100) for k in ("p_win", "p_top2", "p_top3"))
            bf = buffs(b.get("parts"))
            if sum(1 for _, lv in bf if lv > 0) >= BUFF_ALL and not b.get("absent"):
                full.append((b, bf))
            tr = None if b.get("absent") else buff_tier(bf, b.get("course"), b.get("class"))
            tag = {"gold": '<span class="tier-tag">金バフ</span>', "silver": '<span class="tier-tag">銀バフ</span>'}.get(tr, "")
            if b.get("absent"):
                tag = '<span class="pill absent-tag">欠場</span>'
            rows.append(f'<div class="ai-r{" tier-" + tr if tr else ""}{" is-absent" if b.get("absent") else ""}"><div class="ai-n">{bt(b["frame"])}<span>{e(names.get(b["frame"], "").split(" ")[0])}</span>{tag}</div>'
                        f'<div class="ai-t" title="1着{w1}%・2着以内{w2}%・3着以内{w3}%"><i class="ai3" style="width:{w3}%"></i><i class="ai2" style="width:{w2}%"></i><i class="ai1" style="width:{w1}%"></i></div>'
                        f'<div class="ai-v num"><b>{w1}%</b></div>'
                        + f'<div class="ai-b">{self.buff_slots(bf)}</div>' + "</div>")
        top = ""
        for b, bf in full:
            top += (f'<div class="buffall"><p style="margin:0"><b class="tl">全部のせ（▲4つ以上）</b><br>{bt(b["frame"])} {e(names.get(b["frame"], ""))}（{b["course"]}コース）</p>'
                    f'<div>{self.buff_chips([x for x in bf if x[1] > 0])}</div><small>AIの見込み：1着 {b["p_win"] * 100:.0f}%・3着以内 {(b.get("p_top3") or 0) * 100:.0f}%</small></div>')
        return (f'<section class="panel" style="display:grid;gap:10px"><h2>AIの見立て <small>{e(p.get("stage", ""))}予想</small></h2>{top}'
                f'<div class="ai-lg"><span><i class="ai1"></i>1着</span><span><i class="ai2"></i>2着以内</span><span><i class="ai3"></i>3着以内</span></div>'
                f'<div class="ai-rows">{"".join(rows)}</div>'
                '<p class="sub">棒の濃い部分が1着、だんだんうすくなって2着以内・3着以内の確率（右の数字は1着。棒をタップすると全部の数字）。下の5つの枠は、AIがその艇を見ている理由（得意コース・得意場・スタート・展示・モーター）。'
                '緑の枠が▲（強み）、緑でぬったものが▲▲（とくに強い）、灰色の枠が▼（弱み）、うすい文字は該当なし。<b>金バフ</b>は▲▲モーターと▲展示、<b>銀バフ</b>は▲モーターと▲展示がそろったとき（1コースのA1選手には付けない）。'
                '過去（確定オッズのある約5.2万レース）では、▲なしの艇の1着が12%に対し、金バフは26%で、オッズの見込み（23%）の1.12倍。'
                '銀バフは1着22%で、オッズの見込みとほぼ同じ（1.02倍）。控除率があるので、これだけで儲かるわけではありません。</p></section>')

    def cond_block(self, jcd, p, boats):
        """各艇の「今日のコース」での直近2年の成績を、全体・この場・今日の風・今日の波に分けて出す"""
        R, A = self.cst.get("r") or {}, self.cst.get("all") or {}
        if not R or not boats:
            return ""
        wd = p.get("wind") or {}
        wt = coursest.wind_type(wd.get("tail") or 0, wd.get("speed")) if wd.get("type") else None
        hk = coursest.wave_key(p.get("wave_cm"))
        wl = {"弱い": "風2m以下"}.get(wt, wt) if wt else "風（展示後）"
        cols = [("a", "全体"), ("v" + jcd, "この場"), (("w" + wt) if wt else None, wl),
                (hk, f"波{coursest.WAVE[int(hk[1])]}" if hk else "波（展示後）")]

        def cell(t, c, k):
            v = (R.get(t, {}).get(str(c)) or {}).get(k) if k else None
            if not v or v[0] < 5:
                return '<td class="r num sub">-</td>'
            av = (A.get(str(c)) or {}).get(k) or (A.get(str(c)) or {}).get("a")
            w, base = v[1] / v[0], (av[1] / av[0] if av and av[0] else 0)
            wc = "dgood" if v[0] >= 10 and base and w >= base * 1.3 + 0.01 else ("dbad" if v[0] >= 10 and base and w <= base * 0.7 - 0.01 else "")
            st = f"ST{v[3] / v[4] / 100:.2f}".replace("ST0.", "ST.") if v[4] >= 3 else ""
            return f'<td class="r num"><b class="{wc}">{w * 100:.0f}%</b><br><small class="sub">{st}<br>{v[0]}走</small></td>'
        rows = []
        for b in sorted(boats, key=lambda b: b["course"]):
            rows.append(f'<tr><td><span class="cond-person">{bt(b["frame"])} <span>{e(b["name"])}</span></span><small class="sub">{b["course"]}コース</small></td>'
                        + "".join(cell(b["toban"], b["course"], k) for k, _ in cols) + "</tr>")
        head = "".join(f'<th class="r">{e(lab)}</th>' for _, lab in cols)
        return (f'<section class="panel"><h2>このコースの成績 <small>直近2年・上から1着率・平均ST・走数</small></h2>'
                f'<div class="tbl-wrap"><table class="cond"><thead><tr><th>艇</th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                f'<p class="sub">今日のコース（展示後は進入）での成績。1着率の緑は同じ条件の平均の1.3倍以上、赤は0.7倍以下。5走未満は「-」。</p></section>')

    def meeting_block(self, d, jcd, race, page):
        from .meeting_views import block
        return block(self, DATA, load_all, d, jcd, race, page, bt, e, SLUG)

    def konsetsu_block(self, d, jcd, race):
        """出走表の下の「今節成績」。(表の下の1行, 区画)"""
        from .meeting_views import racelist_block
        return racelist_block(self, DATA, load_all, d, jcd, race, bt, e)

    def meeting_cache_inputs(self, day):
        from .meeting_views import cache_inputs
        return cache_inputs(self, DATA, day)

    def live_ex_on(self, d, race) -> bool:
        """展示の速報（site/live-exhibition.js）を待つページか。今日・結果前・出走表あり・静的にまだ展示がないレースだけ。
        速報は表示だけで、予想・買い目・バフの計算は静的の取得（before）のまま。"""
        return (d == (getattr(self, "idx", None) or {}).get("date") and not (race.get("result") or {}).get("finished")
                and bool((race.get("racelist") or {}).get("boats")) and bool(race.get("deadline"))
                and not _has_exhibit(shown_before(race)))

    def slit_boat_files(self):
        """スタート展示の艇の絵（img/slit-boat-N.svg）。静的の図と速報の図の両方が使う"""
        for f, (hull, ink) in self.BOAT.items():
            self.bins[f'img/slit-boat-{f}.svg'] = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 70">'
                + self.boat_svg(165, 35, hull, ink, f) + '</svg>').encode('utf-8')

    def ex_tab(self, d, jcd, rno, race, p):
        """6艇のタイム一覧を先頭に。重複しない補足比較は閉じておく。"""
        rl = (race.get("racelist") or {}).get("boats") or []
        bi = shown_before(race)
        live = bool(race.get("before_live")) and bi is race.get("before_live")   # 再確認の分を表示している
        bx = {b["frame"]: b for b in bi.get("boats", [])}
        rows = []
        for b in rl:
            f, x = b["frame"], bx.get(b["frame"], {})
            t = self.ex_top(b.get("toban", ""))
            tl = x.get("tilt")
            tc = f'<span class="{"dgood" if t[0] >= 0.25 else ""}">{t[0] * 100:.0f}%</span>' if t else "-"
            lc = f"{tl:+.1f}" if tl is not None else "-"
            rows.append(f'<tr><td><span class="ex-boat">{bt(f)} <span>{e(b.get("name", ""))}</span></span></td>'
                        f'<td class="r num" data-label="いつもの1位率">{tc}</td><td class="r num" data-label="チルト">{lc}</td></tr>')
        reference = ''
        if rows:
            reference = (f'<details class="panel ex-reference ex-compact" id="ex-reference"><summary>普段との比較／チルト</summary>'
                         f'<div class="tbl-wrap"><table class="t-ex"><thead><tr><th>艇</th><th class="r">通常の<br>展示1位率</th><th class="r">チルト</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                         '<p class="sub">展示1位率は、過去2年で展示タイムが1位だった割合（25％以上は緑）。今節の平均は出走表タブの「今節成績」へ。</p></details>')
        times = self.oriten_block(race, p)
        from .parts_view import block as parts_block
        parts = parts_block(race, bt)
        # 「本番STの目安」ページは今日の分だけ作る。過去のレースからは張らない（リンク切れになる）
        st_link = Page(f"race/{d}/{SLUG[jcd]}-{rno}.html").u(f'race/{d}/{SLUG[jcd]}-{rno}-st.html') if d == (getattr(self, "idx", None) or {}).get("date") else ""
        slit = self.slit_block(race, st_link)
        waiting = '<p class="sub">展示の取得待ちです。取得できた項目から表示します。</p>' if not bx else ''
        early = '<p class="ex-data-status">展示は先に表示しています（AI予想への反映は次の更新）。</p>' if live else ''
        if self.live_ex_on(d, race):
            # 速報の差し込み口。届くまでは見えない（静的の表示は変えない）
            page = Page(f"race/{d}/{SLUG[jcd]}-{rno}.html")
            early = '<p id="live-ex-status" class="ex-data-status" hidden></p>'
            waiting = f'<div data-live-ex-wait>{waiting}</div>' if waiting else ''
            if not slit:
                self.slit_boat_files()
                link = f' data-st-link="{e(st_link)}"' if st_link else ''
                slit = f'<div id="live-ex-slit" data-boats-root="{page.u("img/")}"{link} hidden></div>'
        return early + times + parts + reference + waiting + slit

    def oriten_block(self, race, fallback=None):
        """展示の数字（公式の展示タイム＋各場のオリジナル展示データ）。各項目で速い順に順位をつける"""
        from .meeting_views import late_exhibition
        late = None if race.get("oriten") or race.get("oriten_live") else late_exhibition(self, DATA, race)
        ot = race.get("oriten") or race.get("oriten_live") or late
        bi = shown_before(race)
        ex = {str(b["frame"]): b.get("exhibit_time") for b in bi.get("boats", [])}
        for b in (fallback or {}).get('boats', []):
            key = str(b['frame'])
            if not ex.get(key) and b.get('exhibit_time'):
                ex[key] = b['exhibit_time']
        if not ot and not any(ex.values()) and not (race.get('racelist') or {}).get('boats'):
            return ""
        items = ['展示タイム'] + [it for it in (ot['items'] if ot else []) if it != '展示タイム']
        cols = {}
        cols["展示タイム"] = ex
        for i, it in enumerate(ot["items"] if ot else []):
            cols[it] = {f: (v[i] if i < len(v) else None) for f, v in ot["rows"].items()}
        rank = {}
        for it, col in cols.items():
            vals = sorted(v for v in col.values() if v)
            rank[it] = {f: (vals.index(v) + 1 if v else None) for f, v in col.items()}
        names = {str(b["frame"]): b.get("name", "") for b in (race.get("racelist") or {}).get("boats", [])}
        head = "".join(f'<th class="r">{e("展示T" if it == "展示タイム" else it)}</th>' for it in items)
        rows = []
        for f in map(str, range(1, 7)):
            cells = []
            for it in items:
                v, r = cols[it].get(f), rank[it].get(f)
                cls = "best" if r == 1 else ("second" if r == 2 else ("sub" if r and r >= 5 else ""))
                cells.append(f'<td class="r num {cls}" data-label="{e(it)}"><span class="ex-value">{f"{v:.2f}" if v else "-"}</span><small class="sub ex-rank">{f" {r}位" if r else ""}</small></td>')
            rows.append(f'<tr><td><span class="ex-boat">{bt(int(f))}<span>{e(re.sub(r"[ 　]", "", names.get(f, "")))}</span></span></td>{"".join(cells)}</tr>')
        tops = []
        for it in items:
            best = [f for f, r in rank[it].items() if r == 1]
            if best:
                tops.append(f"{it}1位 {'・'.join(best)}号艇")
        note = ("展示タイムは公式、一周・まわり足・直線などは各レース場が独自に計測したオリジナル展示データ（BOATCAST掲載）。数字が小さいほど速い。" if ot else "展示タイムは公式。数字が小さいほど速い。")
        note += "各項目の1位は金、2位はティールの色。"
        if late:
            note += "詳細展示は締切後に補完した公式掲載値です（締切前の予想には未使用）。"
        return (f'<section class="panel ex-compact ex-primary"><h2>展示タイム・足の比較</h2>'
                + ('' if ot else '<p class="ex-data-status">詳細展示は未取得（一周・まわり足・直線）。展示タイムだけ表示しています。</p>')
                +
                f'<div class="tbl-wrap"><table class="t-ori{" ex-many" if len(items) > 4 else ""}{" ex-dense" if len(items) > 5 else ""}"><thead><tr><th>艇</th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                f'<details class="ex-explain"><summary>順位の見方</summary><p class="sub">{e("・".join(tops))}</p><p class="sub">{note}</p></details></section>')

    def worry_block(self, p):
        w = p.get("in_worry")
        if not w:
            return ""
        inb = next((b for b in p.get("boats", []) if b.get("course") == 1), {})
        att = next((b for b in p.get("boats", []) if b.get("frame") == w["attacker"]), {})
        rs = "".join(f"<li>{e(x)}</li>" for x in w.get("reasons", []))
        if w.get("by") == "fstart":
            return f"""<section class="panel worry lv1"><h2><span class="chip iw1">イン不安</span> {bt(inb.get('frame', 1))} {e(inb.get('name', ''))}のスタートに注意</h2>
<ul class="comments">{rs}</ul>
<p class="sub">過去2年、F持ちでF後のスタートが遅めの1コースは、同じ級別の選手と比べて1着率が6〜9ポイント低く（A1 72→66%、A2 60→51%、B1 41→33%）、決まり手は差しより<b>まくり</b>が増えます（まくり 15→22%）。3連単の配当の中央値も2,490円→3,120円と高めでした。</p></section>"""
        if w.get("by") == "exdrop":
            return f"""<section class="panel worry lv1"><h2><span class="chip iw1">イン不安</span> {bt(inb.get('frame', 1))} {e(inb.get('name', ''))}の足に注意</h2>
<ul class="comments">{rs}</ul>
<p class="sub">過去3年、インの展示タイムの順位がその選手のいつもの順位より3つ以上悪かったレース（1,614件）では、インの1着は<b>50.0%</b>（全レース55.7%）。オッズはそれでもインを52%前後と見ていて、実際（46%）より高く評価しがちでした（件数が少ないため参考）。</p></section>"""
        return f"""<section class="panel worry lv{w['level']}"><h2><span class="chip iw{w['level']}">イン不安</span> {bt(inb.get('frame', 1))} {e(inb.get('name', ''))}は逃げ切れない可能性</h2>
<ul class="comments">{rs}<li>一番かみ合う攻め手は {bt(att.get('frame', 0))} {e(att.get('name', ''))}（{att.get('course', '')}コース）。</li></ul>
<p class="sub">過去1年で同じ条件（インのコース成績が下位・攻め手がかみ合う）だったレース{w['hist_races']}件では、インの1着は<b>{pct(w['hist_in_win'])}</b>（全レースでは{pct(w['hist_all'])}）。
ただし3〜4回に1回はインが逃げていて、インを買い目から外すと的中・回収率とも下がったため、推奨買い目は確率どおりに組んでいます。外から狙うかどうかの判断材料にしてください。</p></section>"""

    def fstart_block(self, p):
        fs = p.get("fstart") or []
        if not fs:
            return ""
        li = []
        for j in fs:
            head = f'{bt(j["frame"])} {e(j["name"])}（F{j.get("f_count", 1)}・{j["course"]}コース）'
            if j.get("slow") is None:
                li.append(f"<li>{head}：F後にこのコースで走ったのは{j['n']}回で、判断できるほどのデータがありません。</li>")
                continue
            pre = f"（F前は平均ST {j['pre_st'] / 100:.2f}・{j['pre_rank']:.1f}番目）" if j.get("pre_n") else ""
            base = f"F後のこのコース{j['n']}走で平均ST {j['st'] / 100:.2f}・スタート順は平均{j['rank']:.1f}番目{pre}。"
            if j["slow"] and j["course"] == 1:
                tail = "スタートで後手を踏みやすく、イン逃げには不安があります。"
            elif j["slow"] and j["course"] < 6:
                tail = f"内から壁になりにくく、{j['course'] + 1}コースの攻めが決まりやすい形です。"
            elif j["slow"]:
                tail = "スタートは控えめですが、6コースから3着に残る分にはF持ちの影響は小さめです。"
            else:
                tail = "F後もスタートは遅れておらず、F持ちの影響は小さそうです。"
            li.append(f"<li>{head}：{base}{tail}</li>")
        return f"""<section class="panel"><h2>F持ちのスタート <small>フライング後、同じコースでのスタートの変化</small></h2>
<ul class="comments">{"".join(li)}</ul>
<p class="sub">過去2年：F後のスタート順が平均4番目以降の選手が2・3コースにいると、すぐ外の艇の1着率が同じ級の平均より1〜2ポイント高い。</p></section>"""

    # ------------------------------------------------------------ スタート展示（スリット図）
    BOAT = {1: ("#F4F6F8", "#1B1B1B"), 2: ("#23272B", "#FFFFFF"), 3: ("#E0362C", "#FFFFFF"),
            4: ("#2566D0", "#FFFFFF"), 5: ("#F2D231", "#1B1B1B"), 6: ("#2E9D4E", "#FFFFFF")}

    @staticmethod
    def boat_svg(nx, wy, hull, ink, num):
        """人が乗り込んだ競走艇を上から描く。艇首は nx、進行方向は右。"""
        return (f'<g transform="translate({nx:.1f},{wy})">'
                # 後流は船尾から広がり、船体には接地感のある落ち影をつける
                f'<path d="M-132 -3 Q-119 -8 -105 -5 M-136 0 Q-118 -2 -101 0 M-132 3 Q-119 8 -105 5 M-113 -10 Q-101 -7 -91 -5 M-113 10 Q-101 7 -91 5" fill="none" stroke="#b5e8f2" stroke-opacity=".42" stroke-width="1.1" stroke-linecap="round"/>'
                f'<path d="M-116 -7 Q-84 -10 -22 -8 L2 0 -22 8 Q-84 10 -116 7 Q-122 0 -116 -7Z" transform="translate(0 2)" fill="#02070b" opacity=".58"/>'
                # 細い船首と左右のスポンソンを持つ低い滑走艇の外殻
                f'<path d="M3 0 Q-3 -2 -13 -6 L-92 -8 Q-108 -7 -119 -4 L-124 0 -119 4 Q-108 7 -92 8 L-13 6 Q-3 2 3 0Z" fill="{hull}" stroke="#e5edf0" stroke-opacity=".9" stroke-width="1.1"/>'
                f'<path d="M-20 -6 L-91 -7.2 Q-108 -6 -116 -3.5 L-119 -2.5 M-20 6 L-91 7.2 Q-108 6 -116 3.5 L-119 2.5" fill="none" stroke="#111a21" stroke-opacity=".82" stroke-width="1.1"/>'
                f'<path d="M-5 0 Q-12 -4 -22 -5 L-96 -5 Q-108 -4 -114 0 Q-108 4 -96 5 L-22 5 Q-12 4 -5 0Z" fill="#111a20" stroke="#d9e1e4" stroke-opacity=".7" stroke-width=".75"/>'
                # デッキのリブ、カーボン床、固定金具
                f'<path d="M-17 -5 L-17 5 M-21 -5 L-21 5 M-87 -5 L-87 5 M-92 -5 L-92 5" stroke="#cbd5d9" stroke-opacity=".45" stroke-width=".65"/>'
                f'<path d="M-111 -3.5 L-25 -3.5 M-111 3.5 L-25 3.5" stroke="#fff" stroke-opacity=".32" stroke-width=".55"/>'
                f'<path d="M-76 -4 L-72 -2 L-68 -4 M-76 4 L-72 2 L-68 4" fill="none" stroke="{hull}" stroke-width="1"/>'
                f'<circle cx="-103" cy="-5.4" r=".8" fill="#d8e1e4"/><circle cx="-103" cy="5.4" r=".8" fill="#d8e1e4"/>'
                # 低い姿勢の選手。ヘルメット、肩、胴体、脚と前へ伸ばした両腕
                f'<path d="M-56 -3 Q-48 -6 -40 -5 L-29 -3 L-24 -1 L-25 1 L-30 2 L-41 5 Q-50 6 -57 3Z" fill="#27343c" stroke="#d6e0e4" stroke-opacity=".85" stroke-width=".7"/>'
                f'<path d="M-53 -2.8 Q-44 -4 -37 -2 L-36 0 L-38 2 L-52 2.8Z" fill="#9eabb1" fill-opacity=".72"/>'
                f'<path d="M-57 -2.7 Q-70 -4 -82 -3 L-88 -1.4 L-87 0 L-88 1.4 L-82 3 Q-70 4 -57 2.7Z" fill="#18232a" stroke="#b7c4ca" stroke-opacity=".72" stroke-width=".65"/>'
                f'<path d="M-50 -2 L-33 -6 L-24 -5 M-50 2 L-33 6 L-24 5" fill="none" stroke="#283a43" stroke-width="2" stroke-linecap="round"/>'
                f'<path d="M-24 -5 L-20 -5 M-24 5 L-20 5" stroke="#e7ecee" stroke-width="1.5" stroke-linecap="round"/>'
                f'<path d="M-84 -2.5 L-93 -3.2 M-84 2.5 L-93 3.2" stroke="#77878f" stroke-width="1.2" stroke-linecap="round"/>'
                f'<path d="M-85 -3 L-92 -4 M-85 3 L-92 4" stroke="{hull}" stroke-width="1.1"/>'
                # フルフェイスヘルメットとバイザー。頭は進行方向を向く
                f'<ellipse cx="-29" cy="0" rx="6.2" ry="4.7" fill="{hull}" stroke="#f0f4f5" stroke-width=".8"/>'
                f'<path d="M-25 -3.4 Q-20 -2.4 -20 0 Q-20 2.4 -25 3.4 L-27 2.2 L-27 -2.2Z" fill="#101a20" stroke="#dce6e9" stroke-opacity=".75" stroke-width=".55"/>'
                f'<path d="M-31 -3.2 Q-28 -4.8 -24 -3.2" fill="none" stroke="#fff" stroke-opacity=".7" stroke-width=".65"/>'
                # 小型のハンドル・ステアリングリンケージと計器
                f'<path d="M-22 -5 L-15 -6 L-12 -4 M-22 5 L-15 6 L-12 4" fill="none" stroke="#bbc7cc" stroke-width=".8"/>'
                f'<circle cx="-13" cy="-4" r="1.2" fill="#dbe5e8"/><circle cx="-13" cy="4" r="1.2" fill="#dbe5e8"/>'
                f'<rect x="-61" y="-2.5" width="11" height="5" rx="1" fill="{ink}" stroke="#f2f4f4" stroke-opacity=".45" stroke-width=".55"/>'
                f'<text x="-55.5" y="1.8" text-anchor="middle" font-size="4.5" font-weight="900" fill="{hull}">{num}</text>'
                # 船尾の露出した船外機、排気、プロペラ軸、燃料ライン
                f'<path d="M-103 0 C-110 0 -111 0 -116 0" fill="none" stroke="#e4a84d" stroke-width=".8"/>'
                f'<rect x="-127" y="-4.8" width="8" height="9.6" rx="2" fill="#77858c" stroke="#e2e8ea" stroke-width=".7"/>'
                f'<path d="M-126 -3 L-121 -3 L-119 -1.5 L-119 1.5 L-121 3 L-126 3Z" fill="#222d33" stroke="#b9c4c8" stroke-width=".55"/>'
                f'<path d="M-128 -2 L-131 -4 M-128 2 L-131 4 M-131 -4 L-134 -2 M-131 4 L-134 2" fill="none" stroke="#d5dfe2" stroke-width=".8" stroke-linecap="round"/>'
                f'<path d="M-125 -5 L-120 -5 M-125 5 L-120 5" stroke="#f4f6f7" stroke-opacity=".8" stroke-width=".55"/>'
                '</g>')

    def slit_block(self, race, link="", se=None, result=False):
        bi = shown_before(race)
        se = se if se is not None else (bi.get("start_exhibition") or [])
        if len(se) != 6:
            return ""
        ex = {} if result else {b["frame"]: b.get("exhibit_time") for b in bi.get("boats", [])}
        exst = {x["frame"]: x.get("st") for x in (bi.get("start_exhibition") or [])} if result else {}
        W, H, ROW, TOP = 420, 0, 54, 36
        SLIT, K = 282, 350          # スリット線の位置と、ST 0.01秒あたり3.5px
        rows = []
        for i, x in enumerate(sorted(se, key=lambda z: z["course"])):
            f, c, st, flag = x["frame"], x["course"], x.get("st"), x.get("flag") or ""
            y = TOP + i * ROW
            hull, ink = self.BOAT.get(f, ("#888", "#fff"))
            if st is None:
                nose, lab, col = SLIT - 190, "L" if flag == "L" else "-", "#FF4D4D"
            else:
                nose = SLIT - st * K
                lab = (f"F{abs(st):.2f}".replace("0.", ".") if st < 0 or flag == "F" else f"{st:.2f}".replace("0.", "."))
                col = "#FF4D4D" if (st < 0 or flag == "F") else "var(--ink)"
            nose = max(172, min(W - 64, nose))
            et = ex.get(f)
            rows.append(
                f'<g><rect x="0" y="{y}" width="{W}" height="{ROW}" fill="{"rgba(255,255,255,.025)" if i % 2 else "transparent"}"/>'
                f'<path d="M40 {y + ROW - 1} H{SLIT - 6}" stroke="#8bd1df" stroke-opacity=".13" stroke-width=".7" stroke-dasharray="3 7"/>'
                f'<rect x="8" y="{y + 14}" width="26" height="26" rx="7" fill="{hull}" stroke="rgba(255,255,255,.32)"/>'
                f'<text x="21" y="{y + 33}" text-anchor="middle" font-size="16" font-weight="800" fill="{ink}">{c}</text>'
                + self.boat_svg(nose, y + 27, hull, ink, f)
                + f'<text x="{W - 12}" y="{y + 24}" text-anchor="end" font-size="17" font-weight="800" fill="{col}" class="num">{lab}</text>'
                + (f'<text x="{W - 12}" y="{y + 40}" text-anchor="end" font-size="10" fill="var(--ink2)">展示 {et}</text>' if et else "")
                + (f'<text x="{W - 12}" y="{y + 40}" text-anchor="end" font-size="10" fill="var(--ink2)">展示ST {exst[f]:.2f}</text>'.replace("0.", ".") if result and exst.get(f) is not None and exst[f] >= 0 else "")
                + (f'<text x="{W - 64}" y="{y + 25}" text-anchor="end" font-size="12" font-weight="700" fill="#F5C542">{e(x.get("note", ""))}</text>' if x.get("note") else "")
                + '</g>')
        H = TOP + 6 * ROW + 8
        svg = (f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="スタート展示のスリット" style="display:block;max-width:600px">'
               '<defs><linearGradient id="slitWater" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#0b2634"/><stop offset=".55" stop-color="#12394a"/><stop offset="1" stop-color="#0b202d"/></linearGradient>'
               '<linearGradient id="slitLine" x1="0" y1="0" x2="1" y2="0"><stop stop-color="#ffd978" stop-opacity=".55"/><stop offset=".5" stop-color="#fff0b2"/><stop offset="1" stop-color="#e4a93e" stop-opacity=".65"/></linearGradient></defs>'
               f'<rect x="0" y="0" width="{W}" height="{H}" rx="13" fill="url(#slitWater)"/>'
               f'<path d="M42 24 V{H - 10} M{SLIT} 24 V{H - 10}" stroke="#a9e3ed" stroke-opacity=".16" stroke-width="1"/>'
               f'<text x="21" y="22" text-anchor="middle" font-size="10" fill="#b5c9d0">コース</text>'
               f'<text x="{SLIT}" y="22" text-anchor="middle" font-size="10" font-weight="700" fill="#ffe3a0">スタートライン</text>'
               f'<text x="{W - 12}" y="22" text-anchor="end" font-size="10" fill="#b5c9d0">ST / 展示</text>'
               + "".join(rows) +
               f'<line x1="{SLIT - 3}" y1="{TOP - 5}" x2="{SLIT - 3}" y2="{H - 7}" stroke="url(#slitLine)" stroke-width="2"/>'
               f'<line x1="{SLIT + 3}" y1="{TOP - 5}" x2="{SLIT + 3}" y2="{H - 7}" stroke="#ffd978" stroke-opacity=".38" stroke-width="1"/></svg>')
        if result:
            return f"""<div class="slit" style="margin-top:10px"><h3 style="margin:0 0 6px;font-size:14px">本番のスタート <small class="sub">右ほど早い・黄色は決まり手</small></h3>{svg}</div>"""
        static = f"""<section class="panel slit"><h2>スタート展示 <small>艇の位置＝スタートの早さ（右ほど早い）</small></h2>{svg}
<p class="sub">黄色い線がスタートライン。展示（本番前のリハーサル）で線を越えるのが早かった艇ほど右にいます。赤字のFは展示でのフライング（本番ではありません）。</p>
{f'<p style="margin:0"><a href="{link}">本番STの目安・当地／今節の参考を見る →</a></p>' if link else ''}</section>"""
        d, jcd, rno = race.get('date'), race.get('jcd'), race.get('rno')
        if not d or jcd not in SLUG or not rno:
            return static
        page = Page(f'race/{d}/{SLUG[jcd]}-{rno}.html')
        self.slit_boat_files()
        deadline = f'{d[:4]}-{d[4:6]}-{d[6:]}T{race.get("deadline", "23:59")}:00+09:00'
        animation = f'''<section class="panel slit-animation" data-source="{page.u(f'data/races/{d}/{jcd}{int(rno):02d}.json')}" data-boats-root="{page.u('img/')}" data-deadline="{deadline}">
<h2>予想スリット動画 <small>目安ST＋行き足＋伸び</small></h2>
<canvas width="1280" height="720" role="img" aria-label="展示タイム換算によるスタートから1マークまでの隊形予想"></canvas>
<div class="slit-controls"><button type="button" class="btn" disabled>再生</button><button type="button" class="btn slit-zoom" aria-pressed="false" disabled>到達差を拡大</button></div><p class="slit-view-note sub" aria-live="polite">全体表示は0〜150m。拡大表示は位置の見やすさだけを変えます。</p><p class="slit-status sub" role="status">表示すると、このレースの記録だけを読み込みます。</p>
<div class="slit-chips"></div><p class="sub">実時間約7秒を5秒で再生。展示の進入での直線換算です（実際の距離ではありません）。</p></section>'''
        return f'<div class="slit-pair">{static}{animation}</div><script src="{page.u("slit.js")}" defer></script>'

    # ------------------------------------------------------------ 進入の入れ替え（出走表の下・押したときだけ開く）
    def course_swap_data(self, rl, pb):
        """6艇それぞれの、1〜6コースでの成績。数字は作らない（走っていないコースは入れない）。
        c[コース] = [出走, 1着, 2着, 3着, ST合計(秒), STの件数]"""
        boats = []
        for b in rl.get("boats") or []:
            f, t = b["frame"], str(b.get("toban", ""))
            by = {}
            rc = self.S.rc.get(t) or {}
            cs = self.S.rcs.get(t) or {}
            for c in range(1, 7):
                v = rc.get(c)
                if v is None or v[0] <= 0:
                    continue
                st = cs.get(c)
                by[str(c)] = [int(v[0]), int(v[1]), int(v[2]), int(v[3]),
                              round(float(st[0]), 2) if st is not None and st[1] > 0 else 0,
                              int(st[1]) if st is not None else 0]
            boats.append({"f": f, "n": b.get("name", ""), "k": (pb.get(f) or {}).get("course", f), "c": by})
        return boats

    def course_swap_block(self, page, rl, pb):
        boats = self.course_swap_data(rl, pb)
        if len(boats) != 6 or sorted(b["k"] for b in boats) != [1, 2, 3, 4, 5, 6]:
            return ""
        data = json.dumps(boats, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        return (f'<details class="course-swap" data-course-swap><summary>進入を入れ替えて見る</summary>'
                f'<div class="course-swap-body"><p class="course-swap-hint">進入順（内側から）に艇をタップしてください。残りは元の並びのまま続きます。</p>'
                f'<div class="course-swap-bar"><div class="course-swap-pick"></div><button type="button" class="btn course-swap-reset" disabled>元に戻す</button></div>'
                f'<p class="course-swap-note" hidden>買い目・バフは元の進入が前提です。</p>'
                f'<div class="course-swap-list" role="list"></div></div>'
                f'<script type="application/json" class="course-swap-data">{data}</script></details>'
                f'<script src="{page.asset("course-swap.js")}" defer></script>')

    # ------------------------------------------------------------ 1周1マークの展開イメージ（上から見た図）
    DEFAULT_MOVE = {2: "差し", 3: "まくり", 4: "まくり", 5: "まくり差し", 6: "展開待ち"}

    def turn_block(self, race, p):
        pb = p.get("boats") or []
        if len(pb) != 6:
            return ""
        bi = race.get("before") or {}
        st = {x["frame"]: x.get("st") for x in bi.get("start_exhibition") or []}
        csb = (p.get("course_stats") or {}).get("boats", {})
        boats = sorted(pb, key=lambda b: b["course"])
        top = max(pb, key=lambda b: b.get("p_win", 0))
        # スタート順（展示）
        valid = sorted((v, f) for f, v in st.items() if v is not None)
        srank = {f: i + 1 for i, (v, f) in enumerate(valid)}
        moves = {}
        for b in boats:
            f, c = b["frame"], b["course"]
            if c == 1:
                moves[f] = "逃げ"
                continue
            k = (csb.get(str(f)) or csb.get(f) or {}).get("kimarite") or {}
            cand = {m: k.get(m, 0) for m in ("差し", "まくり", "まくり差し")}
            mv = max(cand, key=cand.get) if sum(cand.values()) >= 2 else self.DEFAULT_MOVE[c]
            if c == 6 and sum(cand.values()) < 2:
                mv = "展開待ち"
            if srank.get(f, 3) >= 5 and mv != "差し":
                mv = "展開待ち"      # 展示でスタートが遅い艇は攻めきれない
            moves[f] = mv
        W, H = 360, 236
        MX, MY = 300, 46            # 1マーク
        SL = 146                    # スタートライン
        lanes = {b["frame"]: 84 + (b["course"] - 1) * 24 for b in boats}

        def bx(f):                  # 舳先の位置：展示STが早いほど前
            v = st.get(f)
            v = 0.15 if v is None else max(v, 0)
            return max(118, SL + 20 - v * 200)

        def path(mv, x, y):
            if mv == "逃げ":
                return f"M{x} {y} L{MX - 40} {y} C{MX - 6} {y}, {MX + 22} {MY + 10}, {MX + 10} {MY - 16} S{MX - 50} {MY - 32}, {MX - 90} {MY - 30}"
            if mv == "差し":
                return f"M{x} {y} L{MX - 70} {y} C{MX - 40} {y}, {MX - 30} {MY + 22}, {MX - 56} {MY + 8} S{MX - 100} {MY - 4}, {MX - 130} {MY - 4}"
            if mv == "まくり":
                return f"M{x} {y} L{MX - 60} {y} C{MX + 20} {y}, {MX + 46} {MY + 20}, {MX + 30} {MY - 26} S{MX - 50} {MY - 44}, {MX - 100} {MY - 40}"
            if mv == "まくり差し":
                return f"M{x} {y} L{MX - 60} {y} C{MX + 10} {y}, {MX + 16} {MY + 40}, {MX - 30} {MY + 22} S{MX - 90} {MY + 14}, {MX - 120} {MY + 14}"
            return f"M{x} {y} L{MX - 40} {y} C{MX + 20} {y}, {MX + 44} {y - 20}, {MX + 44} {y - 50}"

        g, lab = [], []
        for b in reversed(boats):
            f, c = b["frame"], b["course"]
            x, y = bx(f), lanes[f]
            hull, ink = self.BOAT.get(f, ("#888", "#fff"))
            line = "#AEB8C2" if f == 2 else hull
            strong = f == top["frame"]
            g.append(f'<path d="{path(moves[f], x, y)}" fill="none" stroke="{line}" stroke-width="{3.4 if strong else 2}" stroke-opacity="{1 if strong else 0.6}" '
                     f'stroke-dasharray="{"none" if strong else "5 5"}" stroke-linecap="round"/>')
        for b in boats:
            f, c = b["frame"], b["course"]
            x, y = bx(f), lanes[f]
            hull, ink = self.BOAT.get(f, ("#888", "#fff"))
            g.append(f'<g transform="translate({x},{y})"><path d="M0 0 L-10 -6 L-30 -6 L-30 6 L-10 6 Z" fill="{hull}" stroke="rgba(0,0,0,.6)"/>'
                     f'<circle cx="-17" cy="0" r="3.4" fill="#15191D" stroke="rgba(255,255,255,.55)" stroke-width=".8"/>'
                     f'<rect x="-35" y="-3" width="5" height="6" fill="#3A424A"/></g>')
            lab.append(f'<rect x="8" y="{y - 9}" width="18" height="18" rx="4" fill="{hull}" stroke="rgba(255,255,255,.25)"/>'
                       f'<text x="17" y="{y + 4.5}" text-anchor="middle" font-size="12" font-weight="800" fill="{ink}">{c}</text>'
                       f'<text x="31" y="{y + 4}" font-size="11" font-weight="700" fill="var(--ink)">{moves[f]}</text>')
        svg = (f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="1周1マークの展開イメージ" style="display:block;max-width:560px">'
               f'<rect width="{W}" height="{H}" rx="10" fill="#0E2A3B"/>'
               f'<line x1="{SL}" y1="70" x2="{SL}" y2="{H - 16}" stroke="#F5C542" stroke-width="1.5" stroke-dasharray="3 4"/>'
               f'<text x="{SL}" y="{H - 5}" text-anchor="middle" font-size="9" fill="#F5C542">スタートライン</text>'
               + "".join(g) + "".join(lab) +
               f'<circle cx="{MX}" cy="{MY}" r="9" fill="#FF7A2F" stroke="#fff" stroke-width="2"/>'
               f'<text x="{MX + 16}" y="{MY + 4}" font-size="10" fill="var(--ink)">1マーク</text></svg>')
        return f"""<section class="panel"><h2>1周1マークの展開イメージ <small>展示のスタートと、各選手がそのコースでよく決める形から</small></h2>{svg}
<p class="sub">実線がAIの1着予想（{bt(top["frame"])} {e(top.get("name", ""))}）、点線がほかの艇の動きの目安です。「差し」は内をすくう、「まくり」は外から一気に抜く、「まくり差し」は外から内に切り込む動き。展示でスタートが遅かった艇は「展開待ち」にしています。あくまでイメージで、実際のレースとは異なります。</p></section>"""

    @staticmethod
    def alt_block(alt_list, *panels):
        """本線・押さえ以外の買い方は1か所にまとめて、たたんで出す（全部足すと点数が多くなりすぎるため）"""
        panels = [x for x in panels if x]
        if not alt_list and not panels:
            return ""
        n = len(alt_list) + len(panels)
        inner = (f'<div class="panel" style="display:grid;gap:6px">{"".join(alt_list)}</div>' if alt_list else "") + "".join(panels)
        return (f'<details class="alt-bets"><summary><b>ほかの買い方</b> <span class="sub">{n}つ・参考。全部足すと点数が多くなるので、買うなら本線・押さえか、この中のどれか1つに</span></summary>'
                f'<div style="display:grid;gap:12px;margin-top:10px">{inner}</div></details>')

    @staticmethod
    def shown_odds(race):
        """表示用の3連単オッズ。終わったレースは確定オッズ（odds_final）→ 締切35分前から（odds_pre）→ それより前（odds_early、10分ごとに取り直す）。
        買い目の計算には使わない（計算は odds_pre だけ）"""
        fin = race.get("odds_final") if (race.get("result") or {}).get("finished") else None
        if fin:
            return {"v": fin, "at": "", "final": True}
        for k in ("odds_pre", "odds_early"):
            o = race.get(k)
            # 発売前の公式ページは全部 0.0。数字が1つも無いものは出さない（「-」だけの表にしない）
            if o and any(isinstance(x, (int, float)) and x > 0 for x in (o.get("v") or [])):
                return o
        return {}

    def ana_block(self, race, p):
        a = p.get("ana_pick")
        if not a:
            return ""
        o = self.shown_odds(race).get("v")
        def od(c):
            if not o:
                return ""
            j = next((i for i, x in enumerate(COMBO_LIST) if x == c), None)
            return f'<b class="odds">{o[j]}倍</b>' if j is not None and o[j] else ""
        res = race["result"] if race.get("result", {}).get("finished") else None
        hit = ""
        if res:
            h = res["trifecta"] in a["bets"]
            hit = f'<p><span class="pill {"hit" if h else "miss"}">{"的中" if h else "不的中"}</span> 結果 {combo(res["trifecta"])} {yen(res["trifecta_payout"])}{"・確定オッズ" if self.shown_odds(race).get("final") else ""}</p>'
        cells = "".join(f'<span class="bet">{combo(c)}{od(c)}</span>' for c in a["bets"])
        return f"""<section class="panel ana"><h2><span class="chip an">高回収狙い</span> {bt(a["frame"])} {e(a["name"])}の頭 <small>検証中</small></h2>
<p>5コースの{e(a["name"])}は展示タイムが4コースより<b>{a["gap"]:.2f}秒</b>速いという条件に該当します。伸びや攻め方はタイムだけでは断定できません。頭固定・相手はAIの3着内上位3艇で{len(a["bets"])}点。</p>
<div class="bets">{cells}</div>{hit}
<p class="sub">過去1年、5コースが4コースより0.15秒以上速かった{a["n"]}レースでは、5の1着が{pct(a["win"])}（オッズの見込み{pct(a["mkt"])}）。前半・後半に分けてもどちらも頭の回収率が100%を超えていましたが、件数が少なく偶然の可能性もあるため「検証中」です。成績は実績ページで別に集計します。</p></section>"""

    @staticmethod
    def alt_bets(p, cells):
        """本線・押さえとは別の買い方（攻め勝負・裏目・穴）。たたんで出す"""
        b, out = p.get("bets") or {}, []
        if b.get("seme"):
            out.append(f'<div class="bet-group seme"><span>攻め勝負</span><div class="bets">{cells([{"combo": c, "p": 0} for c in b["seme"]]).replace("<small>AI 0.0%</small>", "")}</div></div>'
                       '<p class="sub" style="margin:4px 0 0">4がまくり型でスタートも早いレースは、インを切って4頭3点＋5頭3点だけ買う手も（過去1,806レースで回収87%・的中は7%と低め）。</p>')
        if b.get("ura"):
            out.append(f'<p class="sub" style="margin:4px 0 0">裏目：{e(b["ura"])}。</p>')
        if b.get("ana_reason") and b.get("ana"):
            out.append(f'<div class="bet-group"><span>穴</span><div class="bets">{cells(b["ana"])}</div></div><p class="sub" style="margin:4px 0 0">{e(b["ana_reason"])}の艇の頭を2点だけ（的中の見込みは低め）。</p>')
        return out

    @staticmethod
    def slip_body(p, cells):
        b = p["bets"]
        if b.get("mode") == "honmei" and p.get("honmei_pick"):
            hp = p["honmei_pick"]
            return (f'<div class="bet-group"><span>本命</span><div class="bets">{cells(b["main"])}</div></div>'
                    f'<p class="sub" style="margin:4px 0 0">イン中心の予想：{bt(hp["in"])}のAI1着確率{pct(hp["p_in"])}、1着時の2着軸は{bt(hp["axis"])}が{pct(hp["p_axis"])}。この数字だけで外の勝ち筋や高配当を否定できません。3着上位3艇への3点です。</p>')
        out = f'<div class="bet-group"><span>本線</span><div class="bets">{cells(b["main"])}</div></div>'
        if b.get("sub"):
            out += f'<div class="bet-group"><span>押さえ</span><div class="bets">{cells(b["sub"])}</div></div>'
        if b.get("mode") == "honmei_cheap":
            out += '<p class="sub" style="margin:4px 0 0">イン中心の形ですが、3点の合成オッズが2.5倍未満のため6点にしています。</p>'
        if b.get("cut"):
            out += f'<p class="sub" style="margin:4px 0 0">外した目：{"・".join(e(x) for x in b["cut"])}（10倍未満で妙味が薄いため）。</p>'
        if b.get("noko"):
            out += f'<p class="sub" style="margin:4px 0 0">残し：{e(b["noko"])}。</p>'
        if b.get("mode") == "attack" and b.get("attack"):
            out += f'<p class="sub" style="margin:4px 0 0">攻め：{e(b["attack"])}を入れています。</p>'
        elif not b.get("mode") and b.get("attack"):
            out += f'<p class="sub" style="margin:4px 0 0">{e(b["attack"])}。</p>'
        return out

    def honmei_block(self, race, p, res):
        hp = p.get("honmei_pick")
        if not hp or p.get("stage") != "直前":
            return ""
        hk = race.get("honmei") or {}
        od = hk.get("odds") or {}
        cells = "".join(f'<span class="bet">{combo(c)}{f"<b class=odds>{od[c]}倍</b>" if od.get(c) else ""}</span>' for c in hp["bets"])
        comp = f'合成オッズ <b class="num">{hk["comp"]:.2f}倍</b>（{e(hk.get("at", ""))}時点）' if hk.get("comp") else "合成オッズは締切35分前から表示"
        hit = ""
        if res:
            h = res["trifecta"] in hp["bets"]
            hit = f'<p><span class="pill {"hit" if h else "miss"}">{"的中" if h else "不的中"}</span> 結果 {combo(res["trifecta"])} {yen(res["trifecta_payout"])}</p>'
        cut = "".join(bt(x) for x in hp.get("cut", []))
        return f"""<section class="panel honmei"><h2><span class="chip hm">イン優勢</span> {bt(hp["in"])}-{bt(hp["axis"])}-{"".join(bt(x) for x in hp["thirds"])} <small>{len(hp["bets"])}点</small></h2>
<ul class="checks"><li>AIのイン1着予想：{bt(hp["in"])} {e(hp["in_name"])} {pct(hp["p_in"])}。外の勝ち筋や配当の安さまで保証する判定ではありません。</li>
<li>✅ 逃げたときの2着の軸：{bt(hp["axis"])} {e(hp["axis_name"])}（{hp["axis_course"]}コース）が {pct(hp["p_axis"])}</li>
<li>✅ 3着は上位{len(hp["thirds"])}艇に絞り、{cut}は切り</li></ul>
<p>{comp}</p><div class="bets">{cells}</div>{hit}
<p class="sub">参考：強いイン×3コース巧者の1-3-相手4点は回収率80.8%（2026/4以降・961レース）。この3点の成績ではありません。</p></section>"""

    def tsuke_block(self, race, p, res):
        tp = p.get("tsuke_pick")
        if not tp:
            return ""
        tk = race.get("tsuke") or {}
        if tk and not tk.get("active"):
            return (f'<section class="panel"><p class="sub" style="margin:0"><span class="chip tk">厳選穴</span> 見送り：{bt(tp["frame"])} {e(tp["name"])}は既存の穴条件に該当しますが、'
                    f'オッズがインの1着を{tk.get("in_mkt", 0) * 100:.0f}%と見ていて（45%以上）、この形で外を買っても回収できていない条件です。</p></section>')
        od = tk.get("odds") or {}
        cells = "".join(f'<span class="bet">{combo(c)}{f"<b class=odds>{od[c]}倍</b>" if od.get(c) else ""}</span>' for c in tp["bets"])
        comp = (f'合成オッズ <b class="num">{tk["comp"]:.2f}倍</b>（{e(tk.get("at", ""))}時点）・インの1着の見込み（オッズ）{tk["in_mkt"] * 100:.0f}%' if tk.get("comp")
                else "締切35分前にオッズを見て最終判定（インが売れすぎていたら見送り）")
        hit = ""
        if res:
            h = res["trifecta"] in tp["bets"]
            hit = f'<p><span class="pill {"hit" if h else "miss"}">{"的中" if h else "不的中"}</span> 結果 {combo(res["trifecta"])} {yen(res["trifecta_payout"])}</p>'
        pre = "" if p.get("stage") == "直前" else '<p class="sub">※展示前の判定です。展示後に条件が崩れると消えます（成績は展示後に残ったレースだけで集計）。</p>'
        return f"""<section class="panel tsuke"><h2><span class="chip tk">厳選穴</span> {bt(tp["frame"])} {e(tp["name"])}（{tp["course"]}コース）のまくり <small>条件がすべてそろったレース</small></h2>
<ul class="checks">{"".join(f"<li>✅ {e(w)}</li>" for w in tp["why"])}<li>✅ オッズがインを信じすぎていない（締切前に判定）</li></ul>
<p>過去の決まり手・スタート・成績から選んだ既存の穴条件です。実際の攻めや内艇の抵抗を映像で確認した判定ではありません。<b>頭固定の{len(tp["bets"])}点</b>。2・3着は「AIの確率（各選手の勝率・コース別の2・3着率・展示タイム・モーター）」×「まくりで決まったときに来やすい並び」で選んでいます（筋目の決め打ちではありません）。<br>{comp}</p>
<div class="bets">{cells}</div>{hit}{pre}
<p class="sub">5つの条件がすべてそろったレースだけを出しています（1日2レース前後）。過去約9,000レースの検証では、条件を重ねるほど回収率が上がり（2つ65%→3つ84%→4つ92%→5つ97%）、的中率は約20%でした。100%を約束するものではありません。成績は実績ページで集計します。</p></section>"""

    def result_block(self, d, race, p, res, page):
        """レース結果（出走表のすぐ下）。締切後で結果待ちなら、その旨だけ出す。"""
        if not res:
            dl = race.get("deadline") or ""
            if dl and d == self.idx.get("date") and dl <= self.now.strftime("%H:%M"):
                return ('<section class="panel result"><h2>レース結果</h2><p class="sub" style="margin:0">締切済み。結果は締切の15分後ごろに反映します（5分ごとに自動更新）。</p></section>')
            return ""
        names = {b["frame"]: b.get("name", "") for b in (race.get("racelist") or {}).get("boats", [])}
        order = res.get("order") or []
        if not order and res.get("trifecta"):
            order = [{"place": str(i + 1), "frame": int(x), "name": names.get(int(x), ""), "time": ""} for i, x in enumerate(res["trifecta"].split("-"))]
        orows = "".join(f'<tr><td class="num">{e(o["place"])}</td><td>{bt(o["frame"])}</td><td>{e(o["name"] or names.get(o["frame"], ""))}</td><td class="r num sub">{e(o.get("time", ""))}</td></tr>' for o in order)
        nk = res.get("trifecta_ninki")
        pay = res.get("trifecta_payout") or 0
        man = ' man' if pay >= 10000 else ''
        pays = (f'<div class="rpay"><span>3連単</span>{combo(res["trifecta"])}<b class="num{man}">{yen(res.get("trifecta_payout"))}</b><span class="sub">{f"{nk}番人気" if nk else ""}</span></div>')
        if res.get("exacta"):
            pays += f'<div class="rpay"><span>2連単</span>{combo(res["exacta"])}<b class="num">{yen(res.get("exacta_payout"))}</b><span></span></div>'
        if res.get("win"):
            pays += f'<div class="rpay"><span>単勝</span>{combo(res["win"])}<b class="num">{yen(res.get("win_payout"))}</b><span></span></div>'
        extra = []
        if res.get("kimarite"):
            extra.append(f'決まり手 <b>{e(res["kimarite"])}</b>')
        if res.get("refunded"):
            extra.append("返還 " + "".join(bt(x) for x in res["refunded"]))
        # 予想との答え合わせ
        bets = p.get("bets") or {}
        t = res["trifecta"]
        marks = []
        for key, lab in (("main", "本線"), ("sub", "押さえ"), ("ana", "穴")):
            if key == "ana" and not bets.get("ana_reason"):
                continue
            if bets.get(key):
                h = t in [b["combo"] for b in bets[key]]
                marks.append(f'<span class="pill {"hit" if h else "miss"}">{lab} {"的中" if h else "×"}</span>')
        rc = race.get("reco") or {}
        if rc.get("verdict") == "自信あり" and "r_hit" in race:
            marks.append(f'<span class="pill {"hit" if race["r_hit"] else "miss"}">自信あり {"的中" if race["r_hit"] else "×"}</span>')
        if "h_hit" in race:
            marks.append(f'<span class="pill {"hit" if race["h_hit"] else "miss"}">イン軸3点 {"的中" if race["h_hit"] else "×"}</span>')
        if "t_hit" in race:
            marks.append(f'<span class="pill {"hit" if race["t_hit"] else "miss"}">穴狙い {"的中" if race["t_hit"] else "×"}</span>')
        if "a_hit" in race:
            marks.append(f'<span class="pill {"hit" if race["a_hit"] else "miss"}">高回収狙い {"的中" if race["a_hit"] else "×"}</span>')
        if race.get('primary_slip'):
            label = '穴予想' if race['primary_slip']['kind'] == 'ana' else '採用予想'
            h = t in race['primary_slip']['tickets']
            marks = [f'<span class="pill {"hit" if h else "miss"}">{label} {"的中" if h else "不的中"}</span>']
        exh = '<p class="sub" style="margin:4px 0 0">' + "　".join(extra) + "</p>" if extra else ""
        mkh = '<div class="rmarks">' + "".join(marks) + "</div>" if marks else ""
        return (f'<section class="panel result"><h2>レース結果 <small><a href="{page.u(f"results/{d}.html")}">{jdate(d)}の払戻金一覧 →</a></small></h2>'
                f'<div class="rres"><div class="tbl-wrap"><table class="rorder"><thead><tr><th>着</th><th>枠</th><th>選手</th><th class="r">タイム</th></tr></thead><tbody>{orows}</tbody></table></div>'
                f'<div class="rpays">{pays}{exh}{mkh}</div></div>{self.slit_block(race, se=res.get("start") or [], result=True)}</section>')

    @staticmethod
    def probability_diagram(b, explanation):
        value = max(0, min(1, b.get('p_win') or 0))
        ring = (f'<div class="prob-ring" role="img" aria-label="AIの1着確率 {pct(value,1)}">'
                f'<svg viewBox="0 0 100 100" aria-hidden="true"><circle class="ring-track" cx="50" cy="50" r="40"/>'
                f'<circle class="ring-value" cx="50" cy="50" r="40" pathLength="100" stroke-dasharray="{value*100:.2f} 100"/></svg>'
                f'<div><b>{pct(value,1)}</b><small>AI 1着</small></div></div>')
        if not explanation:
            return f'<div class="prob-summary">{ring}<p class="sub">補正内訳は未保存</p></div>'
        changes = ''.join(f'<div class="prob-change {"up" if x["delta"]>=0 else "down"}"><span>{e(x["label"])}</span><b>{x["delta"]*100:+.1f}<small>pt</small></b></div>' for x in explanation['changes'])
        return (f'<div class="prob-summary">{ring}<div class="prob-steps"><div class="prob-base"><span>コースの基礎</span><b>{pct(explanation["baseline"],1)}</b></div>'
                f'<div class="prob-changes">{changes}</div><small>＋は上向き、−は下向き</small></div></div>')

    def motor_wip_banner(self, jcd):
        """号機一覧の上の1行。レースページの🚧と同じ判定（motor_generation.collecting_note）で、切り替え日を添える。"""
        from . import motor_generation
        periods = getattr(self, "motor_periods", {}) or {}
        date = self.idx.get("date")
        note = motor_generation.collecting_note(periods, jcd, date)
        if not note:
            return ""
        fleet = motor_generation.collecting_since(periods, jcd, date)
        period = periods.get("venues", {}).get(jcd, {})
        if jcd in periods.get("pending", {}):
            when = f"切り替え確認中 {int(fleet[4:6])}/{int(fleet[6:])}〜"
        elif period.get("source") == "official_confirmed" and period.get("date") == fleet:
            when = f"使用開始 {int(fleet[4:6])}/{int(fleet[6:])}・公式確認済み"
        else:
            when = f"交換推定日 {int(fleet[4:6])}/{int(fleet[6:])}"
        return f'<p class="motor-wip"><span aria-hidden="true">🚧</span> {e(note)}（{e(when)}）</p>'

    @staticmethod
    def motor_wip_text(jcd, date):
        """新モーターで集計中の場なら「🚧 新モーター切り替え○節目のため、集計中」（そうでなければ空）。"""
        from . import motor_generation
        note = motor_generation.collecting_note(_motor_ledger(), jcd, date)
        return f"🚧 {note}" if note else ""

    @staticmethod
    def evidence_block(page, race, p, reason=True):
        """予想に保存された根拠だけ表示。締切後に参照値を再計算しない。reason=False のときは穴の根拠の文を出さない（解析タブの「くわしく」側に出す）。"""
        if not p.get('boats'):
            return ''
        rl={b['frame']:b for b in (race.get('racelist') or {}).get('boats',[])}
        facts={s['frame']:s.get('facts',[]) for s in p.get('research_signals',[])}
        cards=[]
        from .probability_view import explain
        explanations = explain(p['boats'])
        for b in sorted(p['boats'],key=lambda x:x['course']):
            f=b['frame']; raw=rl.get(f,{})
            ev=(p.get('evidence') or {}).get(str(f),{})
            motor='補正機力の参照値は未保存'
            if ev:
                motor=(f"乗り手補正 {ev['motor_ex_seconds']:+.3f}秒 · {ev.get('motor_reference_n',0)}走"
                       if ev.get('motor_ready') and ev.get('motor_ex_seconds') is not None else
                       Site.motor_wip_text(race.get('jcd'), race.get('date')) or '補正機力は中立（参照なし・交換直後等）')
            personal='本人参照の数値は未保存'
            if ev:
                n=ev.get('reference_n',0)
                personal=(f"普段より {ev['personal_change_seconds']:+.3f}秒 · {n}走"
                          if ev.get('personal_ready') else f'本人比は中立 · 参照{n}走・展示待ち等')
            # 数値未保存の旧予想は、保存済みの事実メモを残す。
            notes=''.join(f'<li>{e(x)}</li>' for x in facts.get(f,[]))
            notes=notes or '<li class="sub">複合展示・珍しい単独1位の該当メモなし</li>'
            course=(p.get('course_stats') or {}).get('boats',{}).get(str(f),{})
            cn=course.get('starts',0)
            ch=f"{cn}走 · 1着{pct(course.get('win'))}" if cn else 'コース成績の保存なし'
            mn=raw.get('motor_no')
            ml=page.u('venue/'+SLUG[race['jcd']]+'-motor.html')
            cards.append(f'<article class="evidence-card"><div class="evidence-head">{bt(f)}<div><b>{e(b.get("name",""))}</b><small>{b["course"]}コース · {e(b.get("class",""))}</small></div></div>'
                         f'{Site.probability_diagram(b, explanations.get(str(f)))}<details class="evidence-details"><summary>機力・展示の数値を見る</summary>'
                         f'<div class="evidence-metric"><span>機力 · <a href="{ml}#m{e(str(mn))}">{e(str(mn) if mn is not None else "—")}号機 →</a></span><b>{e(motor)}</b><small>{e(ev.get("motor_as_of") or "参照日未保存")} · 交換日推定</small></div>'
                         f'<div class="evidence-metric"><span>本人比展示</span><b>{e(personal)}</b><small>終了済み直前2期 · マイナスは速い方向</small></div>'
                         f'<div class="evidence-metric"><span>選手のコース成績</span><b>{e(ch)}</b><small>保存時点の直近成績・少数例に注意</small></div><ul class="comments">{notes}</ul></details></article>')
        head = Site.evidence_reason(race, p, wrap=False) if reason else ''
        return ('<section class="evidence-panel" id="evidence"><div class="evidence-title"><div><span class="eyebrow">RACE INSIGHT</span><h2>機力・本人比展示・穴の根拠</h2></div><span class="pill">予想時の保存情報</span></div>'
                f'{head}<div class="evidence-grid">{"".join(cards)}</div>'
                '<p class="sub">円はAIの1着確率。内訳は「選手→機力→展示→スタート→展開・水面」の順に足したときの差の目安です（それぞれ独立した効果ではありません）。</p></section>')

    @staticmethod
    def evidence_reason(race, p, wrap=True):
        """穴・攻めの材料（予想に保存された理由）と、研究用の締切前記録の注記。"""
        if not p.get('boats'):
            return ''
        bets=p.get('bets') or {}
        reason=bets.get('ana_reason') or bets.get('attack')
        outer=bool(bets.get('ana') or bets.get('seme') or p.get('ana_pick') or p.get('tsuke_pick'))
        reason=reason or ('外の艇を含む別の買い方があります。各買い目の説明を確認してください。' if outer else 'この予想には、穴の購入根拠を満たす買い目がありません。')
        shadow_note=''
        snap=race.get('research_snapshot') or {}
        shadow=(snap.get('decision') or {}).get('ana_shadow') or {}
        if shadow.get('tickets'):
            from .research_snapshot import valid_snapshot
            from .research_ledger import audit
            row={**(snap.get('inputs') or {}),'decision':snap.get('decision'),
                 'captured_at':snap.get('captured_at'),'deadline_at':snap.get('deadline_at'),
                 'fetched_at':snap.get('fetched_at'),'provenance':'timestamped_pre_deadline'}
            if valid_snapshot(snap,race) and not audit(row):
                tickets=''.join(f'<span class="bet">{combo(t["combo"])}<b class="odds">{t["odds"]:g}倍</b><small>固定時AI {pct(t["probability"],1)}</small></span>' for t in shadow['tickets'])
                shadow_note='<p class="primary-note">別の穴券を研究用に締切前記録していますが、採用券に追加しません。</p>'
        inner = f'<div class="evidence-reason"><b>穴・攻めの材料</b><p>{e(reason)}</p></div>{shadow_note}'
        return f'<section class="evidence-panel kw-reason">{inner}</section>' if wrap else inner

    @staticmethod
    def entry_note(p):
        """進入の前提は1行だけ（買い目・バフはこの進入が前提）。"""
        en = [int(x) for x in p.get('entry') or []]
        if len(en) != 6:
            return ''
        kind = '枠なり' if en == [1, 2, 3, 4, 5, 6] else ('進入変化あり' if p.get('entry_changed') else '進入予想')
        return f'<p class="rl-note sub">進入は{kind} {"-".join(map(str, en))} の前提。</p>'

    def summary_band(self, race, p, rl):
        """レースの要約帯（タブの上・常に表示）。AIの見立てがないレースでは出さない（空欄・0%・推測値を出さない）。
        荒れ度はAI本命の1着確率の言い換え：70%以上=低、50%以上70%未満=中、50%未満=高。"""
        boats = [b for b in (p.get('boats') or []) if b.get('p_win') is not None and not b.get('absent')]
        if not boats:
            return ''
        top = max(boats, key=lambda b: (b['p_win'], -b['frame']))
        names = {b['frame']: b.get('name', '') for b in rl.get('boats', [])}
        pw = top['p_win']
        rough = '低' if pw >= 0.70 else '中' if pw >= 0.50 else '高'
        facts = []
        inp = (p.get('course_stats') or {}).get('in') or {}
        if inp.get('starts') and inp.get('escape') is not None:
            facts.append(f'<span>1コース逃げ率 <b>{inp["escape"] * 100:.0f}%</b></span>')
        facts.append(f'<span>荒れ度 <b>{rough}</b></span>')
        sel = race.get('primary_slip')
        bets = p.get('bets') or {}
        npts = len(sel['tickets']) if sel and sel.get('tickets') else (len(bets.get('main') or []) + len(bets.get('sub') or []) if bets.get('main') else 0)
        if npts:
            facts.append(f'<span>買い目 <b>{npts}点</b></span>')
        if race.get('deadline'):
            facts.append(f'<span>締切 <b class="num">{e(race["deadline"])}</b></span>')
        return (f'<section class="sumband" aria-label="AIの見立ての要約"><div class="sb-lab">AI本命 <small>{e(p.get("stage", ""))}予想</small></div>'
                f'<div class="sb-main"><span class="sb-who">{bt(top["frame"])}{e(names.get(top["frame"], ""))}</span><span class="sb-pct num">{pw * 100:.0f}<i>%</i></span></div>'
                f'<div class="sb-facts">{"".join(facts)}</div></section>')

    @staticmethod
    def in_survivor_block(race):
        """Show only the ticket fixed in a fully audited pre-deadline snapshot."""
        from .in_survivor import PROTOCOL, qualifies
        from .research_snapshot import valid_snapshot
        from .research_ledger import audit
        snap = race.get('research_snapshot') or {}
        if not valid_snapshot(snap, race):
            return ''
        row = {**(snap.get('inputs') or {}), 'decision': snap.get('decision'),
               'captured_at': snap.get('captured_at'), 'deadline_at': snap.get('deadline_at'),
               'fetched_at': snap.get('fetched_at'), 'provenance': 'timestamped_pre_deadline'}
        if audit(row):
            return ''
        shadow = (snap.get('decision') or {}).get('in_survivor_shadow') or {}
        ev = shadow.get('evidence') or {}
        if shadow.get('protocol') != PROTOCOL or not qualifies(ev):
            return ''
        tickets = shadow.get('tickets') or []
        ticket_html = ''.join(f'<span class="bet">{combo(t["combo"])}<b class="odds">{t["odds"]:g}倍</b><small>固定時AI {pct(t["probability"],1)}</small></span>' for t in tickets)
        ticket_html = f'<div class="bets">{ticket_html}</div>' if ticket_html else '<p class="sub">今回、オッズとAI確率を満たす研究券はありません。</p>'
        motor_note = (f'3コース艇の乗り手補正機力展示 {ev["third_motor_ex_seconds"]:+.3f}秒（{e(ev.get("third_motor_as_of") or "参照日不明")}時点・マイナスは速い方向）。'
                      if ev.get('third_motor_ex_seconds') is not None else '3コース艇の乗り手補正機力展示は参照なし。')
        return (f'<details class="panel evidence-details"><summary>インが残る高配当の形を検証中</summary>'
                f'<p>{bt(ev["in_frame"])}の過去1年の1コース1着{pct(ev["in_escape"])}（{ev["in_starts"]}走）。'
                f'{bt(ev["third_frame"])}は3コース1着{pct(ev["third_win"])}（{ev["third_starts"]}走）。'
                f'{motor_note}インが勝っても3コースが2・3着に入る形を、締切前のオッズで別に記録します。</p>'
                f'{ticket_html}<p class="sub">この券は研究用の仮想購入で、上の採用予想には足しません。'
                '確率×オッズのしきい値は収益性未確認。前向きの実績が貯まるまで有利な買い目とは判定しません。</p></details>')


    def race_page(self, d, jcd, race):
        rno = race["rno"]
        v = VENUES[jcd]["name"]
        page = Page(f"race/{d}/{SLUG[jcd]}-{rno}.html")
        p = race.get("prediction") or {}
        rl = race.get("racelist") or {"boats": []}
        bi = race.get("before") or {}
        res = race["result"] if race.get("result", {}).get("finished") else None
        bmap = {b["frame"]: b for b in rl["boats"]}
        pb = {b["frame"]: b for b in p.get("boats", [])}
        absent = absent_frames(race)
        rows = []
        for f in range(1, 7):
            b, q = bmap.get(f, {}), pb.get(f, {})
            name = b.get("name", "")
            link = self.racer_link(page, b.get("toban", ""))
            nm = f'<a href="{link}">{e(name)}</a>' if link else e(name)
            if f in absent:
                nm = f'<s>{nm}</s>'
            fl = ' <span class="pill absent-tag">欠場</span>' if f in absent else ""
            fl += f' <span class="pill lv1">F{b["f"]}</span>' if b.get("f") else ""
            nk = next((x for x in p.get("nokoshi") or [] if x["frame"] == f), None)
            if nk:
                fl += f' <span class="pill noko" title="{nk["course"]}コースでイン逃げのとき2・3着に残った率（{nk["n"]}走・平均{nk["base"] * 100:.0f}%）">逃げ残し{nk["rate"] * 100:.0f}%</span>'
            mot = b.get("motor_2")
            mv = f'<b>{e(str(mot))}<i>%</i></b>' if mot not in (None, '', '-') else '<b>-</b>'
            mcell = (f'<a class="rl-mot" href="{page.u("venue/" + SLUG[jcd] + "-motor.html")}#m{b["motor_no"]}">{mv}<small>{b["motor_no"]}号機</small></a>'
                     if b.get("motor_no") is not None else f'<span class="rl-mot">{mv}</span>')
            rows.append(f'<tr class="b{f}{' is-absent' if f in absent else ''}" data-frame="{f}" data-toban="{e(b.get("toban", ""))}" data-name="{e(name)}" data-motor="{jcd}-{b.get("motor_no") if b.get("motor_no") is not None else ""}"><td class="rl-bt">{brush_svg(f)}{bt(f)}</td><td class="race-person"><strong class="race-name">{nm}</strong><span class="race-meta sub"><span>{e(b.get("class", ""))}</span><span class="race-region">{e(b.get("branch", ""))}</span>{fl}</span></td>'
                        f'<td class="r num rl-n">{b.get("nat_win") or "-"}</td><td class="r num rl-n">{b.get("loc_win") or "-"}</td><td class="r num rl-m">{mcell}</td></tr>')
        w = bi.get("weather") or {}
        wind = p.get("wind") or {}
        comments = "".join(f"<li>{e(c)}</li>" for c in p.get("comments", []))
        ai_rows, alt_list = "", []
        if p.get("bets"):
            o = self.shown_odds(race)

            def odds_of(c):
                if not o.get("v"):
                    return None
                a, b2, c2 = map(int, c.split("-"))
                rest = [x for x in range(1, 7) if x != a]
                pairs = [(x, y) for x in rest for y in rest if x != y]
                return o["v"][(a - 1) * 20 + pairs.index((b2, c2))]

            def cells(arr):
                out = []
                for x in arr:
                    o_ = odds_of(x["combo"])
                    oh = f'<b class="odds">{o_}倍</b>' if o_ else ""
                    out.append(f'<span class="bet">{combo(x["combo"])}{oh}<small>AI {pct(x["p"], 1)}</small></span>')
                return "".join(out)

            hitp = ""
            if res:
                hitp = f'<span class="pill {"hit" if race.get("hit") else "miss"}">{"的中" if race.get("hit") else "不的中"}</span> '
            ai_rows = f"""<section class="slip"><div class="slip-h"><b>{hitp}予想（本線・押さえ）</b><span>{e(display_confidence(p.get('confidence', {}).get('label', '')))}・{e(p.get('stage', ''))}予想{'・確定オッズ' if o.get('final') else '・オッズ ' + e(o.get('at', '')) + '時点' if o.get('at') else ''}</span></div>
<div class="slip-b">{self.slip_body(p, cells)}</div></section>"""
            alt_list = self.alt_bets(p, cells)
            selected = race.get('primary_slip')
            if selected:
                ana = selected['kind'] == 'ana'
                heading = '穴予想・この買い目に絞る' if ana else '採用予想（本線・押さえ）'
                if ana:
                    pmap = dict(zip(COMBO_LIST, p.get('p3') or []))
                    content = '<div class="bets">'+cells([{'combo':c, 'p':pmap.get(c,0)} for c in selected['tickets']])+'</div>'
                    content += ('<p class="primary-note">PICK UP：この12点だけ（理由は下）</p>' if selected.get('source') == 'arechu' else
                                '<p class="primary-note">厳選穴の条件が成立したため、通常の本線・押さえを追加せず、この券だけを採用します。的中率は低くなり得ます。回収率改善は未確認です。</p>')
                else:
                    content = self.slip_body(p, cells)
                label = '確定' if selected.get('final') else '締切前は更新あり'
                ai_rows = f'<section class="slip primary-{"ana" if ana else "standard"}"><div class="slip-h"><b>{hitp}{heading}</b><span>{len(selected["tickets"])}点・{label}{"・確定オッズ" if o.get("final") else ""}</span></div><div class="slip-b">{content}</div></section>'
                ai_rows += f'<p class="sub" style="margin:0">このレースの結果と検証は、夜にXへ投稿します。 {X_PROFILE_LINK}</p>'
                alt_list = []
        inp = (p.get("course_stats") or {}).get("in")
        loss = ""
        if inp and inp.get("starts"):
            loss = "".join(f'<tr><td>{k}</td><td class="r num">{pct(inp["loss"].get(k, 0))}</td><td class="r num sub">{pct(inp["nat_loss"].get(k, 0))}</td></tr>' for k in ("差され", "捲られ", "捲り差され", "その他"))
            loss = f'<section class="panel"><h2>1コースの負け方 <small>直近1年・{inp["starts"]}走・逃げ率 {pct(inp["escape"])}（全国 {pct(inp["nat_escape"])}）</small></h2><div class="tbl-wrap"><table><thead><tr><th></th><th class="r">この選手</th><th class="r">全国</th></tr></thead><tbody>{loss}</tbody></table></div></section>'
        title = f"{v}{rno}R 予想（{jdate(d)}）競艇AI予想・オッズ・展示｜{SITE_NAME}"
        desc = f"{jdate(d)}のボートレース{v} {rno}R（締切{race.get('deadline', '')}）の推奨買い目、合成オッズ、展示タイム、選手のコース別成績、結果。"
        vp = Page(page.path)
        ks_line, ks_sec = self.konsetsu_block(d, jcd, race) if rl['boats'] else ('', '')
        body = f"""<section class="race-head"><div><span class="eyebrow">{e(v)} · {jdate(d)} · {e(race.get('race_name', ''))}</span>
<h1 data-dl="{race.get('date', '')} {e(race.get('deadline', ''))}">{e(v)} {rno}R 予想 <span class="sub num" style="font-size:14px">締切 {e(race.get('deadline', ''))}{f"（予定 {e(race['deadline_sched'])}）" if race.get('deadline_sched') and not res else ''}</span></h1></div></section>
{self.race_status_block(d, jcd, race)}
{self.freshness_block(page, race.get('updated_at', ''), f'{d}-{jcd}-{rno}') if d == self.idx.get('date') and not res else ''}
<div class="race-grid"><div style="display:grid;gap:16px;min-width:0">
{self.summary_band(race, p, rl)}
<nav class="rtabs race-tabs rt2" role="tablist"><button data-t="yoso" role="tab">出走表</button><button data-t="kaiseki" role="tab">解析</button><button data-t="tenji" role="tab">展示{'' if bi.get('boats') else ' <small>前</small>'}</button><button data-t="odds" role="tab">オッズ</button><button data-t="kekka" role="tab">結果{'' if res else ' <small>待ち</small>'}</button>{'<button data-t="premium" role="tab">プレミアム</button>' if PREMIUM_TAB else ''}</nav>
<div class="tabp" data-p="yoso" style="display:grid;gap:16px;min-width:0">
{'' if rl['boats'] else '<section class="panel"><p style="margin:0">出走表はまだ取り込んでいません。締切の2時間前ごろから、予想・展示・オッズの順に自動で表示されます。</p></section>'}
{f'<section class="rl-sec"><h2>出走表</h2>' if rl['boats'] else '<section class="rl-sec" hidden>'}
<div class="rl-wrap"><table class="rl-tbl" role="table" aria-label="出走選手の級別・全国勝率・当地勝率・モーター2連率"><thead><tr><th><span class="vh">枠</span></th><th>選手</th><th class="r">全国</th><th class="r">当地</th><th class="r">モーター</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
{ks_line}
{self.entry_note(p)}
{self.race_win_line(race)}
</section>
{ks_sec}
<section class="panel nb" id="mynote" data-date="{d}" data-jcd="{jcd}" data-venue="{e(v)}" data-rno="{rno}" hidden></section>
</div>
<div class="tabp" data-p="kaiseki" style="display:grid;gap:16px;min-width:0" hidden>
{'' if p.get('boats') else '<section class="panel"><p class="sub" style="margin:0">AIの見立ては、出走表を取り込んだあとに表示します。</p></section>'}
{self.ai_block(p, {b["frame"]: b.get("name", "") for b in rl["boats"]})}
{ai_rows}
{self.premium_line(page) if rl['boats'] else ''}
{self.in_survivor_block(race)}
{self.arechu_block(race, page)}
{self.alt_block(alt_list, self.tsuke_block(race, p, res), self.ana_block(race, p)) if not race.get('primary_slip') else ''}
{f'<section class="panel"><h2>見立て</h2><ul class="comments">{comments}</ul></section>' if comments else ''}
{self.evidence_block(page, race, p, reason=False)}
{self.cond_block(jcd, p, [{"frame": b["frame"], "name": b.get("name", ""), "toban": b.get("toban", ""), "course": pb.get(b["frame"], {}).get("course", b["frame"])} for b in rl["boats"]])}
{self.course_swap_block(page, rl, pb)}
{loss}
<details class="kw" id="kuwashiku"><summary>くわしく <small>穴の根拠・スタート・節間の比較・今節成績</small></summary><div class="kw-b">
{self.evidence_reason(race, p)}
{self.worry_block(p)}
{self.fstart_block(p)}
<div id="setsukan">{self.meeting_block(d, jcd, race, page)}</div>
</div></details>
</div>
<div class="tabp" data-p="tenji" style="display:grid;gap:16px;min-width:0" hidden>
{self.ex_tab(d, jcd, rno, race, p)}
</div>
<div class="tabp" data-p="odds" style="display:grid;gap:16px;min-width:0" hidden>
{self.reco_block(race, res) or '<section class="panel"><p class="sub" style="margin:0">オッズでの買い目の判定は締切35分前から出します。</p></section>'}
<section id="live" class="panel" hidden></section>
<section id="pick" class="panel" hidden></section>
</div>
<div class="tabp" data-p="kekka" style="display:grid;gap:16px;min-width:0" hidden>
{self.result_block(d, race, p, res, page) or '<section class="panel"><p class="sub" style="margin:0">レースが終わると、着順・払戻・本番のスタートをここに表示します（締切の15分後ごろ）。</p></section>'}
</div>
{'' if not PREMIUM_TAB else f'''<div class="tabp" data-p="premium" hidden>
{premium_gate('race', 'モーター評価', f' data-date="{e(d)}" data-venue="{e(jcd)}" data-race="{int(rno)}"')}
<p class="premium-about"><a href="{page.u('premium.html')}">プレミアムについて →</a></p>
</div>'''}
<script>(function(){{var bs=document.querySelectorAll('.rtabs button'),ps=document.querySelectorAll('.tabp');
function sh(t){{bs.forEach(function(b){{b.classList.toggle('on',b.dataset.t===t);b.setAttribute('aria-selected',b.dataset.t===t)}});ps.forEach(function(x){{x.hidden=x.dataset.p!==t}});try{{history.replaceState(null,'','#'+t)}}catch(e){{}}}}
bs.forEach(function(b){{b.onclick=function(){{sh(b.dataset.t)}}}});var h=(location.hash||'').slice(1),old=h==='evidence'||h==='setsukan';sh(old?'kaiseki':(['yoso','kaiseki','tenji','odds','kekka'{",'premium'" if PREMIUM_TAB else ''}].indexOf(h)>=0?h:'{'kekka' if res else 'yoso'}'));if(h==='setsukan'){{var k=document.getElementById('kuwashiku');if(k)k.open=true;}}if(old)document.getElementById(h)?.scrollIntoView()}})()</script>

</div>
<aside class="panel" style="display:grid;gap:6px"><h2>水面気象 <small data-wx="as_of">{e(w.get('as_of', '') or '展示前')}</small></h2>
<div class="wx"><div><small>風</small><b>{e(wind.get('type', '-'))}</b></div><div><small>風速</small><b data-wx="wind_speed">{w.get('wind_speed', '-')}m</b></div><div><small>波高</small><b data-wx="wave_cm">{w.get('wave_cm', '-')}cm</b></div>
<div><small>天候</small><b style="font-family:var(--body)" data-wx="weather">{e(w.get('weather', '-') or '-')}</b></div><div><small>気温</small><b data-wx="air_temp">{w.get('air_temp', '-')}℃</b></div><div><small>水温</small><b data-wx="water_temp">{w.get('water_temp', '-')}℃</b></div></div>
<p class="sub"><a href="{vp.u('venue/' + SLUG[jcd] + '.html')}">{e(v)}の水面の特徴とコース別成績 →</a></p>
<div class="ad-slot" data-slot="race_side"></div></aside></div>"""
        live = {"date": d, "jcd": jcd, "rno": rno, "deadline": race.get("deadline", ""), "historical": d < self.idx.get('date', d),
                "bets": race['primary_slip']['tickets'] if race.get('primary_slip') else ([b["combo"] for b in (race.get("reco") or {}).get("bets", [])] if (race.get("reco") or {}).get("verdict") == "自信あり" else []), "targets": self.targets_in(jcd, rno) if d == self.idx.get("date") else [],
                "odds": self.shown_odds(race).get("v"), "odds_at": self.shown_odds(race).get("at", ""), "odds_final": bool(self.shown_odds(race).get("final")),
                "p3": (race.get("prediction") or {}).get("p3")}
        live_ex = self.live_ex_on(d, race)
        if live_ex:
            live["live_ex"] = True
        script = f'<script>window.__RACE__={json.dumps(live)};</script><script src="{page.asset("pick.js")}"></script><script src="{page.asset("live.js")}"></script>'
        if live_ex:
            script += f'<script src="{page.asset("live-exhibition.js")}" defer></script>'
        # 小さい字の説明（根拠・検証の数字）は「くわしく」に畳む
        import re as _re
        body = _re.sub(r'<p class="sub">(.*?)</p>', lambda m: f'<details class="more"><summary>くわしく</summary><p>{m.group(1)}</p></details>', body, flags=_re.S)
        if d < self.idx.get('date', d):
            body = (f'<div class="archive-return"><a href="{page.u("races/" + d + ".html")}#v{jcd}">← {d[:4]}/{d[4:6]}/{d[6:]}の開催に戻る</a>'
                    '<p class="archive-note">予想・展示・オッズは当時の保存分です。選手・コースなどの集計は現在の値を含みます。</p></div>') + body
        crumb = (f'races/{d}.html#v{jcd}', v) if d < self.idx.get('date', d) else (f'venue/{SLUG[jcd]}.html', v)
        self.put(page.path, page.render(title, desc, body, [crumb, ("", f"{rno}R")], script=script,
                                        og=self.race_og(d, jcd, race, p)))

    def race_og(self, d, jcd, race, p):
        """今日のレースだけ、シェア用の画像を作る（過去のレースはサイト共通の画像）"""
        if d != self.idx.get("date") or not (p.get("bets") or {}).get("main"):
            return None
        path = f"og/{d}/{SLUG[jcd]}-{race['rno']}.png"
        boats = p.get("boats") or []
        top = max(boats, key=lambda b: b.get("p_win") or 0) if boats else None
        wd = "月火水木金土日"[datetime.strptime(d, "%Y%m%d").weekday()]
        try:
            self.bins[path] = ogimg.race_image(VENUES[jcd]["name"], race["rno"], f"{jdate(d)}({wd})", race.get("deadline", ""),
                                               (race.get("race_name") or "")[:12], race['primary_slip']['tickets'] if race.get('primary_slip') else [x["combo"] for x in p["bets"]["main"]],
                                               (top["frame"], top["p_win"]) if top and top.get("p_win") else None,
                                               display_confidence((p.get("confidence") or {}).get("label", "")))
        except Exception as ex:   # 画像が作れなくてもページは出す
            print("og skip", path, ex)
            return None
        return path

    # ------------------------------------------------------------ トップ
    def race_rows(self, page, d, jcd, races):
        rows = []
        for r in races:
            rc = r.get("reco")
            gachi = bool(rc and rc["verdict"] == "購入非推奨")
            tg = self.targets_in(jcd, r["rno"])
            if rc:
                # 狙い目は「推奨買い目に入っている艇」だけ出す（買い目と言うことをそろえる）。ガチガチ（買い目なし）では出さない
                tg = [f for f in tg if f in (rc.get("boats") or [])] if "boats" in rc else ([] if gachi else tg)
            chips = [f'<span class="chip tg">狙い目 {bt(f)}</span>' for f in tg]
            if r.get("ana"):
                chips.insert(0, '<span class="chip an">高回収狙い</span>')
            if r.get("tsuke"):
                chips.insert(0, '<span class="chip tk">厳選穴</span>')

            if r.get("in_worry") and gachi:
                # 人気はインに集中しているのに、イン不安の材料がある → 1つのラベルにまとめる
                chips.insert(0, '<span class="chip gc">イン人気過剰</span>')
            elif r.get("in_worry"):
                chips.insert(0, f'<span class="chip iw{r["in_worry"]}">イン不安</span>')
            elif gachi:
                chips.append('<span class="chip gc">ガチガチ</span>')
            if rc and rc["verdict"] == "自信あり":
                chips.insert(0, '<span class="chip cf">自信あり</span>')
            if r.get("hit") and r.get("result") and self.finished(r):
                chips.insert(0, '<span class="chip hitc">的中</span>')
            tag = "".join(chips)
            resh = f'{combo(r["result"])}<br><span class="num sub">{yen(r.get("payout"))}</span>' if r.get("result") and self.finished(r) else ""
            dlh = (f'<span class="pill ra-pill">{e(r["cancelled"])}</span>' if r.get("cancelled") and not r.get("result")
                   else r["deadline"] + (f' <small class="ra-sched">予定 {e(r["sched"])}</small>' if r.get("sched") else ""))
            rows.append(f'<tr data-dl="{d} {r["deadline"]}"><td><a href="{self.race_link(page, d, jcd, r["rno"])}"><strong>{r["rno"]}R</strong></a></td><td class="num">{dlh}</td><td>{tag}</td><td>{resh}</td></tr>')
        return "".join(rows)

    @staticmethod
    def reco_summary(rc):
        """一覧用の要約：点数と合成オッズだけ（中身はレースページで）"""
        return f'<span class="rs"><span class="sub">絞り込み</span><span class="rs-n">{rc["n"]}点</span></span><span class="num" style="white-space:nowrap">合成 {float(rc["comp"]):.2f}倍</span>'

    def finished(self, r):
        return bool(r.get("result")) and r["deadline"] <= self.now.strftime("%H:%M")

    def status_alert_block(self, page, jcd=None):
        """天候などによる中止・順延・締切の遅れ（race_status.alerts）。今日のトップ・場ページの上に目立つ帯で出す"""
        if not self.idx or self.idx.get("date") != self.now.strftime("%Y%m%d"):
            return ""
        items = alerts(self.idx, self.now, jcd)
        if not items:
            return ""
        lis = []
        for it in items:
            where = (self.race_link(page, self.idx["date"], it["jcd"], it["rno"]) if it.get("rno")
                     else page.u(f'venue/{SLUG[it["jcd"]]}.html'))
            name = "" if jcd else f'<a href="{where}">{e(it["name"])}</a> '
            text = e(it["text"]) if not jcd or not it.get("rno") else f'<a href="{where}">{e(it["text"])}</a>'
            lis.append(f'<li class="{"ra-late" if it["kind"] == "遅延" else "ra-stop"}"><b>{e(it["kind"])}</b>{name}{text}</li>')
        return f'<section class="race-alert" role="status"><h2>天候などによる変更 <small>公式の発表から</small></h2><ul>{"".join(lis)}</ul></section>'

    def race_status_block(self, d, jcd, race):
        """レースページの上の帯：中止（公式の状態・結果ページ）と、5分以上の締切の遅れ"""
        res = race.get("result") or {}
        if res.get("finished"):
            return ""
        cancel = race.get("stopped") or ("中止" if res.get("cancelled") else "")
        venue = Page(f"race/{d}/{SLUG[jcd]}-{race['rno']}.html").u(f"venue/{SLUG[jcd]}.html")
        if cancel:
            return (f'<section class="race-alert ra-race" role="status"><h2>このレースは{e(cancel)}です <small>公式の発表から</small></h2>'
                    f'<p>ほかのレースの状況は<a href="{venue}">{e(VENUES[jcd]["name"])}のページ</a>へ。</p></section>')
        if d == self.idx.get("date") and race.get("deadline_sched"):
            late = delay_min({"deadline": race.get("deadline", ""), "sched": race["deadline_sched"]})
            if late >= ALERT_DELAY_MIN:
                return (f'<section class="race-alert ra-race ra-late" role="status"><h2>締切が遅れています <small>公式の発表から</small></h2>'
                        f'<p>締切 <b class="num">{e(race["deadline"])}</b>（予定 {e(race["deadline_sched"])}・{late}分遅れ）</p></section>')
        return ""

    def venue_tile(self, page, jcd, v):
        """トップの24場グリッドの1マス。開催中＝点・場名・○日目・次の締切。休み＝グレーで次回の開始日。格はG1以上だけ"""
        name = VENUES[jcd]["name"]
        href = page.u(f"venue/{SLUG[jcd]}.html")
        if not v:
            from .next_meetings import upcoming, short_date
            event = upcoming(getattr(self, 'next_meetings', {}), jcd, self.idx.get('date') or self.now.strftime('%Y%m%d'))
            label = f'{short_date(event["from"])}〜' if event else '—'
            return (f'<a class="vt off" href="{href}#next-meeting"><b>{e(name)}</b>'
                    f'<span class="vt-d">次回</span><span class="st">{label}</span></a>')
        import re as _re
        dd = v.get("day", "")
        m = _re.search(r"(\d)日目$", dd)
        last = dd.endswith("最終日")
        day = "初日" if dd.endswith("初日") else "最終日" if last else (f"{m.group(1)}日目" if m else "")
        end = "開催終了" if last else "本日終了"
        if v.get("cancelled"):
            st = "中止"
        else:
            hm = self.now.strftime("%H:%M")
            nxt = next((r for r in v["races"] if r["deadline"] > hm and not r.get("result") and not r.get("cancelled")), None)
            rest = ",".join(f'{r["rno"]}@{r["deadline"]}' for r in v["races"] if r["deadline"] > hm and not r.get("result") and not r.get("cancelled"))
            if not nxt and v.get("stop"):
                end = v["stop"]["label"]   # 天候などで以降中止・順延（race_status）
            st = (f'<span data-dl="{self.idx.get("date")} {nxt["deadline"]}" data-next="{rest}" data-end="{end}">{nxt["rno"]}R <span class="num">{nxt["deadline"]}</span></span>'
                  if nxt else end)
        g = v.get("grade", "")
        badge = f'<i class="g g-{e(g)}">{e(g)}</i>' if g in ("SG", "PG1", "G1") else ""
        return (f'<a class="vt on{" done" if st in ("本日終了", "開催終了") else ""}" href="{href}"><b>{e(name)}</b>{badge}'
                f'<span class="vt-d{" fin" if last else ""}">{e(day)}</span><span class="st">{st}</span></a>')

    def freshness_block(self, page, revision, key=''):
        return (f'<div hidden id="page-freshness" data-revision="{e(revision)}" '
                f'data-source="{e(page.u("freshness.json"))}" data-key="{e(key)}"></div>')

    @staticmethod
    def home_race_group(title, note, upcoming, completed):
        if not upcoming and not completed:
            return ''
        history = (f'<details class="home-race-history"><summary>本日の結果 {len(completed)}R</summary>'
                   f'<div class="home-race-list">{"".join(completed)}</div></details>') if completed else ''
        return (f'<section class="home-race-group" data-tap="cond"><h2>{e(title)}</h2>{f"<p class=sub>{e(note)}</p>" if note else ""}'
                f'<div class="home-race-list">{"".join(upcoming)}</div>{history}</section>')

    def freshness_manifest(self):
        date = self.idx.get('date') or self.now.strftime('%Y%m%d')
        since = (datetime.strptime(date, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
        revisions = {f"{d}-{r['jcd']}-{r['rno']}": r.get('updated_at', '')
                     for d, races in self.day_races.items() if d >= since
                     for r in races if r.get('jcd') and r.get('rno')}
        self.put('freshness.json', json.dumps({'date': date, 'updated_at': self.idx.get('updated_at', ''),
                                             'races': revisions}, separators=(',', ':')))

    HOME_ROWS = 3

    def home_more(self, rows, label):
        """4件目以降は「ほか◯件」のピルで開く"""
        head, rest = rows[:self.HOME_ROWS], rows[self.HOME_ROWS:]
        more = (f'<details class="hl-more"><summary class="pill">ほか{len(rest)}{label}</summary>{"".join(rest)}</details>') if rest else ''
        return "".join(head) + more

    def home_buffs(self, page):
        """トップ左列：金・銀バフ（締切前）。1件2行：レース・締切／艇・金銀"""
        d = self.idx.get("date")
        hm = self.now.strftime("%H:%M")
        items = [x for x in self.buff_all_today() if not x[2].get("result") and x[0] > hm]
        items.sort(key=lambda x: (x[5] != "gold", x[0]))
        rows = [f'<a class="hl" data-dl="{d} {dl}" href="{self.race_link(page, d, v["jcd"], r["rno"])}"><span class="hl-1"><b>{e(v["name"])} {r["rno"]}R</b><span class="num">{dl}</span></span>'
                f'<span class="hl-2">{bt(b["frame"])} {e(b["name"].split(" ")[0])}<i class="tier-tag tier-{tr}">{"金" if tr == "gold" else "銀"}</i></span></a>'
                for dl, v, r, b, bf, tr in items]
        body = self.home_more(rows, "件") if rows else '<p class="hl-none">まだなし</p>'
        return f'<section class="home-col" data-tap="buff"><h2>金・銀バフ</h2><div class="hl-list">{body}</div></section>'

    def home_targets(self, page):
        """トップ右列：今日の狙い目レーサー（スコア順）。1件2行：レース・締切／艇・コース・スコア"""
        d = self.idx.get("date")
        items = self.target_items()
        hm = self.now.strftime("%H:%M")
        rows = [f'<a class="hl" data-dl="{d} {r["deadline"]}" href="{self.race_link(page, d, v["jcd"], r["rno"])}"><span class="hl-1"><b>{e(v["name"])} {r["rno"]}R</b><span class="num">{r["deadline"]}</span></span>'
                f'<span class="hl-2">{bt(b["frame"])} {e(b["name"].split(" ")[0])}<span class="hl-c">{c}コース</span><b class="num hl-s">{sc:.2f}</b></span></a>'
                for sc, v, r, b, c, op in items if not r.get("result") and r["deadline"] > hm][:self.HOME_ROWS]
        pill = f' <a class="pill pill-s" href="{page.u("targets.html")}#today">{len(items)}人</a>' if items else ''
        return f'<section class="home-col" data-tap="target"><h2>狙い目レーサー{pill}</h2><div class="hl-list">{"".join(rows) or "<p class=hl-none>まだなし</p>"}</div></section>'

    def index_page(self):
        from .day_browser import date_picker
        page = Page("index.html")
        d = self.idx.get("date", self.now.strftime("%Y%m%d"))
        held = {v["jcd"]: v for v in self.idx.get("venues", [])}
        soon = []
        for v in self.idx.get("venues", []):
            for r in v["races"]:
                if not r.get("result") and r["deadline"] > self.now.strftime("%H:%M") and not v.get("cancelled") and not r.get("cancelled"):
                    soon.append((r["deadline"], v, r))
        soon.sort(key=lambda x: x[0])
        # 24場を公式の場番号順（01桐生〜24大村）で全部並べる。開催中かどうかは点・色で見せ、順番は変えない（2026-12-20）
        tiles = "".join(self.venue_tile(page, jcd, held.get(jcd)) for jcd in sorted(VENUES))
        soonh = []
        for k, (_, v, r) in enumerate(soon[:8]):
            soonh.append(f'<a class="sc" data-dl="{d} {r["deadline"]}" data-soon="1"{" hidden" if k >= 3 else ""} href="{self.race_link(page, d, v["jcd"], r["rno"])}">'
                         f'<b>{e(v["name"])} {r["rno"]}R</b><span class="num">{r["deadline"]}</span>'
                         f'{"<small class=" + chr(34) + "ra-sched" + chr(34) + ">遅延</small>" if delay_min(r) >= ALERT_DELAY_MIN else ""}</a>')
        soonh = "".join(soonh)
        hon_cards, hon_done = [], []
        for v in self.idx.get("venues", []):
            for r in v["races"]:
                hm = r.get("hon")
                if not hm:
                    continue
                href = self.race_link(page, d, v["jcd"], r["rno"])
                if self.finished(r):
                    hon_done.append(hm.get("hit"))
                    if hm.get("hit"):
                        hon_cards.append((1, r["deadline"], f'<a class="cfc hmc" href="{href}"><div class="row"><strong>{e(v["name"])} {r["rno"]}R</strong><span class="pill hit">的中</span></div><div class="row"><span class="sub">{bt(hm["in"])}-{bt(hm["axis"])} {hm["n"]}点</span><span class="num">{yen(r.get("payout"))}</span></div></a>'))
                    continue
                cp = f'<span class="num">合成 {hm["comp"]:.1f}倍</span>' if hm.get("comp") else '<span class="sub">オッズ待ち</span>'
                hon_cards.append((0, r["deadline"], f'<a class="cfc hmc" data-dl="{d} {r["deadline"]}" href="{href}"><div class="row"><strong>{e(v["name"])} {r["rno"]}R</strong><span class="num">{r["deadline"]}締切</span></div><div class="row"><span class="sub">{bt(hm["in"])}-{bt(hm["axis"])} {hm["n"]}点</span>{cp}</div></a>'))
        hon_cards.sort(key=lambda x: (x[0], x[1]))
        honh = (f'<section style="display:grid;gap:10px"><h2>イン軸3点 <small>AIがイン1着と2着軸を高く見たレース{f"・本日 {len(hon_done)}R中{sum(1 for x in hon_done if x)}的中" if hon_done else ""}</small></h2>'
                f'<div class="strip">{"".join(c for _, _, c in hon_cards)}</div></section>') if hon_cards else ""
        ana_cards, ana_done = [], []
        for v in self.idx.get("venues", []):
            for r in v["races"]:
                t = r.get("tsuke")
                if not t:
                    continue
                href = self.race_link(page, d, v["jcd"], r["rno"])
                if self.finished(r):
                    h = t.get("hit")
                    pay = f' {yen(r.get("payout"))}' if h else ''
                    ana_done.append(f'<a class="home-race-row" href="{href}"><span>{e(v["name"])} {r["rno"]}R</span><span class="sub">{"的中" if h else "不的中"}{pay}</span></a>')
                else:
                    cp = f'<span class="num">合成 {t["comp"]:.1f}倍</span>' if t.get("comp") else '<span class="sub">オッズ待ち</span>'
                    ana_cards.append((0, r["deadline"], f'<a class="home-race-row" data-dl="{d} {r["deadline"]}" href="{href}"><span>{e(v["name"])} {r["rno"]}R</span><span class="sub num">{r["deadline"]}締切</span></a>'))
        ana_cards.sort(key=lambda x: (x[0], x[1]))
        anah = self.home_race_group('条件に合うレース', '検証中・高配当を示すものではありません', [c for _, _, c in ana_cards], ana_done)
        pickup = self.arechu_top(page)
        body = f"""<section class="home-head"><img class="home-boat" src="{page.u('img/boat-sm.webp')}" width="168" height="100" alt="" aria-hidden="true"><h1>今日の競艇予想<small>水面の変化を、穴の根拠へ。</small></h1><span class="home-date">{jdate(d)}</span>{self.freshness_block(page, self.idx.get('updated_at', ''))}</section>
{self.status_alert_block(page)}
{f'<section class="home-sec" data-tap="soon"><h2>まもなく締切 <a class="pill pill-s" href="{page.u("odds.html")}">オッズ一覧</a></h2><div class="soon3" data-soon-max="3">{soonh}</div></section>' if soonh else ''}
<section id="held-races" class="home-sec" data-tap="venue"><h2>本日の開催 <small>{len(held)}場</small></h2><div class="vtiles">{tiles}</div></section>
<nav class="home-entry home-main3" aria-label="一覧"><a class="hbtn" data-tap="odds" href="{page.u('odds.html')}">オッズ一覧</a><a class="hbtn" data-tap="results" href="{page.u('results.html')}">払戻金</a><a class="hbtn" data-tap="motor" href="{page.u('motor.html')}">モーター相場</a></nav>
<div class="home-pair">{self.home_buffs(page)}{self.home_targets(page)}</div>
<nav class="home-entry" data-tap="menu" aria-label="ほかのページ"><a class="hbtn" href="{page.u('targets.html')}">コース巧者</a><a class="hbtn" href="{page.u('racer/index.html')}">情報検索</a></nav>
{self.grade_banner(page)}
{pickup if 'pu-row' in pickup else ''}
{anah}
<section class="home-sec home-past" data-tap="past"><h2>過去の開催</h2>{date_picker(page, d, d)}</section>
<div class="ad-slot" data-slot="home_mid"></div>
<nav class="home-pills" data-tap="guide" aria-label="読みもの"><a class="pill" href="{page.u('guide/index.html')}">はじめての方へ</a><a class="pill" href="{page.u('tools/composite.html')}">合成オッズ計算</a><a class="pill" href="{page.u('about.html')}#yoso">予想の仕組み</a><a class="pill" href="{page.u('install.html')}">ホーム画面に追加</a></nav>"""
        self.put("index.html", page.render(f"今日のボートレース予想｜全場の推奨買い目・合成オッズ｜{SITE_NAME}",
                                           "ボートレース全場の今日の予想。公式データと展示・オッズから、合成オッズ5倍以上の推奨買い目、購入非推奨レース、選手のコース別成績を毎日自動更新。", body, script=f'<script src="{page.asset("day-browser.js")}" defer></script>'))

    # ------------------------------------------------------------ 払戻金一覧
    def results_pages(self):
        today = self.idx.get("date")
        days = sorted(set(getattr(self, "day_races", {}) or {}) | ({today} if today else set()))
        for i, d in enumerate(days):
            if d > (today or d):
                continue
            venues = {}
            if d == today:
                for v in self.idx.get("venues", []):
                    venues[v["jcd"]] = {"name": v["name"], "day": v.get("day", ""), "grade": v.get("grade", ""), "cancelled": v.get("cancelled"),
                                        "races": [{"rno": r["rno"], "deadline": r.get("deadline", ""), "result": r.get("result") if self.finished(r) else None,
                                                   "payout": r.get("payout"), "ninki": r.get("ninki"), "hit": r.get("hit")} for r in v.get("races", [])]}
            for race in (getattr(self, "day_races", {}).get(d) or []):
                jcd = race["jcd"]
                res = race["result"] if race.get("result", {}).get("finished") else None
                row = {"rno": race["rno"], "deadline": race.get("deadline", ""), "result": res["trifecta"] if res else None,
                       "payout": res.get("trifecta_payout") if res else None, "ninki": res.get("trifecta_ninki") if res else None, "hit": race.get("hit")}
                v = venues.setdefault(jcd, {"name": VENUES[jcd]["name"], "day": "", "grade": "", "races": []})
                old = next((x for x in v["races"] if x["rno"] == row["rno"]), None)
                if old is None:
                    v["races"].append(row)
                elif row["result"] and not old.get("result"):
                    old.update({k: row[k] for k in ("result", "payout", "ninki", "hit")})
                elif row["result"] and old.get("result") and not old.get("ninki"):
                    old["ninki"] = row["ninki"]
            self.results_page(d, venues, days[i - 1] if i > 0 else None, days[i + 1] if i + 1 < len(days) else None, d == today,
                              [x for x in days if x <= (today or x)])

    def results_page(self, d, venues, prev, nxt, is_today, days=()):
        path = f"results/{d}.html"
        page = Page(path)
        cards, n_done, n_man, n_hit, n_all = [], 0, 0, 0, 0
        for jcd in sorted(venues):
            v = venues[jcd]
            rows = []
            for r in sorted(v["races"], key=lambda x: x["rno"]):
                n_all += 1
                href = self.race_link(page, d, jcd, r["rno"])
                # ページを作らない古い日は開催ページの場アンカー（#v02）へ行くので、#kekka を重ねない
                href_kekka = href if "#" in href else href + "#kekka"
                if r.get("result"):
                    n_done += 1
                    pay = r.get("payout") or 0
                    n_man += pay >= 10000
                    n_hit += bool(r.get("hit"))
                    hitc = '<span class="chip hitc">的中</span>' if r.get("hit") else ""
                    rows.append(f'<tr><td><a href="{href_kekka}"><b>{r["rno"]}R</b></a></td><td><a href="{href_kekka}">{combo(r["result"])}</a></td>'
                                f'<td class="r num{" man" if pay >= 10000 else ""}">{yen(r.get("payout"))}</td><td class="r num sub">{r.get("ninki") or ""}</td><td>{hitc}</td></tr>')
                else:
                    dl = r.get("deadline", "")
                    st = f'<span data-dl="{d} {dl}">{dl}締切</span>' if is_today and dl else ("中止・結果なし" if not is_today else "")
                    rows.append(f'<tr class="pend"><td><a href="{href}"><b>{r["rno"]}R</b></a></td><td colspan="4" class="sub num">{st}</td></tr>')
            if v.get("cancelled"):
                rows = ['<tr><td colspan="5" class="sub">中止</td></tr>']
            g = v.get("grade", "")
            head = f'<a href="{page.u("venue/" + SLUG[jcd] + ".html")}"><b>{e(v["name"])}</b></a>' + (f' <i class="g g-{e(g)}">{e(g)}</i>' if g else "") + f' <span class="sub">{e(v.get("day", ""))}</span>'
            cards.append(f'<section class="rcard panel" id="{SLUG[jcd]}"><h3>{head}</h3><table class="rtbl"><thead><tr><th>R</th><th>3連単</th><th class="r">払戻</th><th class="r">人気</th><th></th></tr></thead><tbody>{"".join(rows)}</tbody></table></section>')
        nav = " ".join(x for x in (
            f'<a href="{page.u(f"results/{prev}.html")}">← {jdate(prev)}</a>' if prev else "",
            f'<a href="{page.u(f"results/{nxt}.html")}">{jdate(nxt)} →</a>' if nxt else "") if x)
        summary = (f'{len(venues)}場・{n_done}/{n_all}R 確定・万舟 <b class="man">{n_man}</b>本・採用予想的中 <b>{n_hit}</b>R' if venues else "この日のデータはありません。")
        body = f"""<section style="display:grid;gap:6px"><span class="eyebrow">{jdate(d)}</span>
<h1>{jdate(d)}の競艇結果・払戻金一覧</h1>
<p class="sub">{summary}{'　最終更新 ' + e((self.idx.get('updated_at') or '')[11:]) + '（5分ごとに自動更新）' if is_today else ''}</p>
<p class="sub">3連単の組番・払戻金（確定オッズ×100円）・人気。1万円以上（万舟）は赤字。「的中」は採用した予想券に入っていたレース。組番をタップすると予想と結果へ。</p>
{f'<p class="rnav">{nav}</p>' if nav else ''}{f'<p class="rnav"><a href="{page.u("odds.html")}">発売中のレースはオッズ一覧へ →</a></p>' if is_today else ''}</section>
<div class="rgrid">{''.join(cards)}</div>
{f'<p class="sub" style="margin:0">外れたレースの検証も含めて、夜にXへ投稿しています。 {X_PROFILE_LINK}</p>' if is_today else ''}"""
        # 保存している日の結果へ1回で行けるように（前後の日をたどらなくてよい）
        others = [x for x in sorted(days, reverse=True) if x != d]
        if others:
            body += ('<details class="more"><summary>ほかの日の結果・払戻金</summary><p class="rnav">'
                     + ' '.join(f'<a href="{page.u(f"results/{x}.html")}">{jdate(x)}</a>' for x in others) + '</p></details>')
        script = "<script>setTimeout(function(){location.reload()},300000)</script>" if is_today else ""
        title = f"{jdate(d)}の競艇結果・払戻金一覧｜ボートレース全場の3連単・確定オッズ｜{SITE_NAME}"
        # 説明文にはその日の実数（場数・確定R・万舟・的中）を入れる。日ごとに別の文になる
        counts = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', summary)).strip() if venues else ''
        desc = f"{jdate(d)}の競艇（ボートレース）全場の3連単の結果・払戻金（確定オッズ）・人気。" + (counts.replace(' ', '') + '。' if counts else '')
        self.put(path, page.render(title, desc, body, [("", "払戻金一覧")], script=script))
        if is_today:
            tp = Page("results.html")
            body2 = body.replace('href="../', 'href="')
            self.put("results.html", tp.render(f"今日の競艇結果・払戻金一覧｜ボートレース全場の3連単・確定オッズ｜{SITE_NAME}",
                                               f"今日（{jdate(d)}）の競艇・ボートレース全場の結果と払戻金（確定オッズ）。5分ごとに更新。万舟の数と、艇ろぐの予想の的中レースも。",
                                               body2, [("", "本日の払戻金一覧")], script=script))

    # ------------------------------------------------------------ 単勝オッズ（締切前だけ・表示用）
    @staticmethod
    def win_odds_shown(race):
        """表示する単勝オッズ {"at", "v":[1〜6号艇]}。締切前で、値があるときだけ。無ければ None"""
        wo = race.get("win_odds") or {}
        v = wo.get("v") or []
        if len(v) != 6 or not any(isinstance(x, (int, float)) and x > 0 for x in v) or (race.get("result") or {}).get("finished"):
            return None
        return wo

    def win_chips(self, wo):
        """1〜6号艇の単勝を横一列に（艇の色＋オッズ。値が無い艇は「-」）"""
        return "".join(f'<span class="wo">{bt(i + 1)}<b class="num wv">{x:,.1f}</b></span>' if isinstance(x, (int, float)) and x > 0
                       else f'<span class="wo">{bt(i + 1)}<b class="num wv sub">-</b></span>' for i, x in enumerate(wo["v"]))

    def premium_line(self, page):
        """解析タブのプレミアムの案内（1行・2027-01-01）。言うのは中身と値段だけ（当たる・儲かるとは書かない）"""
        return (f'<p class="pm-line"><a href="{page.u("premium.html")}"><span><b>6艇のモーターを S〜D で。</b>'
                f'<small>全場のモーター相場も（月500円）</small></span><span class="pm-go">見る →</span></a></p>')

    def race_win_line(self, race):
        wo = self.win_odds_shown(race)
        if not wo:
            return ""
        return f'<div class="win-line"><span class="sub">単勝オッズ <small class="num">{e(wo.get("at", ""))}時点</small></span><div class="wos">{self.win_chips(wo)}</div></div>'

    # ------------------------------------------------------------ 今日のオッズ一覧
    ODDS_TOP = 3
    ODDS_ROWS = 2   # 場ごとに先に見せるレース数。残りは「ほか◯R」でたたむ

    def odds_page(self):
        """今日のオッズ一覧：締切前のレースを場ごとに、3連単の人気上位3つとオッズ。表示のオッズは shown_odds と同じ順"""
        from .odds import COMBOS
        d = self.idx.get("date")
        if not d:
            return
        page = Page("odds.html")
        hm = self.now.strftime("%H:%M")
        full = {(r["jcd"], int(r["rno"])): r for r in (getattr(self, "day_races", {}) or {}).get(d, [])}
        cards, n_v, n_r, n_w = [], 0, 0, 0
        for v in sorted(self.idx.get("venues", []), key=lambda x: x["jcd"]):
            if v.get("cancelled"):
                continue
            rows = []
            for r in sorted(v.get("races", []), key=lambda x: x["rno"]):
                dl = r.get("deadline", "")
                if r.get("result") or self.finished(r) or not dl or dl <= hm:
                    continue
                href = self.race_link(page, d, v["jcd"], r["rno"])
                race = full.get((v["jcd"], r["rno"])) or {}
                o = self.shown_odds(race)
                vals = o.get("v") or []
                top = sorted(((x, c) for c, x in zip(COMBOS, vals) if isinstance(x, (int, float)) and x > 0))[:self.ODDS_TOP]
                src = f'<small class="oddsrc num">{e(o.get("at", ""))}時点</small>' if top else ""
                head = f'<td><a href="{href}#odds"><b>{r["rno"]}R</b></a><small class="num">{dl}締切</small>{src}</td>'
                if top:
                    rows.append(f'<tr>{head}' + "".join(f'<td><a href="{href}#odds">{combo(c)}<b class="num">{x:,.1f}</b></a></td>' for x, c in top)
                                + "<td></td>" * (self.ODDS_TOP - len(top)) + "</tr>")
                else:
                    rows.append(f'<tr class="pend">{head}<td colspan="{self.ODDS_TOP}" class="sub">オッズ発売前</td></tr>')
                wo = self.win_odds_shown(race)
                if wo:   # 単勝（1〜6号艇）：同じレースの下の行
                    n_w += 1
                    rows[-1] += (f'<tr class="owin"><td><small class="sub">単勝</small><small class="oddsrc num">{e(wo.get("at", ""))}</small></td>'
                                 f'<td colspan="{self.ODDS_TOP}"><div class="wos">{self.win_chips(wo)}</div></td></tr>')
            if not rows:
                continue
            n_v += 1
            n_r += len(rows)
            g = v.get("grade", "")
            gh = f' <i class="g g-{e(g)}">{e(g)}</i>' if g in self.GRADE_ORDER else ""
            thead = '<thead><tr><th>R</th><th>1番人気</th><th>2番人気</th><th>3番人気</th></tr></thead>'
            rest = rows[self.ODDS_ROWS:]
            more = (f'<details class="omore"><summary class="pill">ほか{len(rest)}R</summary><table class="rtbl otbl">{thead}<tbody>{"".join(rest)}</tbody></table></details>') if rest else ""
            cards.append(f'<section class="rcard panel" id="{SLUG[v["jcd"]]}"><h3><a href="{page.u("venue/" + SLUG[v["jcd"]] + ".html")}"><b>{e(v["name"])}</b></a>{gh} <span class="sub">{e(v.get("day", ""))}</span></h3>'
                         f'<table class="rtbl otbl">{thead}<tbody>{"".join(rows[:self.ODDS_ROWS])}</tbody></table>{more}</section>')
        upd = e((self.idx.get("updated_at") or "")[11:16])
        summary = f'本日開催 {n_v}場・締切前 {n_r}R' if cards else "締切前のレースはありません。"
        body = f"""<section style="display:grid;gap:6px"><span class="eyebrow">{jdate(d)}</span>
<h1>今日の競艇オッズ一覧</h1>
<p class="sub">{summary}　最終更新 {upd}（5分ごとに自動更新）</p>
<p class="sub">3連単は人気上位3つ、単勝は1〜6号艇。各場は次の2レース（残りは「ほか」）。AIの予想と買い目は各レースへ。</p>
<p class="rnav"><a href="{page.u("results.html")}">結果・払戻金一覧 →</a></p></section>
<div class="rgrid">{''.join(cards) or f'<p class="sub">今日のレースは締切を過ぎました。<a href="{page.u("results.html")}">払戻金一覧</a>で結果と確定オッズを見られます。</p>'}</div>
<p class="sub" style="margin:0">オッズは締切まで動きます。20歳未満の方は舟券を購入できません。</p>"""
        script = "<script>setTimeout(function(){location.reload()},300000)</script>"
        self.put("odds.html", page.render(f"今日の競艇オッズ一覧｜本日開催の全場 3連単・単勝オッズ表｜{SITE_NAME}",
                                          f"{jdate(d)}の競艇（ボートレース）本日開催の全場のオッズ一覧。締切前のレースの3連単オッズ（人気順）と単勝オッズを場ごとに。AI予想へのリンクつき。5分ごとに更新。",
                                          body, [("", "オッズ一覧")], script=script))

    # ------------------------------------------------------------ 狙い目レーサー
    def rankings(self):
        S = self.S
        out = {}
        for c in range(2, 7):
            nt = S.nc[c]
            p = nt[1] / nt[0] if nt[0] else 0
            rows = []
            for t in self.racers:
                v = self.op_of(t, c)
                if not v or v[0] < OP_MIN:
                    continue
                me = S.rc[t][c]
                kim = {k: int(me[4 + i]) for i, k in enumerate(KIM) if me[4 + i]}
                rows.append((v[3], t, v[0], v[1] / v[0], v[2] / v[0], kim))
            rows.sort(reverse=True)
            out[c] = (p, rows[:20])
        # インの逃げ率と捲られ率
        n1 = S.nc[1]
        p1 = n1[1] / n1[0]
        nat_mk = sum(v for k, v in S.nl.items() if k.endswith("-まくり")) / S.nn
        esc, mk = [], []
        for t, d in S.rc.items():
            me = d.get(1)
            if me is None or me[0] < 30 or t not in self.racers:
                continue
            op = self.op_of(t, 1)
            if op and op[0] >= OP_MIN:
                esc.append((op[3], t, op[0], op[1] / op[0], op[2] / op[0]))
            m = sum(v for k, v in S.rl[t].items() if k.endswith("-まくり")) / me[0]
            mk.append((m, t, int(me[0]), me[1] / me[0]))
        esc.sort(reverse=True)
        mk.sort(reverse=True)
        return out, (p1, esc[:20]), (nat_mk, mk[:20])

    def targets_in(self, jcd, rno):
        """そのレースの狙い目の枠番（買われすぎ注意の組み合わせは除く）"""
        return sorted(b["frame"] for _, v, r, b, c, _ in self.target_items()
                      if v["jcd"] == jcd and r["rno"] == rno and not self.caution(b, c))

    def caution(self, b, c):
        vb = (self.report.get("overperf") or {}).get("by_course", {})
        x = vb.get(str(c), {}).get("A" if str(b.get("class", "")).startswith("A") else "B")
        return bool(x) and x[1] / x[2] < 0.9

    def target_items(self):
        if getattr(self, "_targets", None) is not None:
            return self._targets
        items = []
        d = self.idx.get("date")
        for v in self.idx.get("venues", []):
            for r in v["races"]:
                race = load_json(DATA / "races" / d / f"{v['jcd']}{r['rno']:02d}.json", {})
                p = race.get("prediction") or {}
                course_of = {b["frame"]: b["course"] for b in p.get("boats", [])}
                for b in (race.get("racelist") or {}).get("boats", []):
                    c = course_of.get(b["frame"], b["frame"])
                    if c == 1 or not b.get("toban"):
                        continue
                    op = self.op_of(b["toban"], c)
                    if not op or op[0] < OP_MIN or op[3] < OP_MARK:
                        continue
                    items.append((op[3], v, r, b, c, op))
        items.sort(key=lambda x: -x[0])
        self._targets = items
        return items

    def arechu_of(self, race):
        """そのレースの荒れ注意（万舟の確率）。印をつけないときは None"""
        ar = arechu.from_race(race)
        return ar["p"] if ar else None

    PICK_ROLE = {"in": "1コース", "head": "頭"}

    def arechu_record(self):
        """厳選荒れレースの成績（台帳）。記録が無ければ None"""
        if getattr(self, "_arechu_rec", None) is None:
            from . import arechu_pick
            self._arechu_rec = arechu_pick.totals(load_json(DATA / arechu_pick.LEDGER, {}) or {})
        t = self._arechu_rec
        return t if t["races"] else None

    def arechu_record_line(self):
        t = self.arechu_record()
        if not t:
            return "記録：これから"
        return f'記録（{jdate(t["since"])}〜）：{t["races"]}R・的中{t["hits"]}・回収{pct(t["roi"])}'

    ARECHU_STATS = (("過去1年", "369R"), ("的中", "24%"), ("回収", "119%"))
    ARECHU_WARN = '20歳未満は購入不可・のめり込み注意'

    def arechu_stats(self):
        return '<div class="pick-stats">' + "".join(f'<span><small>{k}</small><b>{v}</b></span>' for k, v in self.ARECHU_STATS) + '</div>'

    def pick_reasons(self, pick):
        out = []
        for x in pick["reasons"]:
            g = f'<span class="pick-chip">総評{e(x["grade"])}</span>' if x.get("grade") else ""
            out.append(f'{bt(x["frame"])}<b>{e(x["name"])}</b><span class="pick-chip">{e(x.get("class", ""))}</span>'
                       f'<span class="pick-chip">AI {pct(x.get("p_win"))}</span>{g}')
        return '<div class="pick-why">' + "".join(out) + '</div>'

    def arechu_block(self, race, page=None):
        ar = arechu.from_race(race)
        if ar is None:
            return ""
        pr, tk, h = ar["p"], ar["tenkai"], ar["head"]
        slip = race.get("primary_slip") or {}
        pick = race.get("arechu_pick")
        warn = f'<p class="sub" style="margin:0">{self.ARECHU_WARN}</p>'
        if slip.get("source") != "arechu":
            # 厳選に当てはまらない荒れ注意：注意だけ。買い目は本線・押さえのまま（荒れ用の券は出さない）
            return (f'<section class="panel" style="display:grid;gap:6px;border-color:#E0A030"><h2>⚠ 荒れ注意 <small>万舟 約{round(pr * 100)}%</small></h2>'
                    f'<p style="margin:0">荒れたら頭は {bt(h)}。買い目は本線・押さえのまま。</p>{warn}</section>')
        # 2着ごとにまとめる：3-1-5264（頭-2着-3着の候補）
        groups = "".join(f'<li class="num">{h}-{g["second"]}-{"".join(t.split("-")[2] for t in g["tickets"])}</li>' for g in tk["groups"])
        pw = f' <span class="sub">AI {pct(ar["p_win"])}</span>' if ar.get("p_win") is not None else ""
        if pick:
            link = f'<a href="{page.u("premium.html")}">プレミアムとは →</a>' if page else ""
            title = f'<h2>⚠ PICK UP <small>検証中・万舟 約{round(pr * 100)}%</small></h2>'
            top = (f'{self.pick_reasons(pick)}'
                   f'{self.arechu_stats()}<p class="sub" style="margin:0">{e(self.arechu_record_line())}　{link}</p>')
        else:
            title = f'<h2>⚠ 荒れ注意 <small>万舟 約{round(pr * 100)}%</small></h2>'
            top = '<p class="sub" style="margin:0">以前の決め方で固定した買い目です。</p>' if ar["basis"] == "legacy" else ""
        return (f'<section class="panel" style="display:grid;gap:8px;border-color:#E0A030">{title}{top}'
                f'<p style="margin:0">頭 <b>{bt(h)}</b>{pw}　{len(ar["tickets"])}点</p>'
                f'<ul class="pick-tickets">{groups}</ul>{warn}</section>')

    def arechu_races(self):
        """今日の PICK UP（厳選荒れ）レース [(締切, 場, index のレース, pick, 終わったか)]"""
        if getattr(self, "_arechu", None) is not None:
            return self._arechu
        items, d = [], self.idx.get("date")
        for v in self.idx.get("venues", []):
            if v.get("cancelled"):
                continue
            for r in v["races"]:
                race = load_json(DATA / "races" / d / f"{v['jcd']}{r['rno']:02d}.json", {})
                pick = race.get("arechu_pick")
                if pick and (race.get("primary_slip") or {}).get("source") == "arechu":
                    items.append((r["deadline"], v, r, pick, self.finished(r)))
        items.sort(key=lambda x: x[0])
        self._arechu = items
        return items

    PICKUP_MAX = 3

    def arechu_top(self, page):
        """トップの PICK UP：締切前の厳選荒れを、締切の早い順に最大3件。1行＝頭・レース・締切だけ"""
        d = self.idx.get("date")
        up = [(dl, v, r, pick) for dl, v, r, pick, fin in self.arechu_races() if not fin]
        rows = "".join(
            f'<a class="pu-row" data-dl="{d} {dl}" href="{self.race_link(page, d, v["jcd"], r["rno"])}">'
            f'<span class="pu-head bt{pick["head"]}"><b>{pick["head"]}</b><small>頭</small></span>'
            f'<b class="pu-race">{e(v["name"])} {r["rno"]}R</b><i class="pu-dots"></i>'
            f'<span class="pu-dl num">{dl}<small>締切</small></span></a>'
            for dl, v, r, pick in up[:self.PICKUP_MAX])
        if len(up) > self.PICKUP_MAX:
            rows += f'<a class="pu-more" href="{page.u("index.html")}#held-races">ほか{len(up) - self.PICKUP_MAX}件 →</a>'
        if not rows:
            rows = '<p class="pu-none">まだなし</p>'
        return (f'<section class="pickup" data-tap="pickup"><div class="pu-band"><b>PICK UP</b></div>'
                f'<div class="pu-list">{rows}</div></section>')

    TODAY_TOP = 5

    def today_targets(self, page):
        """今日走る選手のうち、今日の枠（展示後は進入）のコースで巧者の選手。上位5人＋「ほか◯人を見る」を開くと全員"""
        d = self.idx.get("date")
        items = self.target_items()
        if not items:
            return ""

        def rows(part):
            return "".join(
                f'<tr><td><a href="{self.race_link(page, d, v["jcd"], r["rno"])}">{e(v["name"])} {r["rno"]}R</a> <span class="sub num">{r["deadline"]}</span></td>'
                f'<td>{bt(b["frame"])} <a href="{page.u("racer/" + b["toban"] + ".html")}">{e(b["name"])}</a> <span class="sub">{e(b.get("class", ""))} 勝率{b.get("nat_win") or "-"}</span></td>'
                f'<td class="r num">{c}コース</td><td class="r num">{pct(op[1] / op[0])}<span class="sub">/{op[0]}走</span></td><td class="r num sub">{pct(op[2] / op[0])}</td>'
                f'<td class="r num best">{sc:.2f}</td><td>{"<span class=sub>買われすぎ注意</span>" if self.caution(b, c) else ""}</td></tr>'
                for sc, v, r, b, c, op in part)

        def table(part):
            return (f'<div class="panel tbl-wrap" style="padding:4px 8px"><table class="t-today"><thead><tr><th>レース</th><th>選手</th><th class="r">コース</th><th class="r">実際の1着率</th><th class="r">実力どおりなら</th><th class="r">スコア</th><th></th></tr></thead><tbody>{rows(part)}</tbody></table></div>')
        top, rest = items[:self.TODAY_TOP], items[self.TODAY_TOP:]
        more = f'<details class="more today-more"><summary>ほか{len(rest)}人を見る</summary>{table(rest)}</details>' if rest else ""
        return (f'<section id="today" style="display:grid;gap:8px"><h2>今日の狙い目レーサー <small>{len(items)}人</small></h2>'
                f'{table(top)}{more}</section>')

    def targets_page(self):
        page = Page("targets.html")
        cour, (p1, esc), (nat_mk, mk) = self.rankings()
        o16 = ((self.report.get("overperf") or {}).get("overall") or {}).get("1.6") or {}
        op_note = (f'スコア{OP_MARK}以上の艇：実際の1着 {pct(o16["win"], 1)}／オッズの見立て {pct(o16["market"], 1)}／実力からの見込み {pct(o16["base"], 1)}（{o16["n"]:,}艇）。'
                   '市場もかなり織り込んでいます。') if o16.get("n") else ""
        method_date = lambda d: f'{d[:4]}/{d[4:6]}/{d[6:]}' if len(d) == 8 and d.isdigit() else '未確認'

        def rname(t):
            return f'<a href="{page.u("racer/" + t + ".html")}">{e(self.racer_name(t))}</a> <span class="sub">{e(self.racers.get(t, {}).get("class", ""))} {e(self.racers.get(t, {}).get("branch", ""))}</span>'

        vb = (self.report.get("overperf") or {}).get("by_course", {})
        secs = []
        for c, (p, rows) in cour.items():
            bars = []
            for sc, t, n, w, ex, _ in rows:
                wins = round(n*w)
                methods = self.op_methods.get(t, {}).get(str(c))
                bars.append(f'<article class="tm-row"><div class="tm-head"><div class="tm-name">{rname(t)}</div>'
                            f'<div class="tm-win"><strong>{pct(w, 1)}</strong><span>1着率 · {wins}勝／{n}走</span></div></div>'
                            f'<div class="tm-score">巧者スコア <b>{sc:.2f}</b> ／ 実力からの1着率目安 {pct(ex, 1)}</div>'
                            f'{target_methods.render(methods, n, wins)}</article>')
            tr = ''.join(bars)
            chk = ""
            if str(c) in vb:
                parts = []
                for cls, lab in (("A", "A級"), ("B", "B級")):
                    n_, w_, m_ = vb[str(c)][cls]
                    r_ = w_ / m_
                    tone = "best" if r_ >= 1.1 else ("warn" if r_ < 0.9 else "")
                    parts.append(f'{lab}：実際 {pct(w_, 1)} / オッズの見立て {pct(m_, 1)} → <b class="num {tone}">{r_:.2f}倍</b>（{n_}艇）')
                chk = f'<p class="sub">過去1年の検証（スコア{OP_MARK}以上の艇）　' + "　".join(parts) + "</p>"
            secs.append(f'<section class="panel" id="c{c}"><h2>{c}コース巧者 <small>実力のわりに{c}コースで勝てる選手・{OP_MIN}走以上</small></h2>'
                        f'{target_methods.legend()}<div class="tm-list">{tr}</div>{chk}</section>')
        esc_rows = "".join(f'<tr><td class="r num">{i + 1}</td><td>{rname(t)}</td><td class="r num">{n}</td><td class="r num">{pct(w, 1)}</td><td class="r num sub">{pct(ex, 1)}</td><td class="r num best">{sc:.2f}</td></tr>' for i, (sc, t, n, w, ex) in enumerate(esc))
        mk_rows = "".join(f'<tr><td class="r num">{i + 1}</td><td>{rname(t)}</td><td class="r num">{n}</td><td class="r num">{pct(r, 1)}</td><td class="r num sub">{pct(w, 1)}</td></tr>' for i, (r, t, n, w) in enumerate(mk))
        warn = ""
        body = f"""<section style="display:grid;gap:6px"><h1>狙い目レーサーまとめ｜実力以上にコースで勝てる選手・捲られやすいイン</h1>
<div class="panel" style="display:grid;gap:6px"><b>ただ強い選手ではなく「実力のわりに、そのコースで勝てる選手」</b>
<p style="margin:0">全国勝率・級別から見込む1着率に対して、そのコースで実際に何倍勝っているか（<b>スコア</b>）の順。1.6＝見込みより6割多く勝っている。</p>
<p class="sub" style="margin:0">{e(op_note)}</p></div>
<details class="more"><summary>集計の条件</summary><p class="tm-period">公式の競走成績（直近1年）。出走が少ない選手ほどスコアを1に寄せています。決まり手：{method_date(self.op_since)}〜{method_date(self.op_through)}、巧者スコアと同じ走だけ。「その他」は逃げ・抜き・恵まれ、不明は「未確認」。</p></details>
<p class="toc">{' '.join(f'<a href="#c{c}">{c}コース</a>' for c in range(2, 7))} <a href="#esc">逃げ</a> <a href="#mk">捲られやすいイン</a></p></section>
{self.today_targets(page)}
{''.join(secs)}
<section class="panel" id="esc"><h2>実力以上にインで逃げる選手 <small>1コース{OP_MIN}走以上・全国の1コース1着率 {pct(p1, 1)}</small></h2><div class="tbl-wrap"><table class="t-esc"><thead><tr><th class="r">#</th><th>選手</th><th class="r">1コース出走</th><th class="r">実際の1着率</th><th class="r">実力どおりなら</th><th class="r">スコア</th></tr></thead><tbody>{esc_rows}</tbody></table></div></section>
<section class="panel" id="mk"><h2>捲られやすいイン <small>1コースで他艇の捲りに負けた割合・全国 {pct(nat_mk, 1)}</small></h2><div class="tbl-wrap"><table class="t-mk"><thead><tr><th class="r">#</th><th>選手</th><th class="r">1コース出走</th><th class="r">捲られ率</th><th class="r">逃げ率</th></tr></thead><tbody>{mk_rows}</tbody></table></div>
<p class="sub">捲られやすいイン×捲りの多い3コースは、捲り勝ち率が約6倍（過去2年）。</p></section>
{warn}"""
        self.put("targets.html", page.render(f"狙い目レーサーまとめ｜コース別巧者ランキング・捲られやすいイン｜{SITE_NAME}",
                                             "ボートレースの狙い目レーサー。2〜6コースのコース巧者ランキング、インの逃げが強い選手、捲られやすいインを公式データから毎日集計。", body, [("", "狙い目レーサー")]))

    # ------------------------------------------------------------ 選手
    def recent_index(self):
        since = (self.now - timedelta(days=365)).strftime("%Y%m%d")
        rec = defaultdict(list)
        for r in load_all(since):
            w = next((y for y in r[11] if y[5] == 1), None)
            s2 = next((y for y in r[11] if y[5] == 2), None)
            for x in r[11]:
                # (日付, 場, R, 枠, コース, 着, 決まり手(自分が1着のとき), ST, 1着艇のコース, 2着艇のコース, レースの決まり手)
                rec[x[1]].append((r[0], r[1], r[2], x[0], x[2], x[5], r[3] if x[5] == 1 else "",
                                  (x[3] / 100 if x[3] is not None else None), (x[4] or ""), w[2] if w else None, s2[2] if s2 else None, r[3] or ""))
        for t in rec:
            rec[t].sort(reverse=True)
        return rec

    # ------------------------------------------------------------ 展示ST と 本番ST
    COURSE_COL = {1: "#E9EDF1", 2: "#8B97A3", 3: "#FF5A4E", 4: "#4C8DFF", 5: "#F2D231", 6: "#3DD68C"}

    def st_chart(self, pairs, course=None, ex_now=None, w=300, h=210):
        """横＝展示ST、縦＝本番ST。course を指定するとそのコースを強調"""
        X0, X1, Y0, Y1 = -0.12, 0.36, 0.0, 0.36
        L, R, T, B = 34, 8, 8, 26
        sx = lambda v: L + (min(max(v, X0), X1) - X0) / (X1 - X0) * (w - L - R)
        sy = lambda v: h - B - (min(max(v, Y0), Y1) - Y0) / (Y1 - Y0) * (h - T - B)
        g = [f'<rect x="{L}" y="{T}" width="{w - L - R}" height="{h - T - B}" fill="rgba(255,255,255,.02)" stroke="var(--line)"/>']
        for v in (0.0, 0.1, 0.2, 0.3):
            g.append(f'<line x1="{sx(v)}" y1="{T}" x2="{sx(v)}" y2="{h - B}" stroke="var(--line)" stroke-width=".6"/>'
                     f'<text x="{sx(v)}" y="{h - B + 12}" text-anchor="middle" font-size="9" fill="var(--ink2)">{v:.1f}</text>'
                     f'<line x1="{L}" y1="{sy(v)}" x2="{w - R}" y2="{sy(v)}" stroke="var(--line)" stroke-width=".6"/>'
                     f'<text x="{L - 4}" y="{sy(v) + 3}" text-anchor="end" font-size="9" fill="var(--ink2)">{v:.1f}</text>')
        g.append(f'<line x1="{sx(0)}" y1="{sy(0)}" x2="{sx(0.36)}" y2="{sy(0.36)}" stroke="#F5C542" stroke-dasharray="3 3" stroke-width="1"/>')
        for c, ex, st, _ in pairs:
            hi = course is None or c == course
            g.append(f'<circle cx="{sx(ex / 100):.1f}" cy="{sy(st / 100):.1f}" r="{3.4 if hi else 2.2}" fill="{self.COURSE_COL.get(c, "#888")}" '
                     f'fill-opacity="{0.9 if hi else 0.25}"/>')
        if ex_now is not None:
            g.append(f'<line x1="{sx(ex_now)}" y1="{T}" x2="{sx(ex_now)}" y2="{h - B}" stroke="#FF6B35" stroke-width="2"/>'
                     f'<text x="{sx(ex_now) + 4}" y="{T + 11}" font-size="10" font-weight="700" fill="#FF6B35">今回の展示</text>')
        g.append(f'<text x="{(L + w - R) / 2}" y="{h - 2}" text-anchor="middle" font-size="9.5" fill="var(--ink2)">展示のST →</text>'
                 f'<text x="10" y="{(T + h - B) / 2}" font-size="9.5" fill="var(--ink2)" transform="rotate(-90 10 {(T + h - B) / 2})" text-anchor="middle">本番のST →</text>')
        return f'<svg viewBox="0 0 {w} {h}" width="100%" style="display:block;max-width:420px" role="img" aria-label="展示STと本番STの関係">{"".join(g)}</svg>'

    @staticmethod
    def st_summary(pairs, course=None):
        ps = [p for p in pairs if course is None or p[0] == course]
        if len(ps) < 3:
            ps = pairs
        if len(ps) < 3:
            return None
        ex = [p[1] / 100 for p in ps]
        st = [p[2] / 100 for p in ps]
        n = len(ps)
        mx, my = sum(ex) / n, sum(st) / n
        vx = sum((a - mx) ** 2 for a in ex)
        vy = sum((b - my) ** 2 for b in st)
        cor = sum((a - mx) * (b - my) for a, b in zip(ex, st)) / math.sqrt(vx * vy) if vx > 0 and vy > 0 else 0.0
        sd = math.sqrt(vy / n)
        typ = "展示と本番が連動" if cor >= 0.4 and n >= 12 else "展示とはあまり連動しない"
        return {"n": n, "ex": mx, "st": my, "sd": sd, "cor": cor, "type": typ, "same_course": course is not None and len([p for p in pairs if p[0] == course]) >= 3}

    def st_pages(self):
        """各レースの「展示STと本番ST」ページ（出走6人分）"""
        pairs = fstart.load_pairs()
        d = self.idx.get("date")
        if not d:
            return
        for v in self.idx.get("venues", []):
            for r in v["races"]:
                race = load_json(DATA / "races" / d / f"{v['jcd']}{r['rno']:02d}.json", {})
                rl = (race.get("racelist") or {}).get("boats") or []
                if len(rl) != 6:
                    continue
                page = Page(f"race/{d}/{SLUG[v['jcd']]}-{r['rno']}-st.html")
                back = page.u(f"race/{d}/{SLUG[v['jcd']]}-{r['rno']}.html")
                se = {x["frame"]: x for x in (race.get("before") or {}).get("start_exhibition") or []}
                crs = {f: (se[f]["course"] if f in se else f) for f in range(1, 7)}
                cards = []
                for b in sorted(rl, key=lambda b: crs[b["frame"]]):
                    f, c = b["frame"], crs[b["frame"]]
                    ps = pairs.get(b.get("toban", ""), [])
                    sm = self.st_summary(ps, c)
                    exn = se.get(f, {}).get("st")
                    exl = ("-" if exn is None else (f'<span style="color:#FF4D4D">F{abs(exn):.2f}</span>'.replace("0.", ".") if exn < 0 else f"{exn:.2f}".replace("0.", ".")))
                    if sm:
                        where = f"{c}コース" if sm["same_course"] else "全コース"
                        info = (f'<p style="margin:4px 0">今回の展示ST <b class="num">{exl}</b> → 本番の目安 <b class="num">{sm["st"]:.2f}</b> 付近'
                                f'<span class="sub">（{where}の本番平均・ばらつき±{sm["sd"]:.2f}）</span></p>'
                                f'<p class="sub" style="margin:0">{sm["n"]}走：展示の平均 {sm["ex"]:.2f} → 本番の平均 {sm["st"]:.2f}。<b>{sm["type"]}</b>（相関 {sm["cor"]:.2f}）</p>')
                    else:
                        info = '<p class="sub">展示と本番の両方がそろったデータがまだ少ない選手です。</p>'
                    timing = (race.get("start_timing") or {}).get("boats", {}).get(str(f))
                    if timing and timing.get("course") == c and timing.get("toban") == b.get("toban"):
                        local = (f'{timing["local_mean"]:.2f}秒・{timing["local_n"]}走' if timing.get("local_mean") is not None else '当地同コースの記録なし')
                        meeting = (f'{timing["meeting_mean"]:.2f}秒・{timing["meeting_n"]}走（全コース・前日まで）' if timing.get("meeting_mean") is not None else '前日までの今節記録なし／開催期間未確認')
                        info = (f'<div class="tiles"><div class="tile"><small>本番STの目安</small><b>{timing["st"]:.2f}秒</b></div>'
                                f'<div class="tile"><small>過去のばらつき</small><b>±{timing["sd"]:.2f}秒</b></div></div>'
                                f'<dl><dt>普段の{c}コース</dt><dd>{timing["course_mean"]:.2f}秒・{timing["n"]}走</dd>'
                                f'<dt>当地の{c}コース</dt><dd>{local}</dd><dt>今節の参考</dt><dd>{meeting}</dd></dl>'
                                '<p class="sub">前日までの直近2年の本番STから算出。当地の走数が少ない場合は普段のコース平均を重視します。'
                                '今節平均は参考表示のみ。F・Lは平均から除外。進入は展示、未取得時は枠なりを仮定し、本番で変わる場合があります。ばらつきは的中保証や信頼区間ではありません。</p>'
                                + ('<p class="sub">参照走数が少ないため、目安の振れに注意してください。</p>' if timing['n'] < 12 else ''))
                    link = self.racer_link(page, b.get("toban", ""))
                    nm = f'<a href="{link}">{e(b.get("name", ""))}</a>' if link else e(b.get("name", ""))
                    cards.append(f'<section class="panel" style="display:grid;gap:6px"><h2>{bt(f)} {nm} <small>{c}コース・{e(b.get("class", ""))}</small></h2>'
                                 f'{self.st_chart(ps, c, exn)}{info}</section>')
                body = (f'<section style="display:grid;gap:6px"><span class="eyebrow">{e(v["name"])} · {jdate(d)}</span>'
                        f'<h1>{e(v["name"])} {r["rno"]}R 展示STと本番ST</h1>'
                        f'<p class="sub">点1つが1走。横が展示のスタートタイミング、縦が本番のスタートタイミング。黄色い点線より上なら「本番の方が遅い」。色はコース（今回のコースを濃く表示）、オレンジの縦線が今回の展示ST。</p>'
                        f'<p><a href="{back}">← {e(v["name"])} {r["rno"]}R の予想に戻る</a></p></section>'
                        + "".join(cards) +
                        '<section class="panel"><h2>本番STの目安の見方</h2><p>本番STの目安は、前日までの本番STの平均（当地の同じコース。走数が少ないときは普段のコース平均に寄せる）。展示STの数字は混ぜていません。</p></section>')
                self.put(page.path, page.render(f"{v['name']}{r['rno']}R 展示STと本番ST｜{SITE_NAME}",
                                                f"{jdate(d)} {v['name']}{r['rno']}Rの出走選手6人の、展示スタートと本番スタートの関係。", body,
                                                [(f"venue/{SLUG[v['jcd']]}.html", v["name"]), (f"race/{d}/{SLUG[v['jcd']]}-{r['rno']}.html", f"{r['rno']}R"), ("", "展示STと本番ST")], noindex=True))

    @staticmethod
    def course_recent(xs):
        """コースごとの最近10走（直近1年）。1コースは「逃げたときの2着のコース」も"""
        out = []
        for c in range(1, 7):
            ys = [x for x in xs if x[4] == c][:10]
            allc = [x for x in xs if x[4] == c]
            if not ys:
                continue
            def stf(x):
                if x[8] == "F":
                    return '<span style="color:#FF4D4D">F</span>'
                return f"{x[7]:.2f}".replace("0.", ".") if x[7] is not None else "-"
            rows = "".join(
                f'<tr><td class="num">{int(x[0][4:6])}/{int(x[0][6:])}</td><td>{e(VENUES.get(x[1], {}).get("name", x[1]))} {x[2]}R</td>'
                f'<td class="r num"><b>{x[5]}</b></td><td class="r num">{stf(x)}</td><td>{e(x[11])}</td>'
                f'<td class="r num">{x[9] or "-"}</td><td class="r num">{x[10] or "-"}</td></tr>' for x in ys)
            n = len(allc)
            wins = sum(1 for x in allc if x[5] == 1)
            top3 = sum(1 for x in allc if isinstance(x[5], int) and x[5] <= 3)
            sts = [x[7] for x in allc if x[7] is not None and x[8] != "F"]
            extra = ""
            if c == 1:
                sec = Counter(x[10] for x in allc if x[5] == 1 and x[10])
                if sec:
                    extra = ('<p class="sub">逃げたときの2着：' + "・".join(f"{k}コース{v}回" for k, v in sorted(sec.items())) + "</p>")
            out.append(f"""<details class="panel cr" id="c{c}"><summary><b>{c}コースのとき</b> <span class="sub">{n}走・1着{wins}・3着内{pct(top3 / n)}・平均ST {f"{sum(sts) / len(sts):.2f}" if sts else "-"}</span></summary>
{extra}<p class="sub" style="margin:0">「1着」「2着」の列は、そのレースで1着・2着になった艇のコース番号です。</p><div class="tbl-wrap"><table><thead><tr><th>日付</th><th>レース</th><th class="r">着</th><th class="r">ST</th><th>決まり手</th><th class="r">1着</th><th class="r">2着</th></tr></thead><tbody>{rows}</tbody></table></div></details>""")
        if not out:
            return ""
        return ('<section style="display:grid;gap:8px"><h2>コースごとの最近のレース <small>直近1年・各コース最新10走</small></h2>' + "".join(out) +
                '<script>(function(){var h=location.hash;var d=h&&document.querySelector("details"+h);if(d){d.open=true;d.scrollIntoView();}})()</script></section>')

    def racer_entry_sec(self, t):
        f = self.S.rf.get(t)
        if f is None or f[0] < 20:
            return ""
        inn, out = f[1] / f[0], f[2] / f[0]
        word = "前付けが多い" if inn >= 0.15 else ("枠を譲りがち" if out >= 0.25 else "ほぼ枠なり")
        return (f'<section class="panel"><h2>進入のくせ <small>{int(f[0])}走・{word}</small></h2><div class="tbl-wrap"><table><tbody>'
                f'<tr><td>枠なり</td><td class="r num">{pct(1 - inn - out, 1)}</td></tr><tr><td>枠より内へ（前付け）</td><td class="r num">{pct(inn, 1)}</td></tr>'
                f'<tr><td>枠より外へ</td><td class="r num">{pct(out, 1)}</td></tr></tbody></table></div></section>')

    def racer_venue_sec(self, t):
        rv = self.S.rv.get(t) or {}
        tot = np.zeros(4)
        for v in rv.values():
            tot += v
        if tot[0] < 30:
            return ""
        o3 = tot[1] / tot[0]
        oi = tot[3] / tot[2] if tot[2] else None
        rows = []
        for jcd, v in sorted(rv.items(), key=lambda x: -x[1][0]):
            if v[0] < 6:
                continue
            r3 = v[1] / v[0]
            tag = ""
            if v[0] >= 15 and r3 - o3 >= 0.12:
                tag = '<span class="pill lv4">得意</span>'
            elif v[0] >= 15 and o3 - r3 >= 0.12:
                tag = '<span class="pill">苦手</span>'
            ri = f"{pct(v[3] / v[2], 0)}（{int(v[2])}走）" if v[2] >= 3 else "-"
            rows.append(f'<tr><td>{e(VENUES.get(jcd, {}).get("name", jcd))} {tag}</td><td class="r num">{int(v[0])}</td>'
                        f'<td class="r num {"best" if tag and "得意" in tag else ""}">{pct(r3, 1)}</td><td class="r num">{ri}</td></tr>')
        if not rows:
            return ""
        return (f'<section class="panel"><h2>場別成績 <small>直近1年・全体の3連対率 {pct(o3, 1)}・イン1着率 {pct(oi, 0) if oi is not None else "-"}</small></h2>'
                f'<div class="tbl-wrap"><table><thead><tr><th>場</th><th class="r">出走</th><th class="r">3連対率</th><th class="r">イン1着</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                f'<p class="sub">15走以上で、全体より12ポイント以上高い場を「得意」、低い場を「苦手」にしています。予想AIにも入っています。</p></section>')

    def racer_pages(self):
        cache = getattr(self, 'build_cache', None)
        if cache:
            today = self.idx.get('date')
            programmes = []
            for venue in self.idx.get('venues', []):
                for r in venue.get('races', []):
                    race = load_json(DATA / 'races' / today / f"{venue['jcd']}{r['rno']:02d}.json", {})
                    programmes.append([venue['jcd'], r['rno'], r.get('deadline'), race.get('racelist'), venue.get('cancelled'), r.get('cancelled')])
            cache.phase(self, 'racers', [self.now.strftime('%Y%m%d'), today, SITE_URL, programmes,
                                         getattr(self, 'race_roster', {})],
                        self._racer_pages, racer=True)
        else:
            self._racer_pages()

    def _racer_pages(self):
        from .build_cache import hydrate
        hydrate(ROOT, 'scraper/database/races')
        from . import racer_database as rd
        database = rd.load(self.now.strftime("%Y%m%d"))
        from .championships import player_index
        title_roster,title_index=player_index(self.now.strftime('%Y%m%d'))
        roster = load_json(Path(__file__).parent / "racers.json", {}) or {}
        if database.get('compiled'):
            # Period labels and values must come from the same official file.
            # The prediction roster can lag a newly published next-period file.
            self.racers = {**self.racers, **database['roster']}
            for t,info in self.racers.items():
                saved=database['roster'].get(t,{})
                for key in ('historical','period'):
                    if key in saved:info[key]=saved[key]
            self.racers={**title_roster,**self.racers}
        meta = {k: database[k] for k in ("from", "through", "as_of", "races")}
        meta["roster_source"] = roster.get("source", "適用期未確認")
        today = self.today_entries()
        listing = []
        self._pairs = fstart.load_pairs()
        profiles = database.setdefault("profiles", {})
        # 同じ名前の選手が2人以上いるときは、タイトルに登録番号を足して見分ける
        same_name = Counter(self.plain_name(info["name"]) for info in self.racers.values())
        for t, info in self.racers.items():
            page = Page(f"racer/{t}.html")
            if t not in profiles:
                profiles[t] = rd.profile(database["players"].get(t, []), database["as_of"])
            profile = profiles[t]
            profile['official_finals']=title_index[t]
            tod = "".join(f'<li><a href="{page.u(f"venue/{SLUG[j]}.html")}">{e(VENUES[j]["name"])}</a> <a href="{page.u(f"race/{dd}/{SLUG[j]}-{rn}.html")}">{rn}R</a>（{f}号艇）</li>' for dd, j, rn, f in today.get(t, []))
            ps = self._pairs.get(t, [])
            sm = self.st_summary(ps)
            extras = (f'<details class="panel"><summary>展示STと本番STの比較（別集計）</summary><p class="sub">参照{sm["n"]}走。この欄は期間ボタンの対象外です。</p>{self.st_chart(ps)}</details>' if sm else '')
            extras += self.racer_neighbors(page, t, info)
            body = f'<link rel="stylesheet" href="{page.u("racer.css")}">' + rd.render(t, info, profile, meta, page, VENUES, SLUG, tod, extras)
            nm = self.plain_name(info["name"])
            c1 = ((profile.get("windows") or {}).get("365", {}).get("course") or {}).get("1") or {}
            c1n = c1.get("n") or 0
            # 1コースの出走が少ない選手は数値を出さない（0%や少数例の率を見出しにしない）
            label = f'{nm}（{t}）' if same_name[nm] > 1 else nm
            desc = (f'{label}の1コース1着率{100 * c1["places"][0] / c1n:.1f}%（直近1年・{c1n}走）、コース別・場別成績と全出走結果。'
                    if c1n >= 5 else f'{label}のコース別・場別・年別成績と全出走結果。出走数、期間、決まり手を確認できます。')
            self.put(page.path, page.render(f'{label} 1コース勝率・コース別成績｜{SITE_NAME}', desc, body,
                [("racer/index.html", "情報検索"), ("", nm)]))
            listing.append(t)
        self.fav_today(today)
        self.racer_index(listing, today)
        from .database_views import catalog_pages
        if database.get('compiled'):
            catalog_pages(self,Page,VENUES)

    def racer_neighbors(self, page, toban, info):
        """選手ページから、同じ支部・同じ養成期の選手へ（いまの名簿だけ。勝率の高い順に12人まで）"""
        if not hasattr(self, '_neighbor_groups'):
            groups = defaultdict(list)
            for t, r in self.racers.items():
                if r.get('historical') or not re.fullmatch(r'[0-9]{4}', str(t)):
                    continue
                if r.get('branch'):
                    groups['branch', r['branch']].append(t)
                if r.get('ki'):
                    groups['ki', r['ki']].append(t)
            win = lambda t: -(self.racers[t].get('win') or 0)
            self._neighbor_groups = {k: sorted(v, key=lambda t: (win(t), t)) for k, v in groups.items()}
        parts = []
        for key, label, hub in ((('branch', info.get('branch')), f"{info.get('branch', '')}支部の選手", 'database/branches.html'),
                                (('ki', info.get('ki')), f"{info.get('ki', '')}期（同期）の選手", 'database/terms.html')):
            if not key[1]:
                continue
            others = [t for t in self._neighbor_groups.get(key, []) if t != toban][:12]
            if not others:
                continue
            links = ''.join(f'<a href="{page.u(f"racer/{t}.html")}">{e(self.racers[t]["name"])}<small>{e(self.racers[t].get("class", ""))}</small></a>' for t in others)
            parts.append(f'<section class="panel racer-neighbors"><h2>{e(label)} <small>勝率の高い順・{len(others)}人</small></h2>'
                         f'<div class="racer-list">{links}</div><p class="sub"><a href="{page.u(hub)}">{"支部" if key[0] == "branch" else "養成期"}から探す →</a></p></section>')
        return ''.join(parts)

    def fav_today(self, today):
        """お気に入り選手の「今日の出走」用。登番 → [[場, R, ページ, 締切, 枠]]（ブラウザ側で読む）"""
        dl = {(v["jcd"], r["rno"]): r.get("deadline", "") for v in self.idx.get("venues", []) if not v.get('cancelled') for r in v.get("races", []) if not r.get('cancelled')}
        out = {}
        for t, xs in today.items():
            if not t:
                continue
            # Legacy path token consumed by the deployed favorite-morning function.
            out[t] = [[VENUES[j]["name"], rn, f"race/{d}/{SLUG[j]}-{rn}.html", dl[(j,rn)], f] for d, j, rn, f in sorted(xs, key=lambda x: dl.get((x[1], x[2]), "")) if (j,rn) in dl]
        self.put("fav-today.json", json.dumps({"date": self.idx.get("date", ""), "racers": out}, ensure_ascii=False, separators=(",", ":")))

    def motor_data(self):
        if not hasattr(self, "_display_motor_data"):
            from . import motor, motor_generation
            if getattr(self, "idx", {}).get("date"):
                ledger = motor_generation.read(DATA / motor_generation.FILENAME, {})
                self.motor_periods = {
                    "venues": motor_generation.boundaries(self.idx["date"], published=ledger.get("venues")),
                    "pending": ledger.get("pending", {}),
                    "meetings": ledger.get("meetings", {}),
                }
            else:
                self.motor_periods = {"venues": {}, "pending": {}, "meetings": {}}
            self._display_motor_data = motor_generation.for_display(motor.load(), self.motor_periods)
        return self._display_motor_data

    def motor_rows(self, today):
        """モーター検索用の一覧：[場コード, 号機, 出走, 2連, 3連, 展示順位, 前節の使用者, 今日の使用者]"""
        from . import motor as _motor
        data = self.motor_data()
        use = {}
        d = self.idx.get("date")
        for v in self.idx.get("venues", []):
            for r in v["races"]:
                race = load_json(DATA / "races" / d / f"{v['jcd']}{r['rno']:02d}.json", {})
                for b in (race.get("racelist") or {}).get("boats", []):
                    if b.get("motor_no") is not None:
                        use.setdefault((v["jcd"], str(b["motor_no"])), self.racer_name(b.get("toban", ""), b.get("name", "")))
        rows = []
        for jcd in sorted(data):
            for no, m in (data.get(jcd) or {}).items():
                stats = _motor.display_stats(m)
                n = stats.get("n", 0)
                if not n:
                    continue
                mt = m.get("meets") or []
                prev = self.racer_name(mt[0].get("toban", ""), "") if mt else ""
                rows.append([jcd, int(no), n, round(stats.get("top2", 0) / n, 3), round(stats.get("top3", 0) / n, 3),
                             m.get("rank") or 0, prev, use.get((jcd, str(no)), "")])
        return rows

    BRANCH_ORDER = ["群馬", "埼玉", "東京", "静岡", "愛知", "三重", "福井", "滋賀", "大阪", "兵庫", "徳島", "香川", "岡山", "広島", "山口", "福岡", "佐賀", "長崎"]

    def racer_directory(self, listing):
        """Publish every profile in a browseable, server-rendered directory."""
        numbers = sorted(listing, key=int)
        batches = [numbers[i:i + 100] for i in range(0, len(numbers), 100)]
        directory_links = []
        for n, batch in enumerate(batches, 1):
            page = Page(f'racer/list/{n}.html')
            label = f'{batch[0]}〜{batch[-1]}'
            directory_links.append(f'<a href="{page.u(page.path)}">{label}</a>')
            links = ''.join(
                f'<a href="{page.u(f"racer/{t}.html")}">{t} {e(self.racers[t]["name"])}</a>'
                for t in batch
            )
            prev_link = f'<a href="{page.u(f"racer/list/{n - 1}.html")}">← 前へ</a>' if n > 1 else ''
            next_link = f'<a href="{page.u(f"racer/list/{n + 1}.html")}">次へ →</a>' if n < len(batches) else ''
            body = (f'<link rel="stylesheet" href="{page.asset("racer.css")}">'
                    f'<section class="panel"><h1>選手一覧 <small>{label}</small></h1>'
                    f'<p class="sub">登録番号順 · 全{len(numbers):,}人</p><div class="racer-list">{links}</div>'
                    f'<nav class="rd-pagination" aria-label="選手一覧のページ">{prev_link}'
                    f'<span>{n} / {len(batches)}</span>{next_link}</nav></section>')
            self.put(page.path, page.render(f'選手一覧 {label}｜{SITE_NAME}',
                     f'登録番号{label}の選手データ一覧。各選手のコース別成績や出走履歴を確認できます。',
                     body, [('racer/index.html#racer-directory', '選手一覧'), ('', label)]))
        return ''.join(directory_links)

    @staticmethod
    def info_tiles(page):
        """情報検索の分類タイル（/racer/ と /players で同じもの）。既存ページへの道はここに全部ある"""
        tiles = [("racer/index.html", "選手をさがす", "名前・よみ・登録番号"), ("racer/index.html#motor", "モーターをさがす", "号機・使用者・2連対率"),
                 ("players-f.html", "F・休み", "F本数・未消化の休み"), ("database/season.html", "期末勝率・ボーダー", "A1・A2の参考ライン"),
                 ("players-prizes.html", "賞金ランキング", "グランプリ18位ライン"), ("players-prizes-women.html", "女子賞金", "クイーンズクライマックス"),
                 ("database/branches.html", "支部から探す", "支部ごとの選手"), ("database/terms.html", "養成期から探す", "同期の選手"),
                 ("database/championships.html", "SG・G1歴代優勝者", "公式記録集"), ("database/index.html", "データバンク", "期別・場別・記録")]
        return '<nav class="info-tiles" aria-label="情報検索の分類">' + ''.join(
            f'<a href="{page.u(h)}"><b>{t}</b><small>{n}</small></a>' for h, t, n in tiles) + '</nav>'

    def racer_index_links(self, page, rs, today):
        """検索の結果は画面の中で作るので、たどれるリンクを静的に置く（今日出走する選手・勝率上位）"""
        active = [(t, i) for t, i in rs if not i.get('historical')]
        racing = [(t, i) for t, i in active if today.get(t)]
        racing.sort(key=lambda x: (-(x[1].get('win') or 0), x[0]))
        top = sorted(active, key=lambda x: (-(x[1].get('win') or 0), x[0]))[:30]
        SHOW = 8   # スマホ1画面に収まる人数。残りは「もっと見る」
        def block(title, rows, note):
            link = lambda t, i: f'<a href="{page.u(f"racer/{t}.html")}">{e(i["name"])}<small>{e(i.get("branch", ""))} {e(i.get("class", ""))}</small></a>'
            head = ''.join(link(t, i) for t, i in rows[:SHOW])
            rest = ''.join(link(t, i) for t, i in rows[SHOW:])
            more = f'<details class="more"><summary>もっと見る（{len(rows) - SHOW}人）</summary><div class="racer-list">{rest}</div></details>' if rest else ''
            return f'<section class="panel racer-neighbors"><h2>{title} <small>{note}</small></h2><div class="racer-list">{head}</div>{more}</section>' if rows else ''
        return (block('今日出走する選手', racing[:60], f'勝率の高い順・{min(len(racing), 60)}人') +
                block('勝率の高い選手', top, '公式期別勝率・上位30人'))

    def racer_index(self, listing, today):
        page = Page("racer/index.html")
        bo = {b: i for i, b in enumerate(self.BRANCH_ORDER)}
        rs = [(t, self.racers[t]) for t in listing]
        rs.sort(key=lambda x: (bo.get(x[1].get("branch", ""), 99), x[0]))
        rj = []
        for t, info in rs:
            tod = [[j, rn, f] for d, j, rn, f in today.get(t, [])]
            rj.append([t, info["name"], info.get("kana", ""), info.get("branch", ""), info.get("ki") or 0, info.get("class", ""),
                       info.get("win") if info.get("win") is not None else -1, 1 if info.get("lady") else 0, tod, bool(info.get('historical')), info.get('period','')])
        directory = self.racer_directory(listing)
        branches = [b for b in self.BRANCH_ORDER if any(i.get("branch") == b for _, i in rs)] + sorted({i.get("branch", "") for _, i in rs} - set(self.BRANCH_ORDER) - {""})
        kis = sorted({i["ki"] for _, i in rs if i.get("ki")}, reverse=True)
        has_ki = bool(kis)
        mrows = self.motor_rows(today)
        vnames = {j: VENUES[j]["name"] for j in VENUES}
        held = sorted({x["jcd"] for x in self.idx.get("venues", []) if not x.get("cancelled")})
        opt = lambda xs: "".join(f'<option value="{e(x)}">{e(y)}</option>' for x, y in xs)
        body = f"""<link rel="stylesheet" href="../racer.css"><h1>情報検索 <small>選手・モーター検索</small></h1>
<p class="sub">名前・よみ・登録番号で選手を、号機・使用者でモーターをさがせます。☆でお気に入り（この端末に保存）。</p>
<div class="rtabs sx-tabs" role="tablist"><button type="button" class="on" data-tab="r">選手<small> {len(rs):,}人</small></button><button type="button" data-tab="m">モーター<small> 全24場</small></button><button type="button" data-tab="f">☆お気に入り<small class="fav-n"></small></button></div>
<section class="tabp sx" id="sx-r" data-tab="r">
<div class="sx-form panel">
<input type="search" id="q" placeholder="名前・よみ・登録番号" autocomplete="off" aria-label="選手をさがす">
<div class="sx-sel">
<select id="fb" aria-label="支部"><option value="">支部：すべて</option>{opt((b, b) for b in branches)}</select>
{f'<select id="fk" aria-label="期"><option value="">期：すべて</option>{opt((str(k), f"{k}期") for k in kis)}</select>' if has_ki else ''}
<select id="fc" aria-label="級別"><option value="">級：すべて</option>{opt((c, c) for c in ("A1", "A2", "B1", "B2"))}</select>
<select id="fx" aria-label="しぼりこみ"><option value="">全員（過去掲載を含む）</option><option value="a">最新期に掲載</option><option value="h">過去掲載の選手</option><option value="l">女子だけ</option><option value="t">今日出走する人</option><option value="f">☆お気に入りだけ</option></select>
<select id="fs" aria-label="並び順"><option value="b">支部順</option><option value="w">勝率が高い順</option>{'<option value="k">期が新しい順</option>' if has_ki else ''}<option value="t">登録番号順</option></select>
</div>
<p class="sub sx-n" aria-live="polite"></p>
</div>
{self.info_tiles(page)}
<div class="tbl-wrap"><table class="sx-tbl"><thead><tr><th></th><th>名前</th><th>級</th><th>支部</th>{'<th class="r">期</th>' if has_ki else ''}<th class="r">勝率</th><th>今日</th></tr></thead><tbody id="sx-rows"></tbody></table></div>
<p class="sx-more" hidden><button type="button" class="btn" id="sx-more">もっと見る</button></p>
{self.racer_index_links(page, rs, today)}
<details class="panel" id="racer-directory"><summary><h2>全選手一覧 <small>登録番号順</small></h2></summary><div class="racer-list">{directory}</div></details>
</section>
<section class="tabp sx" id="sx-m" data-tab="m" hidden>
<div class="sx-form panel">
<div class="sx-sel">
<select id="mv" aria-label="場"><option value="">全24場</option>{f'<option value="held">今日開催の場</option>' if held else ''}{opt((j, VENUES[j]["name"]) for j in sorted(VENUES))}</select>
<select id="ms" aria-label="並び順"><option value="2">2連対率が高い順</option><option value="3">3連対率が高い順</option><option value="e">展示タイムが速い順</option><option value="n">号機順</option></select>
<select id="mn" aria-label="出走数"><option value="20">20走以上</option><option value="10">10走以上</option><option value="0">すべて</option></select>
</div>
<input type="search" id="mq" placeholder="号機・選手名（前節・今日の使用者）" autocomplete="off" aria-label="モーターをさがす">
<p class="sub sx-n" aria-live="polite"></p>
</div>
<div class="tbl-wrap"><table class="sx-tbl"><thead><tr><th>場</th><th class="r">号機</th><th class="r">2連対率</th><th class="r">3連対率</th><th class="r">出走</th><th class="r">展示</th><th>前節の使用者</th><th>今日の使用者</th></tr></thead><tbody id="mx-rows"></tbody></table></div>
<p class="sub">数字はモーターが入れ替わってからの成績だけです。展示は、その場の中で展示タイムが速い順の順位。号機をタップすると前節・前々節の着順とメモ欄が開きます。</p>
</section>
<section class="tabp sx" id="sx-f" data-tab="f" hidden><div id="fav-list" class="panel"><p class="sub">☆を押した選手がここに並びます。</p></div></section>
<script id="sx-data" type="application/json">{json.dumps({"racers": rj, "motors": mrows, "venues": vnames, "slug": SLUG, "held": held, "date": self.idx.get("date", ""), "hasKi": has_ki}, ensure_ascii=False, separators=(",", ":"))}</script>
<script src="{page.asset('search.js')}" defer></script>
<p class="sub">データ：BOAT RACE公式の期別成績・競走成績・番組表。</p>"""
        self.put(page.path, page.render(f"情報検索｜ボートレーサー検索・モーター検索（支部・期・級別）｜{SITE_NAME}",
                                        f"ボートレーサー約{len(rs):,}人を名前・よみ・支部{'・期' if has_ki else ''}・級別でさがせます。全24場のモーターを2連対率で検索。お気に入り選手の今日の出走も。",
                                        body, [("", "情報検索")]))

    def today_entries(self):
        out = defaultdict(list)
        d = self.idx.get("date")
        for v in self.idx.get("venues", []):
            for r in v["races"]:
                race = load_json(DATA / "races" / d / f"{v['jcd']}{r['rno']:02d}.json", {})
                gone = absent_frames(race)          # 欠場は「今日の出走」・朝の通知に出さない
                for b in (race.get("racelist") or {}).get("boats", []):
                    if b.get("frame") in gone:
                        continue
                    out[b.get("toban")].append((d, v["jcd"], r["rno"], b["frame"]))
        return out

    # ------------------------------------------------------------ 会場
    def race_cards(self, page, d, jcd, today):
        """場ページの「本日のレース」：1Rずつ、締切・状態・6人・印・タブへのボタン"""
        out = []
        if today.get("cancelled"):
            return '<p class="sub">この日の開催は中止の記録があります。</p>' if d < self.idx.get('date', d) else '<p class="sub">本日は中止です。</p>'
        for r in today.get("races", []):
            race = next((x for x in getattr(self, 'day_races', {}).get(d, []) if x.get('jcd') == jcd and x.get('rno') == r['rno']), None)
            race = race or load_json(DATA / "races" / d / f"{jcd}{r['rno']:02d}.json", {}) or {}
            boats = (race.get("racelist") or {}).get("boats", [])
            href = self.race_link(page, d, jcd, r["rno"])
            past = d < self.idx.get('date', d)
            fin = bool(r.get('result')) if past else self.finished(r)
            if fin:
                st = f'<span class="pill hit">結果 {combo(r["result"])} {yen(r.get("payout"))}</span>' if r.get("result") else '<span class="pill">確定</span>'
            else:
                st = '<span class="sub">結果未保存</span>' if past else f'<span class="num" data-dl="{d} {r["deadline"]}">{r["deadline"]}締切</span>'
                if r.get("cancelled"):
                    st = f'<span class="pill ra-pill">{e(r["cancelled"])}</span>'
                elif r.get("sched") and not past:
                    st += f' <small class="ra-sched">予定 {e(r["sched"])}</small>'
            marks = []
            if r.get("hon"):
                marks.append('<span class="chip hm">イン優勢</span>')
            if r.get("tsuke"):
                marks.append('<span class="chip tk">厳選穴</span>')
            if (race.get("prediction") or {}).get("bets", {}).get("mode") == "attack":
                marks.append('<span class="chip iw1">攻めあり</span>')
            if fin and r.get("hit"):
                marks.append('<span class="chip hitc">的中</span>')
            def who(b):
                link = self.racer_link(page, str(b.get("toban", "")))
                return f'<a href="{link}">{e(b.get("name", ""))}</a>' if link else e(b.get("name", ""))
            names = "".join(f'<li>{bt(b["frame"])}<span>{who(b)}</span><small>{e(b.get("class", ""))}</small></li>' for b in boats) or f'<li class="sub">{"出走表未保存" if past else "出走表は締切2時間前ごろに表示"}</li>'
            nav = (f'<a href="{href}#kekka">出走・結果を見る</a>' if race.get('_archive_results_only') else
                   f'<a href="{href}#yoso">予想</a><a href="{href}#setsukan">今節</a><a href="{href}#tenji">展示</a><a href="{href}#odds">オッズ</a><a href="{href}#kekka">結果</a>')
            if d < Site.race_page_from(self):
                nav = ''   # レースのページを作らない古い日（RACE_PAGE_DAYS）。結果と6人はこのカードで見られる
            head = f'<a href="{href}"><b>{r["rno"]}R</b></a>' if nav else f'<b>{r["rno"]}R</b>'
            out.append(f'<article class="rcard2"><header>{head}<small>{e(race.get("race_name", ""))}</small></header>'
                       f'<div class="rc-st"><span class="st">{st}</span><span class="marks">{"".join(marks)}</span></div><ul class="names">{names}</ul>'
                       f'<nav class="go{" fin" if fin else ""}{" archive-result-go" if race.get("_archive_results_only") else ""}">{nav}</nav></article>')
        return "".join(out)

    def venue_pages(self):
        from .day_browser import date_picker
        for jcd, v in VENUES.items():
            page = Page(f"venue/{SLUG[jcd]}.html")
            vc, vn, vl = self.S.vc[jcd], self.S.vn[jcd], self.S.vl[jcd]
            rows = []
            for c in range(1, 7):
                a, n = vc[c], self.S.nc[c]
                if not a[0]:
                    continue
                # 決まり手は1つずつ折り返さない小さな並びに（%は列見出しに）
                kim = "".join(f'<span>{e(k)}<b class="num">{a[4 + i] / a[1] * 100:.0f}</b></span>' for i, k in enumerate(KIM) if a[1] and a[4 + i] / a[1] >= 0.05)
                rows.append(f'<tr><td>{bt(c)}<span class="vc-c">{c}コース</span></td><td class="r num"><b>{pct(a[1] / a[0], 1)}</b><small class="vc-nat">全国 {pct(n[1] / n[0], 1)}</small></td>'
                            f'<td class="r num">{pct((a[1] + a[2]) / a[0], 1)}</td><td class="r num">{pct((a[1] + a[2] + a[3]) / a[0], 1)}</td><td><span class="vc-kim">{kim}</span></td></tr>')
            mx = max(c["win"] for c in v["courses"])
            bars = "".join(f'<div><small>{c["win"]:.1f}%</small><i style="height:{c["win"] / mx * 76:.0f}px"></i>{bt(c["course"])}</div>' for c in v["courses"])
            c1 = vc[1][1] / vc[1][0] if vc[1][0] else None
            n1 = self.S.nc[1][1] / self.S.nc[1][0]
            lead = ""
            if c1:
                diff = (c1 - n1) * 100
                lead = f"{v['name']}の1コース1着率は{c1 * 100:.1f}%で、全国平均（{n1 * 100:.1f}%）より{abs(diff):.1f}ポイント{'高く、イン有利' if diff > 0 else '低く、イン受難'}の水面です。"
            loss = ""
            if vn:
                items = {"差され": vl.get("2-差し", 0), "捲られ": sum(x for k, x in vl.items() if k.endswith("-まくり")), "捲り差され": sum(x for k, x in vl.items() if k.endswith("-まくり差し"))}
                loss = "・".join(f"{k} {x / vn * 100:.1f}%" for k, x in items.items())
            today = next((x for x in self.idx.get("venues", []) if x["jcd"] == jcd), None)
            todayh = ""
            if today:
                todayh = (f'<section style="display:grid;gap:10px"><h2>{jdate(self.idx["date"])}のレース <small>{e(today.get("title", ""))}・{e(" ".join(day_parts(today.get("day", ""))[::-1]))}</small></h2>'
                          f'{self.freshness_block(page, self.idx.get("updated_at", ""))}'
                          f'<div class="rcards">{self.race_cards(page, self.idx["date"], jcd, today)}</div></section>')
            else:
                from .next_meetings import upcoming, render
                event = upcoming(self.next_meetings, jcd, self.idx.get('date') or self.now.strftime('%Y%m%d'))
                todayh = render(page, event, self.next_meetings.get('win_source', ''))
            links = [f'<a class="pill" href="{page.u("venue/" + SLUG[jcd] + "-motor.html")}">{e(v["name"])}のモーター一覧</a>']
            if today and not today.get("cancelled"):
                links += [f'<a class="pill" href="{page.u("odds.html")}#{SLUG[jcd]}">今日のオッズ</a>', f'<a class="pill" href="{page.u("results.html")}#{SLUG[jcd]}">今日の結果・払戻金</a>']
            if self.databank_ready():   # データバンクの場別集計（database_views が作る）。トップから2回で届くように
                links.append(f'<a class="pill" href="{page.u(f"database/venue-{jcd}.html")}">{e(v["name"])}の過去データ</a>')
            body = f"""<h1>{e(v['name'])}競艇場 <small>今日の予想・結果</small></h1>
<nav class="home-pills" aria-label="{e(v['name'])}のページ">{''.join(links)}</nav>
{self.status_alert_block(page, jcd)}
{date_picker(page, self.idx.get('date') or self.now.strftime('%Y%m%d'), self.idx.get('date') or self.now.strftime('%Y%m%d'), jcd)}
{todayh}
<h2 style="margin-top:8px">{e(v['name'])}競艇場の水面の特徴とコース別1着率</h2>
<p>{e(lead)}{e(v.get('note', ''))}</p>
<p class="sub vc-meta"><span>水質：{e(v.get('water', ''))}・干満差：{'あり' if v.get('tide') else 'なし'}</span><a class="pill-link pill-link-sm" href="{page.u('venue/' + SLUG[jcd] + '-motor.html')}">モーター一覧</a></p>
<section class="panel"><h2>コース別1着率 <small>公式・{e((load_json(Path(__file__).parent / 'venues.json', {}) or {}).get('period', ''))}</small></h2><div class="courses">{bars}</div></section>
<section class="panel"><h2>コース別成績と決まり手 <small>直近1年・{int(vn):,}レース</small></h2><div class="tbl-wrap"><table class="t-vc"><thead><tr><th>コース</th><th class="r">1着率</th><th class="r">2連対率</th><th class="r">3連対率</th><th>決まり手（%）</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
{f'<p class="sub">1コースの負け方（全レースに対する割合）：{e(loss)}</p>' if loss else ''}</section>
{self.venue_extra(jcd)}"""
            vdesc = (f"{v['name']}競艇場（ボートレース{v['name']}）の1コース1着率{c1 * 100:.1f}%（直近1年）、コース別成績・決まり手と今日の全レースの予想・オッズ・結果。"
                     if c1 else f"{v['name']}競艇場（ボートレース{v['name']}）のコース別成績・決まり手と今日の全レースの予想・オッズ・結果。")
            self.put(page.path, page.render(f"{v['name']}競艇場 1コース勝率・モーター・今日の予想｜{SITE_NAME}",
                                            vdesc, body, [("", v["name"])], script=f'<script src="{page.asset("day-browser.js")}" defer></script>'))

    def motor_pages(self):
        data = self.motor_data()
        for jcd, v in VENUES.items():
            try:
                self._motor_page(jcd, v, data)
            except Exception as ex:   # モーター一覧で失敗しても、ほかのページの生成は止めない
                print("motor page skip", jcd, ex)
        try:
            self._motor_index(data)
        except Exception as ex:
            print("motor index skip", ex)

    def _motor_index(self, data):
        from .motor import display_stats
        from . import motor_generation
        page = Page("motor.html")
        held = {x["jcd"] for x in self.idx.get("venues", []) if not x.get("cancelled")}
        cards = []
        leaders = []   # 場ごとの最高（20走以上の号機）。冒頭に全場の上位3つを出す
        for jcd in sorted(VENUES):
            ms = data.get(jcd) or {}
            period = getattr(self, "motor_periods", {}).get("venues", {}).get(jcd, {})
            since = period.get("date") or next((m.get("since") for m in ms.values() if m.get("since")), "")
            best = max(((no, st['top2'] / st['n']) for no, m in ms.items() if (st := display_stats(m)).get('n', 0) >= 20 and 'top2' in st), key=lambda x: x[1], default=None)
            confirmed = period.get("source") == "official_confirmed" or any(
                m.get("history_boundary_source") == "official_confirmed" for m in ms.values())
            pending = jcd in getattr(self, "motor_periods", {}).get("pending", {})
            sub = (f"{int(since[4:6])}/{int(since[6:])}使用開始{'確認済' if confirmed else '推定'}" if since else "集計中")
            n = motor_generation.meeting_no(getattr(self, "motor_periods", {}), jcd, self.idx.get("date"))
            if (pending or not ms) and n:
                sub = f"🚧 新モーター{n}節目・集計中"
            elif pending:
                sub = "切り替え確認中"
            # 最高表示（20走以上の号機）が出ない場は空白にせず理由を出す。閾値は変えない。
            if best and not pending:
                leaders.append((best[1], jcd, best[0]))
            if best:
                top = f'<span class="sub">最高 {e(best[0])}号機 {best[1] * 100:.0f}%</span>'
            elif n:
                top = f'<span class="sub" title="新モーター{n}節目。最高の表示は20走以上の号機から">🚧集計中・{n}節目</span>'
            elif ms:
                top = '<span class="sub">20走以上の号機なし</span>'
            else:
                top = '<span class="sub">データなし</span>'
            cards.append(f'<a class="vt on{"" if jcd in held else " off"}" href="{page.u("venue/" + SLUG[jcd] + "-motor.html")}"><b>{e(VENUES[jcd]["name"])}</b>'
                         f'<span>{"本日開催" if jcd in held else "&nbsp;"}</span><span class="st" style="font-size:12px">{sub}</span>{top}</a>')
        top3 = sorted(leaders, reverse=True)[:3]
        lead = '・'.join(f'{VENUES[j]["name"]} {no}号機 {r * 100:.0f}%' for r, j, no in top3)
        body = f"""<h1>競艇モーター 2連対率 全24場一覧</h1>
{f'<p>2連対率の上位：<b>{e(lead)}</b>（20走以上の号機）</p>' if lead else ''}
<p class="sub">場を選ぶと、各モーターの2連対率・3連対率と使用履歴が見られます。交換日は、公式で確認できた場以外は推定です。</p>
<div class="vtiles">{''.join(cards)}</div>"""
        self.put(page.path, page.render(f"競艇モーター相場 2連対率 全24場一覧｜{SITE_NAME}",
                                        (f"全24場のモーター相場。2連対率の上位は{lead}（20走以上）。" if lead else "全24場のモーター相場を場ごとに一覧。")
                                        + "場ごとの2連対率・3連対率と、全使用者・着順。", body, [("", "モーター一覧")]))

    def _motor_page(self, jcd, v, data):
        from .motor import display_stats
        from .motor_finals import for_site
        finals = for_site(self, ROOT, DATA, data)
        if True:
            page = Page(f"venue/{SLUG[jcd]}-motor.html")
            ms = data.get(jcd) or {}
            period = getattr(self, "motor_periods", {}).get("venues", {}).get(jcd, {})
            since = period.get("date") or next((m.get("since") for m in ms.values() if m.get("since")), "")

            def rate(m, k):
                m = display_stats(m)
                return m[k] / m["n"] if m.get("n") and k in m else None

            def meet(x, label):
                if not x:
                    return ""
                t = x.get("toban", "")
                nm = self.racer_name(t, t)
                link = self.racer_link(page, t)
                who = f'<a href="{link}">{e(nm)}</a>' if link else e(nm)
                res = " ".join(f'<b class="r{r}">{r}</b>' if isinstance(r, int) and r <= 3 else f"<span>{e(str(r))}</span>" for r in x.get("res", []))
                return (f'<div class="mt-meet"><span class="sub">{label} {int(x["from"][4:6])}/{int(x["from"][6:])}〜{int(x["to"][4:6])}/{int(x["to"][6:])}</span>'
                        f'<div>{who} <span class="sub">{e(self.racers.get(t, {}).get("class", ""))}</span></div><div class="mt-res">{res}</div></div>')

            def award_badge(award):
                if not award:
                    return ''
                label = '<span aria-hidden="true">★</span> 優勝' if award == 'champion' else '優出'
                return f'<span class="mt-award mt-award--{award}">{label}</span>'

            def full_history(m, motor_no):
                periods = m.get("history")
                if periods is None:
                    mt = m.get("meets") or []
                    return '<p class="sub">全使用履歴を更新中です。以下は保存済みの直近使用記録です。</p>' + ''.join(meet(x, "使用記録") for x in mt)
                def date(s):
                    return f'{s[:4]}/{s[4:6]}/{s[6:]}'
                boundary = m.get("history_boundary")
                if m.get("history_boundary_source") == "official_confirmed":
                    intro = f'現モーター使用開始 {date(boundary)}（<a href="{e(m["history_boundary_url"])}" target="_blank" rel="noopener">公式確認済み</a>）'
                else:
                    intro = (f'交換推定日 {date(boundary)}（公式未照合）' if boundary else '交換日不明：初卸からの網羅性は未確認')
                parts = [f'<div class="mt-history-head"><b>全使用履歴 <span class="num">{len(periods)}</span>件</b>'
                         f'<span class="sub">{m.get("history_n", 0)}記録・{date(m["history_as_of"])}の記録まで</span></div>',
                         f'<p class="sub mt-history-note">{intro}<br>この号機の初回保存 {date(m["history_first"])} ／ 最終使用記録 {date(m["history_last"])}</p>']
                if m.get("history_unknown_motor"):
                    parts.append(f'<p class="sub">同場・集計期間内に号機不明の記録が{m["history_unknown_motor"]}走あります。履歴が欠ける可能性があります。</p>')
                for i, x in enumerate(periods):
                    t = x['toban']
                    rows = x['races']
                    top2 = sum(r['place'] in (1, 2) for r in rows)
                    period_award = finals.period_award(jcd, motor_no, rows)
                    finishes = []
                    for r in rows:
                        award = finals.award(jcd, motor_no, r)
                        tag = '<span class="mt-result-award">優勝</span>' if award == 'champion' else '<span class="mt-result-award">優出</span>' if award else ''
                        label = '・優勝戦' if award else ''
                        finishes.append(f'<a class="mt-finish place-{e(str(r["place"]))}{" mt-" + award if award else ""}" href="https://www.boatrace.jp/owpc/pc/race/raceresult?hd={r["date"]}&amp;jcd={jcd}&amp;rno={r["rno"]}" '
                                        f'target="_blank" rel="noopener" title="{date(r["date"])} {r["rno"]}R{label}・公式結果">'
                                        f'<small>{r["date"][4:6]}/{r["date"][6:]} {r["rno"]}R</small><b>{e(str(r["place"]))}<small>{"着" if isinstance(r["place"], int) else ""}</small></b>{tag}</a>')
                    res = ''.join(finishes)
                    parts.append(f'<details class="mt-period{" mt-" + period_award if period_award else ""}"{" open" if i == 0 else ""}><summary>'
                                 f'<span class="mt-period-date"><span>{date(x["from"])}〜{date(x["to"])}</span>{award_badge(period_award)}</span>'
                                 f'<b>{e(self.racer_name(t, "登録" + t))}</b>'
                                 f'<span class="mt-period-stat">{len(rows)}記録 <span>2着以内 {top2}回</span></span>'
                                 f'</summary><div class="mt-period-body"><a href="{self.racer_link(page, t) or "#"}">選手データ →</a>'
                                 f'<div class="mt-finishes">{res}</div></div></details>')
                return ''.join(parts)

            cards = []
            for no, m in sorted(ms.items(), key=lambda kv: -(rate(kv[1], "top2") or 0)):
                r2, r3 = rate(m, "top2"), rate(m, "top3")
                nf, nw = finals.counts(jcd, no, m['history']) if 'history' in m else (None, None)
                sort_values = {'top2': r2, 'top3': r3, 'finals': nf, 'wins': nw, 'starts': display_stats(m).get('n'), 'number': int(no)}
                sort_attrs = ' '.join(f'data-{k}="{value if value is not None else ""}"' for k, value in sort_values.items())
                award_counts = f'優出 <b class="num">{nf if nf is not None else "—"}</b>回 <span>／</span> 優勝 <b class="num">{nw if nw is not None else "—"}</b>回'
                exs = f'展示 {m["rank"]}位/{m["of"]}' if m.get("rank") else ""
                cards.append(f'<details class="mt" id="m{e(no)}" {sort_attrs}><summary><b class="mt-no num">{e(no)}<small>号機</small></b>'
                             f'<span class="mt-v"><small>2連対率</small><b class="num {"best" if r2 is not None and r2 >= 0.40 else ""}">{pct(r2, 1)}</b></span>'
                             f'<span class="mt-v"><small>3連対率</small><b class="num">{pct(r3, 1)}</b></span>'
                             f'<span class="mt-v"><small>出走</small><b class="num">{display_stats(m).get("n", 0)}</b></span><span class="sub mt-ex">{exs}</span><span class="nb-mark-m" data-mkey="{jcd}-{e(no)}"></span>'
                             f'<span class="mt-award-count sub">{award_counts}</span></summary>'
                             f'<div class="mt-body">{full_history(m, no)}'
                             f'<div class="nb-slot" data-kind="motor" data-key="{jcd}-{e(no)}" data-label="{e(v["name"])} {e(no)}号機のメモ" data-extra=\'{{"venue": "{e(v["name"])}", "jcd": "{jcd}", "no": {int(no)}}}\'></div></div></details>')
            sh = f"{int(since[:4])}/{int(since[4:6])}/{int(since[6:])}" if since else ""
            official = period.get("source") == "official_confirmed" or any(
                m.get("history_boundary_source") == "official_confirmed" for m in ms.values())
            boundary_note = (f'現モーターの使用開始は{sh}（公式確認済み）。' if official else
                             f'交換推定日は{sh}（番組表から推定。公式の初卸日は未確認）。' if sh else '交換日は未確認です。')
            if jcd in getattr(self, "motor_periods", {}).get("pending", {}):
                boundary_note = "新モーターへの切り替えを確認中です。"
            empty = "新モーターの使用履歴を集計中です。" if period else "モーターのデータを集めているところです。"
            # 切り替え後まもない場は、号機一覧の上に🚧の1行（判定はレースページと同じ collecting_note）
            wip = self.motor_wip_banner(jcd)
            empty_html = '<p class="empty">号機ごとの記録はまだありません。</p>' if wip else f'<p class="empty">{empty}</p>'
            body = f"""<h1>{e(v['name'])}のモーター一覧（2連対率順）</h1>
{wip}
<p class="sub">号機をタップすると使用履歴が開きます（新しい順。同じ使用者の記録が2日以内で続く期間を1つにまとめたもので、公式の節区分ではありません）。{boundary_note}</p>
<p class="sub mt-award-legend">{award_badge('finalist')} 優勝戦出走　{award_badge('champion')} 優勝戦1着</p>
<div class="mt-sort"><label for="motor-sort">並び順</label><select id="motor-sort"><option value="top2">2連対率が高い順</option><option value="top3">3連対率が高い順</option><option value="finals">優出が多い順</option><option value="wins">優勝が多い順</option><option value="starts">出走が多い順</option><option value="number">号機順</option></select><span class="sub" id="motor-sort-status" role="status" aria-live="polite"></span></div>
<p class="sub mt-count-note">優出回数には優勝も含みます。</p>
<div class="mt-list">{''.join(cards) or empty_html}</div>
<p class="sub">データ：BOAT RACE公式の競走成績・番組表から独自集計（出走回数・連対率は S0・L0・K0 を除く）。展示の順位は、展示タイムが6艇平均より速い順。<a href="{page.u('venue/' + SLUG[jcd] + '.html')}">{e(v['name'])}の水面の特徴 →</a></p>"""
            # 最高の号機は全場一覧と同じ基準（20走以上）。新モーターの集計中（🚧）は数値を出さない
            best = None if wip else max(((no, st['top2'] / st['n']) for no, m in ms.items() if (st := display_stats(m)).get('n', 0) >= 20 and 'top2' in st), key=lambda x: x[1], default=None)
            mdesc = (f"{v['name']}競艇場のモーターを2連対率順に一覧。最高は{best[0]}号機 {best[1] * 100:.1f}%。前節の使用者・着順・展示タイム順位も確認できます。" if best else
                     f"{v['name']}競艇場のモーター一覧。新モーターの成績は集計中です。前節の使用者・着順・展示タイム順位も確認できます。" if wip else
                     f"{v['name']}競艇場のモーターを2連対率順に一覧。前節の使用者・着順・展示タイム順位も確認できます。")
            self.put(page.path, page.render(f"{v['name']} モーター 2連対率一覧｜{v['name']}競艇場｜{SITE_NAME}", mdesc, body,
                                            [("motor.html", "モーター一覧"), (f"venue/{SLUG[jcd]}.html", f"{v['name']}競艇場"), ("", "2連対率一覧")], script=f'<script src="{page.asset("motor.js")}" defer></script>'))

    def venue_extra(self, jcd):
        out = []
        vs = self.S.vst.get(jcd) or {}
        if vs:
            rows = "".join(f'<tr><td>{bt(c)} {c}コース</td><td class="r num">{(vs[c][0] / vs[c][1]):.2f}</td><td class="r num">{int(vs[c][2])}</td></tr>'
                           for c in range(1, 7) if c in vs and vs[c][1] > 0)
            out.append(f'<section class="panel"><h2>コース別の平均STとフライング <small>直近1年</small></h2><div class="tbl-wrap"><table><thead><tr><th>コース</th><th class="r">平均ST</th><th class="r">F数</th></tr></thead><tbody>{rows}</tbody></table></div></section>')
        vm = self.S.vm.get(jcd) or {}
        if sum(v[0] for v in vm.values()) >= 300:
            mx = max((v[1] / v[0] for v in vm.values() if v[0] >= 30), default=1)
            cells = "".join(f'<div><small>{v[1] / v[0] * 100:.0f}%</small><i style="height:{v[1] / v[0] / mx * 76:.0f}px"></i><span class="sub">{m}</span></div>'
                            for m, v in sorted(vm.items()) if v[0] >= 30)
            out.append(f'<section class="panel"><h2>月別のイン1着率 <small>直近1年・季節の傾向</small></h2><div class="courses months">{cells}</div></section>')
        rows = []
        n_in = self.S.vc[jcd][1]
        base = n_in[1] / n_in[0] if n_in[0] else None
        for k, v in sorted(self.S.vw.items(), key=lambda x: -x[1][0]):
            j, d = k.split("|", 1)
            if j != jcd or v[0] < 25 or base is None:
                continue
            r = v[1] / v[0]
            mark = "best" if r - base >= 0.05 else ""
            rows.append(f'<tr><td>{e(d)}</td><td class="r num">{int(v[0])}</td><td class="r num {mark}">{pct(r, 1)}</td><td class="r num sub">{"+" if r >= base else ""}{(r - base) * 100:.1f}</td></tr>')
        if rows:
            out.append(f'<section class="panel"><h2>風向き別のイン1着率 <small>風4m以上・この場の平均 {pct(base, 1)}</small></h2><div class="tbl-wrap"><table><thead><tr><th>風向き</th><th class="r">レース</th><th class="r">イン1着率</th><th class="r">差</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                       '<p class="sub">風向きは競走成績の方角（北東など）です。予想AIにも入っています。</p></section>')
        return "\n".join(out)

    # ------------------------------------------------------------ ツール・解説・JSページ
    GRADE_ORDER = ("SG", "PG1", "G1", "G2", "G3")

    def graded(self):
        return sorted((v for v in self.idx.get("venues", []) if v.get("grade") in self.GRADE_ORDER and not v.get("cancelled")),
                      key=lambda v: self.GRADE_ORDER.index(v["grade"]))

    def buff_all_today(self):
        """今日の金・銀バフ：[(締切, 場, レース, 艇, バフ, 金/銀)]。締切順"""
        if getattr(self, "_ball", None) is not None:
            return self._ball
        out, d = [], self.idx.get("date")
        for v in self.idx.get("venues", []):
            for r in v.get("races", []):
                race = load_json(DATA / "races" / d / f"{v['jcd']}{r['rno']:02d}.json", {}) or {}
                gone = absent_frames(race)
                for b in (race.get("prediction") or {}).get("boats", []):
                    if b["frame"] in gone or b.get("absent"):
                        continue
                    bf = [x for x in buffs(b.get("parts")) if x[1] > 0]
                    tr = buff_tier(bf, b.get("course"), b.get("class"))
                    if tr:
                        out.append((r.get("deadline", ""), v, r, {**b, "name": b.get("name", "")}, bf, tr))
        out.sort(key=lambda x: x[0])
        self._ball = out
        return out

    def buff_all_block(self, page):
        d = self.idx.get("date")
        items = [x for x in self.buff_all_today() if not x[2].get("result")]
        items.sort(key=lambda x: (x[5] != "gold", x[0]))
        if not items:
            return ""
        li = "".join(f'<a class="cfc bfc tier-{tr}" data-dl="{d} {dl}" href="{self.race_link(page, d, v["jcd"], r["rno"])}"><div class="row"><strong>{e(v["name"])} {r["rno"]}R</strong><span class="num">{dl}締切</span></div>'
                     f'<div class="row"><span>{bt(b["frame"])} {e(b["name"].split(" ")[0])} <span class="tier-tag">{"金バフ" if tr == "gold" else "銀バフ"}</span></span><span class="num">1着 {b["p_win"] * 100:.0f}%</span></div><div style="display:flex;flex-wrap:wrap;gap:4px">{self.buff_chips(bf)}</div></a>'
                     for dl, v, r, b, bf, tr in items)
        return (f'<section style="display:grid;gap:10px"><h2>今日の金・銀バフ</h2>'
                f'<div class="strip">{li}</div></section>')

    def grade_banner(self, page):
        vs = self.graded()
        if not vs:
            return ""
        items = "".join(
            f'<a class="grade-brief-row" href="{page.u("grade.html")}#grade-{e(v["jcd"])}">'
            f'<img src="{page.u("img/grades/"+v["grade"].lower()+".png")}" width="32" height="32" alt="{e(v["grade"])}">'
            f'<span class="grade-brief-title" title="{e(v.get("title") or "重賞レース")}">{e(v.get("title") or "重賞レース")}</span>'
            f'<span class="grade-brief-venue">{e(v["name"])}</span></a>' for v in vs)
        return f'<section class="grade-brief" data-tap="grade" aria-label="今日の重賞">{items}</section>'

    def grade_page(self):
        """今日の重賞の結果と確定オッズをコンパクトに表示する。"""
        page = Page("grade.html")
        d = self.idx.get("date", self.now.strftime("%Y%m%d"))
        vs = self.graded()
        secs = []
        for v in vs:
            rows = []
            for r in v["races"]:
                href = self.race_link(page, d, v["jcd"], r["rno"])
                res = combo(r['result']) if r.get('result') else '<span class="sub">未確定</span>'
                payout = r.get('payout')
                odds = f'{payout / 100:,.1f}倍' if r.get('result') and payout else '—'
                rows.append(f'<tr><td><a href="{href}"><b>{r["rno"]}R</b></a><br><small class="sub num">{e(r.get("deadline", ""))}</small></td>'
                            f'<td><a href="{href}#kekka">{res}</a></td><td class="r num">{odds}</td></tr>')
            secs.append(f'<section class="panel grade-results" id="grade-{e(v["jcd"])}" style="display:grid;gap:8px"><h2><i class="g g-{e(v["grade"])}">{e(v["grade"])}</i> {e(v["name"])} <small>{e(v.get("title", ""))}・{e(v.get("day", ""))}</small></h2>'
                        f'<table class="grade-results-table"><thead><tr><th>R</th><th>結果</th><th class="r">確定オッズ</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
                        f'<p style="margin:0"><a href="{page.u("venue/" + SLUG[v["jcd"]] + ".html")}">{e(v["name"])}の水面の特徴とコース別成績 →</a></p></section>')
        names = "・".join(dict.fromkeys(v["grade"] for v in vs))
        head = f"今日の{names} 結果" if vs else "今日の重賞 結果"
        body = (f'<h1>{e(head)} <small class="sub" style="font-size:14px">{jdate(d)}</small></h1>'
                f'<p class="sub">重賞の3連単結果と確定オッズ。レース番号から出走表・展示・オッズへ。</p>'
                + ("".join(secs) or '<section class="panel"><p style="margin:0">今日は重賞の開催がありません。<a href="index.html">全場の予想はこちら →</a></p></section>')
                + '<p class="sub">予想は的中を保証するものではありません。20歳未満の方は舟券を購入できません。</p>')
        title = (f"{head}（{jdate(d)}）{vs[0]['name']} {vs[0].get('title', '')[:20]}｜{SITE_NAME}" if vs else f"今日の重賞（SG・G1）競艇予想｜{SITE_NAME}")
        desc = (f"{jdate(d)}のボートレース重賞（{names}）の結果。" + "・".join(f"{v['name']}「{v.get('title', '')[:24]}」" for v in vs[:3]) + "の3連単結果と確定オッズ。") if vs else "ボートレースの重賞結果と確定オッズ。"
        self.put(page.path, page.render(title, desc, body, [("", "重賞の結果")]))

    def share_card(self, title, text, note=""):
        return (f'<section class="panel share" style="display:grid;gap:8px"><h2>{e(title)} <small>{share.weight(text)}/280</small></h2>'
                + (f'<p class="sub" style="margin:0">{e(note)}</p>' if note else "")
                + f'<textarea readonly rows="{text.count(chr(10)) + 2}">{e(text)}</textarea>'
                f'<div style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="btn" data-copy>コピー</button>'
                f'<a class="btn" href="{e(share.intent(text))}" target="_blank" rel="noopener">Xで投稿</a></div></section>')

    def share_page(self):
        """X に貼る文（コピー用・検索には出さない）。5分ごとに作り直すので、いつ開いても今の内容"""
        page = Page("share.html")
        d = self.idx.get("date", self.now.strftime("%Y%m%d"))
        venues = self.idx.get("venues", [])
        cards = [self.share_card("今日の注目（朝に）", share.morning(d, venues, SITE_URL + "/"),
                                 "AIの見込みが高い順に、まだ締切前のレース。")]
        tg = [(v["name"], r["rno"], r["deadline"], c, b.get("name", ""), b.get("class", ""))
              for _, v, r, b, c, _ in self.target_items() if not r.get("result")]
        if tg:
            cards.append(self.share_card("狙い目レーサー", share.targets(d, tg, f"{SITE_URL}/targets")))
        conf = sorted(((r["deadline"], v, r) for v in venues for r in v.get("races", [])
                       if (r.get("reco") or {}).get("verdict") == "自信あり" and not r.get("result")), key=lambda x: x[0])
        for _, v, r in conf[:3]:
            rc = r["reco"]
            cards.append(self.share_card(f"自信あり {v['name']}{r['rno']}R（締切{r['deadline']}）",
                                         share.confident(v["name"], r["rno"], r["deadline"], rc["n"], float(rc["comp"]), f"{SITE_URL}/race/{d}/{SLUG[v['jcd']]}-{r['rno']}"),
                                         "レースのリンクを貼ると、本線と1着の本命が入った画像が出ます。"))
        ba = [x for x in self.buff_all_today() if not x[2].get("result") and x[5] == "gold"]
        if ba:
            cards.append(self.share_card("金バフ", share.buff_all([(v["name"], r["rno"], dl, b["frame"], b["course"], [k for k, _ in bf]) for dl, v, r, b, bf, _ in ba], SITE_URL + "/"),
                                         "▲▲モーターと▲展示がそろった艇。締切前のものだけ。"))
        hist = load_json(DATA / "history.json", {}) or {}
        if hist.get(d, {}).get("races"):
            cards.append(self.share_card("今日の結果（夜に）", share.day_result(d, hist[d], f"{SITE_URL}/stats"), "ここまでに終わったレースの集計です。"))
        wk = share.weeks(hist, d, 1)
        if wk:
            cards.append(self.share_card("先週の成績（月曜に）", share.week_text(*wk[0], f"{SITE_URL}/weekly")))
        body = (f'<h1>Xに貼る文</h1><p class="sub">いまの予想から作った投稿文です（5分ごとに更新）。「コピー」か「Xで投稿」を押してください。'
                f'このページは検索には出しません。</p>{"".join(cards)}'
                '<script>document.querySelectorAll("[data-copy]").forEach(function(b){b.onclick=function(){var t=b.closest("section").querySelector("textarea");'
                't.select();try{navigator.clipboard.writeText(t.value)}catch(x){document.execCommand("copy")}b.textContent="コピーしました";setTimeout(function(){b.textContent="コピー"},1500)}})</script>')
        self.put(page.path, page.render(f"Xに貼る文｜{SITE_NAME}", "投稿用の文。", body, [("", "Xに貼る文")], noindex=True))

    def weekly_page(self):
        """週ごとの成績（外れも含めて）。月〜日で区切る"""
        page = Page("weekly.html")
        hist = load_json(DATA / "history.json", {}) or {}
        d = self.idx.get("date", self.now.strftime("%Y%m%d"))
        ws = share.weeks(hist, d, 4)

        def roi(a, b):
            return f'<b class="{"up" if b and a >= b else "down"}">{share.pct(a, b, 1)}</b>' if b else "-"
        secs = []
        for s_, e_, w in ws:
            head = f"{int(s_[4:6])}/{int(s_[6:])}〜{int(e_[4:6])}/{int(e_[6:])}"
            rows = "".join(f'<tr><td>{lab}</td><td class="r num">{w[k + "races"]:,}</td><td class="r num">{w[k + "hits"]:,}<br><small class="sub">{share.pct(w[k + "hits"], w[k + "races"])}</small></td><td class="r num">{roi(w[k + "return"], w[k + "invest"])}</td></tr>'
                           for lab, k in (("本線・押さえ", ""), ("自信あり", "rc_"), ("イン軸3点", "h_")) if w[k + "races"])
            best = "".join(f'<li><a href="{page.u(f"race/{b["date"]}/{SLUG[b["jcd"]]}-{b["rno"]}.html")}">{jdate(b["date"])} {e(b["venue"])}{b["rno"]}R</a> {combo(b["combo"])} <b class="num">{yen(b["payout"])}</b></li>'
                           if b.get("jcd") in SLUG and b["date"] >= self.race_page_from() else
                           f'<li>{jdate(b["date"])} {e(b["venue"])}{b["rno"]}R {combo(b["combo"])} <b class="num">{yen(b["payout"])}</b></li>' for b in w["best"][:3])
            secs.append(f'<section class="panel" style="display:grid;gap:8px"><h2>{head} <small>{w["days"]}日分</small></h2>'
                        f'<div class="tbl-wrap"><table><thead><tr><th></th><th class="r">レース</th><th class="r">的中</th><th class="r">回収率</th></tr></thead><tbody>{rows}</tbody></table></div>'
                        + (f'<h3 style="margin:4px 0 0">的中した高配当</h3><ul class="comments">{best}</ul>' if best else "") + "</section>")
        body = (f'<h1>週ごとの成績</h1><p>艇ろぐの予想を、締切前に出した買い目どおり各100円で買った場合の成績です。<b>外れた週もそのまま載せています。</b>'
                f'回収率が100%を下回る週も多く、的中や利益を約束するものではありません。</p>'
                + ("".join(secs) or '<section class="panel"><p class="sub" style="margin:0">まだ1週間分のデータがありません。</p></section>')
                + f'<p class="sub">日ごとの成績は<a href="{page.u("stats.html")}">的中実績</a>、結果は<a href="{page.u("results.html")}">払戻金一覧</a>。20歳未満の方は舟券を購入できません。</p>')
        self.put(page.path, page.render(f"週ごとの成績（的中率・回収率）｜{SITE_NAME}", "艇ろぐのボートレースAI予想の週ごとの的中率・回収率。外れた週も含めて、締切前に出した買い目どおりに集計。", body, [("", "週ごとの成績")]))

    GUIDES = [("guide/kaikata.html", "舟券の種類と買い方", "単勝から3連単まで7種類の違いと、当たりやすさ・組み合わせの数"),
              ("guide/sanrentan.html", "3連単の買い方と控除率", "3連単のしくみと、長く続けると負けやすい理由"),
              ("guide/course.html", "コースと決まり手の基本", "1コースが強いわけと、逃げ・差し・まくりのちがい"),
              ("guide/tenji.html", "展示タイムの見方", "展示で速かった艇は本当に勝つのか（過去2年のデータ）"),
              ("guide/wind.html", "風と波でどう変わる？", "追い風・向かい風・波の高さで、コースの有利不利とSTがどう変わるか"),
              ("guide/motor.html", "モーターの見方", "モーター2連率の落とし穴と、乗り手の腕を差し引いた見方")]

    @staticmethod
    def hbars(rows, maxv=None, fmt="{:.1f}%"):
        """横棒グラフ（HTMLだけ）。rows = [(ラベル, 値, 注記)]"""
        maxv = maxv or max((v for _, v, _ in rows), default=1) or 1
        return '<div class="gbars">' + "".join(
            f'<div class="gb"><span class="gl">{lab}</span><span class="gt"><i style="width:{max(v / maxv * 100, 1):.1f}%"></i></span><b class="num">{fmt.format(v)}</b>'
            + (f'<small class="sub">{e(note)}</small>' if note else "") + "</div>" for lab, v, note in rows) + "</div>"

    def guide_foot(self, page, here):
        li = "".join(f'<li><a href="{page.u(p)}">{e(t)}</a></li>' for p, t, _ in self.GUIDES if p != here)
        return (f'<section class="panel"><h2>ほかの読みもの</h2><ul class="comments">{li}</ul>'
                f'<p style="margin:0"><a href="{page.u("index.html")}">今日のAI予想を見る →</a></p></section>'
                '<p class="sub">舟券は20歳になってから。予算を決めて、のめり込まないように楽しみましょう。</p>')

    def guide_pages(self):
        # 一覧
        page = Page("guide/index.html")
        cards = "".join(f'<a class="panel guide-card" href="{page.u(p)}"><b>{e(t)}</b><span class="sub">{e(d)}</span></a>' for p, t, d in self.GUIDES)
        self.put(page.path, page.render(f"ボートレース初心者ガイド｜舟券の買い方・展示・モーターの見方｜{SITE_NAME}",
                                        "ボートレース（競艇）初心者向けの読みもの。舟券の種類と買い方、コースと決まり手、展示タイム・風・モーターの見方を、過去のデータでやさしく解説。",
                                        f'<h1>はじめてのボートレース</h1><p class="sub">知っておくと予想が楽しくなること。数字はすべて公式のレース結果から集計しています。</p><div class="guide-list">{cards}</div>',
                                        [("", "初心者ガイド")]))
        # 舟券の種類
        page = Page("guide/kaikata.html")
        kinds = [("単勝", "1着の艇を当てる", 6), ("複勝", "2着までに入る艇を1つ当てる", 6), ("2連単", "1着・2着を順番どおり", 30), ("2連複", "1着・2着の2艇（順番は問わない）", 15),
                 ("拡連複", "3着までに入る2艇（順番は問わない）", 15), ("3連単", "1着・2着・3着を順番どおり", 120), ("3連複", "3着までの3艇（順番は問わない）", 20)]
        rows = "".join(f'<tr><td><b>{k}</b></td><td>{e(d)}</td><td class="r num">{n}通り</td></tr>' for k, d, n in kinds)
        body = (f'<h1>舟券の種類と買い方</h1>'
                f'<section class="panel"><h2>7種類の舟券</h2><div class="tbl-wrap"><table><thead><tr><th>種類</th><th>当てるもの</th><th class="r">組み合わせ</th></tr></thead><tbody>{rows}</tbody></table></div>'
                '<p class="sub">組み合わせが少ないほど当たりやすく、配当は低め。いちばん人気は3連単ですが、120通りから当てるので難しい舟券です。</p></section>'
                '<section class="panel"><h2>買い方</h2><ul class="comments"><li><b>ネット投票</b>：BOAT RACE 公式のネット投票（テレボートなど）に登録すると、スマホから買えます。</li>'
                '<li><b>レース場・場外発売場</b>：マークカードに場・レース・舟券の種類・艇番・金額を書いて買います。</li>'
                '<li><b>1点100円から</b>。いくつかの組み合わせをまとめて買う「流し」「ボックス」もあります。</li></ul>'
                '<p class="sub">20歳未満の方は舟券を購入できません。</p></section>'
                '<section class="panel"><h2>はじめは「2連単」「3連複」もおすすめ</h2><p>3連単より組み合わせが少なく、当たる楽しさを感じやすい舟券です。艇ろぐの各レースのページでは、AIが見た1着・2着以内・3着以内の確率を棒グラフで出しているので、2連単や3連複の目安にもなります。</p></section>'
                + self.guide_foot(page, page.path))
        self.put(page.path, page.render(f"舟券の種類と買い方｜単勝・2連単・3連単のちがい｜{SITE_NAME}", "ボートレースの舟券7種類（単勝・複勝・2連単・2連複・拡連複・3連単・3連複）の違いと組み合わせの数、ネット投票などの買い方を初心者向けに解説。", body, [("guide/index.html", "初心者ガイド"), ("", "舟券の種類と買い方")]))
        # 展示タイム
        page = Page("guide/tenji.html")
        rk = (load_exstats(True) or {}).get("rank") or {}
        secs = ""
        for c, note in (("1", "インは、展示が遅くても半分くらいは勝つ"), ("4", "カド（4コース）は、展示1位だと6位の約3倍"), ("6", "6コースは、展示1位でも4%ほど")):
            d = rk.get(c) or {}
            rows = [(f"展示{k}位", d[k][1] / d[k][0] * 100, "") for k in sorted(d) if d[k][0]]
            if rows:
                n = min(d[k][0] for k in d)
                secs += f'<section class="panel"><h2>{c}コース <small>展示タイムの順位と1着率（どれも{n // 1000 * 1000:,}走以上）</small></h2>{self.hbars(rows)}<p class="sub" style="margin:0">{e(note)}</p></section>'
        body = (f'<h1>展示タイムの見方</h1><p>本番の前に、6艇がそろって走る「展示航走」があります。そのときの直線のタイムが<b>展示タイム</b>。数字が小さいほど速く、モーターの調子の目安になります。</p>'
                f'{secs}'
                '<section class="panel"><h2>見るときのコツ</h2><ul class="comments"><li>同じレースの<b>6艇の中で何番目か</b>を見る（場や天気で全体のタイムが変わるため）。</li>'
                '<li>その選手の<b>いつもの順位</b>と比べる。艇ろぐでは、今節の平均は出走表タブの「今節成績」と解析タブの「くわしく」、いつもの1位率は「展示」タブにあります。</li>'
                '<li>ただし、展示が速い艇はみんな気づくので、オッズも下がります。展示だけで買うと、もうけは出にくいです。</li></ul></section>'
                + self.guide_foot(page, page.path))
        self.put(page.path, page.render(f"展示タイムの見方｜展示1位の艇は本当に勝つ？（過去2年のデータ）｜{SITE_NAME}", "ボートレースの展示タイムの見方。コースごとに、展示タイムの順位と1着率の関係を過去2年の公式データで集計。展示1位の艇はどれくらい勝つのかを解説。", body, [("guide/index.html", "初心者ガイド"), ("", "展示タイムの見方")]))
        # 風と波
        page = Page("guide/wind.html")
        A = (self.cst or {}).get("all") or {}
        secs = ""
        for c in ("1", "4", "6"):
            d = A.get(c) or {}
            rows = [(lab, d[k][1] / d[k][0] * 100, f"ST {d[k][3] / d[k][4] / 100:.2f}".replace("0.", ".")) for k, lab in
                    (("w弱い", "風2m以下"), ("w追い風", "追い風"), ("w向かい風", "向かい風"), ("w横風", "横風"), ("h0", "波0〜2cm"), ("h1", "波3〜5cm"), ("h2", "波6cm以上")) if d.get(k) and d[k][0] and d[k][4]]
            if rows:
                secs += f'<section class="panel"><h2>{c}コースの1着率 <small>右は平均ST</small></h2>{self.hbars(rows)}</section>'
        body = (f'<h1>風と波でどう変わる？</h1><p>水の上のレースなので、風と波で有利なコースが変わります。過去2年の全レースを、風の向き・強さと波の高さで分けて集計しました。</p>'
                f'{secs}'
                '<section class="panel"><h2>ポイント</h2><ul class="comments"><li><b>波が高いほどインが弱く</b>、外の艇が来やすい。</li>'
                '<li><b>向かい風</b>はスタートが遅くなりやすく、ダッシュの効く外の艇に向く。</li><li><b>追い風</b>はスタートがそろいやすく、インが残りやすい場も多い。</li>'
                '<li>場によって風の影響はちがいます。各場のページに「風向き別のイン1着率」があります。</li></ul></section>'
                + self.guide_foot(page, page.path))
        self.put(page.path, page.render(f"風と波でボートレースはどう変わる？｜追い風・向かい風・波の高さとコース｜{SITE_NAME}", "ボートレースで風（追い風・向かい風・横風）と波の高さによって、1コース・4コース・6コースの1着率と平均STがどう変わるかを過去2年の公式データで解説。", body, [("guide/index.html", "初心者ガイド"), ("", "風と波")]))
        # モーター
        page = Page("guide/motor.html")
        body = ('<h1>モーターの見方</h1><p>ボートレースのモーターは、場ごとに約1年使われ、節（開催）ごとに抽選で選手にわたります。よく出るモーターを引けるかどうかも勝負のうちです。</p>'
                '<section class="panel"><h2>モーター2連率の落とし穴</h2><p>出走表の「モーター2連率」は、そのモーターで2着までに入った割合です。でも、<b>強い選手が乗ったモーターほど数字が上がる</b>ので、モーターだけの力ではありません。</p></section>'
                '<section class="panel"><h2>艇ろぐの見方：乗り手の腕を差し引く</h2><p>1走ごとに「その選手の実力とコースなら、ふつうはこれくらい」という見込みを出し、それより上か下かをモーターごとに足していきます。'
                'こうすると、乗り手のちがいをならした「モーターそのものの力」に近づきます。</p>'
                '<p>過去半年・約2.8万レースで確かめたところ、モーター2連率のかわりにこの評価を使うと、AIの予想がはっきり良くなりました。いまの艇ろぐのAIはこの評価を使っています。</p></section>'
                '<section class="panel"><h2>あわせて見たいもの</h2><ul class="comments"><li><b>展示タイム</b>：その日の調子。<a href="tenji.html">展示タイムの見方</a></li>'
                '<li><b>前節の成績</b>：各場の「モーター一覧」に、前節・前々節の使用者と着順があります。</li>'
                '<li>モーターが入れ替わった直後は、2連率がみんな0%からのスタートになります。</li></ul></section>'
                + self.guide_foot(page, page.path))
        self.put(page.path, page.render(f"モーターの見方｜モーター2連率の落とし穴と乗り手を差し引いた評価｜{SITE_NAME}", "ボートレースのモーターの見方。モーター2連率が選手の腕に左右される理由と、乗り手の実力を差し引いてモーターそのものの力を見る方法を解説。", body, [("guide/index.html", "初心者ガイド"), ("", "モーターの見方")]))

    def static_pages(self):
        install_body = (ROOT / 'site' / 'install_body.html').read_text(encoding='utf-8')
        install_page = Page('install.html')
        self.put(install_page.path, install_page.render('ホーム画面に追加｜艇ろぐ',
                 'Android・iPhone・パソコンで艇ろぐをホーム画面に追加する手順。',
                 install_body, [('', 'ホーム画面に追加')]))
        page = Page("mynote.html")
        vj = e(json.dumps({j: VENUES[j]["name"] for j in sorted(VENUES)}, ensure_ascii=False))
        body = f"""<span class="guide-label">MY NOTE</span><h1>マイノート</h1>
<p class="sub">収支表・選手メモ・モーターメモ。登録せずにも使えます。保存先は、下のログイン状態と案内を確認してください。</p>
<div id="note-app" data-venues="{vj}" data-slugs="{e(json.dumps(SLUG, ensure_ascii=False))}" style="display:grid;gap:16px"><p class="empty">読み込み中…</p></div>
<section class="panel premium-panel" id="premium-chart" data-premium-chart><span class="guide-label">CHART</span><h2>収支グラフ</h2><div class="premium-content"><p>収支の推移を週・月・年で見られます。</p><a class="premium-link" href="{page.u('premium.html')}">プレミアムを見る</a></div></section>
<section class="panel" id="race-notifications" aria-live="polite"></section>
<p class="sub">舟券は余裕のあるお金の範囲で。予算を決めて、超えたらその月はやめるのがおすすめです。20歳未満の方は舟券を購入できません。</p>"""
        self.put(page.path, page.render(f"マイノート（収支表・選手メモ）｜{SITE_NAME}", "舟券の収支表と、選手・モーターのメモ。登録せずにも使えます。", body, [("", "マイノート")], noindex=True))
        page = Page("premium.html")
        vj = e(json.dumps({j: VENUES[j]["name"] for j in sorted(VENUES)}, ensure_ascii=False))
        body = f"""<div class="premium-hero"><div><span class="guide-label">PREMIUM</span><h1>艇ろぐ プレミアム</h1>
<p class="premium-lead">モーターの力を S〜D の5段階で。全場のモーター相場と、各レースの6艇の評価が見られます。</p></div>
<img src="{page.u('img/boat-gold.webp')}" width="560" height="334" alt="" aria-hidden="true"></div>
{premium_gate('motors', 'プレミアム版モーター相場', f' id="motor-market" data-venues="{vj}"')}
<section class="panel premium-feature">
<div><span class="guide-label">MOTOR</span><h2>モーター評価</h2>
<p>各レースの「プレミアム」タブに、6艇のモーター評価がならびます。</p>
<ul><li>公式の計測データ（展示・直線・まわり足・一周など）を、同じレースの6艇との差にして集計（直近3節、新しいほど重く）</li>
<li>速い選手が乗ったぶんは差し引き。公式の数字が無い項目は別の数字から算出し「算」の印</li>
<li>同じ場の全モーターの中での順位を S〜D で表示。毎晩、前日分まで更新。モーターが入れかわったら引きつがない</li></ul></div>
<figure><img src="{page.u('img/premium-motor.webp')}" width="848" height="931" loading="lazy" alt="モーター評価の見本。6艇それぞれに、展示・伸び・まわり足・総評の評価が S から D でならんでいる">
<figcaption>画面の見本（数字は例です）</figcaption></figure>
</section>
<section class="panel premium-panel">
<span class="guide-label">GRADES</span><h2>評価の見方</h2>
<div class="premium-grades premium-table"><span><strong data-grade="S">S</strong>とくに良い</span><span><strong data-grade="A">A</strong>良い</span><span><strong data-grade="B">B</strong>ふつうより上</span><span><strong data-grade="C">C</strong>ふつうより下</span><span><strong data-grade="D">D</strong>下位</span><span><b>—</b>評価保留</span></div>
<p class="sub">データが少ない項目は「—」（節の初日は多め）。江戸川は公式の数字が展示タイムだけのため、展示のみです。</p>
</section>
<section class="panel premium-panel">
<span class="guide-label">PRICE</span><h2>料金</h2>
<ul><li>月額500円。お支払いは noteメンバーシップで受け付けています</li>
<li>メンバー限定記事で、今月のパスワードが確認できます（毎月かわります）</li>
<li>一度パスワードを入れると、その月の末日まではこの端末で開いたままです</li>
<li>同じパスワードで、マイノートの収支グラフも開きます</li>
<li>解約は note のメンバーシップから。艇ろぐにカード番号などは届きません</li></ul>
</section>
<p class="sub">モーター評価は過去の公式データにもとづく参考情報で、的中や利益を保証するものではありません。20歳未満の方は舟券を購入できません。のめり込みに注意し、無理のない範囲でお楽しみください。</p>"""
        self.put(page.path, page.render(f"プレミアム｜{SITE_NAME}", "全場のモーター相場と、各レースのモーター評価（S〜D）。", body, [("", "プレミアム")], noindex=True))
        page = Page("tools/composite.html")
        body = """<h1>合成オッズ計算ツール</h1>
<p>複数の買い目のオッズを入れると、合成オッズと「どれが当たっても払戻がほぼ同じになる配分（100円単位）」を計算します。</p>
<section class="panel" style="display:grid;gap:10px"><div id="rows" class="calc-rows"></div>
<div style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" id="add" class="btn">買い目を追加</button><label>予算 <input id="budget" type="number" value="1000" step="100" min="100" inputmode="numeric"> 円</label></div>
<div id="out" class="tiles"></div><div class="tbl-wrap"><table><thead><tr><th>#</th><th class="r">オッズ</th><th class="r">配分</th><th class="r">当たれば</th></tr></thead><tbody id="alloc"></tbody></table></div></section>
<section class="panel"><h2>合成オッズとは</h2><p>複数の買い目をまとめて1つの馬券・舟券とみなしたときのオッズです。計算式は <b>1 ÷（1/オッズ① ＋ 1/オッズ② ＋ …）</b>。例えば 14.1倍・24.8倍・21倍・28.5倍・212.3倍の5点なら、1 ÷（0.071＋0.040＋0.048＋0.035＋0.005）＝ 約5.03倍です。</p>
<p>合成オッズどおりの払戻を受け取るには、オッズの低い目ほど多く買う「配分」が必要です。均等に100円ずつ買うと、当たった目によって払戻が大きく変わります。</p>
<p>合成オッズが低いほど当たりやすくなりますが、長く続けると控除率（3連単は約25%）の分だけ負けやすくなります。点数を増やしすぎて合成オッズが1〜2倍台になる買い方は、的中しても利益がほとんど出ません。</p></section>
<script>
(function(){var rows=document.getElementById('rows');function add(v){var d=document.createElement('div');d.innerHTML='<input type="number" step="0.1" min="1" placeholder="オッズ" value="'+(v||'')+'" inputmode="decimal"> 倍';rows.appendChild(d);d.querySelector('input').addEventListener('input',calc)}
function calc(){var o=[].map.call(rows.querySelectorAll('input'),function(i){return parseFloat(i.value)}).filter(function(x){return x>=1});var out=document.getElementById('out'),tb=document.getElementById('alloc');if(!o.length){out.innerHTML='';tb.innerHTML='';return}
var s=o.reduce(function(a,x){return a+1/x},0),comp=1/s,B=Math.max(100,Math.round((parseFloat(document.getElementById('budget').value)||1000)/100)*100);
var u=o.map(function(x){return Math.max(1,Math.round(B*(1/x)/s/100))}),tot=u.reduce(function(a,b){return a+b},0)*100,mn=Math.min.apply(null,u.map(function(k,i){return k*100*o[i]}));
out.innerHTML='<div class="tile"><small>合成オッズ</small><b>'+comp.toFixed(2)+'倍</b></div><div class="tile"><small>配分の合計</small><b>¥'+tot.toLocaleString()+'</b></div><div class="tile"><small>最低払戻</small><b>¥'+Math.round(mn).toLocaleString()+'</b></div><div class="tile"><small>当たる確率の目安（控除25%）</small><b>'+(75/comp).toFixed(0)+'%</b></div>';
tb.innerHTML=o.map(function(x,i){return '<tr><td>'+(i+1)+'</td><td class="r num">'+x+'倍</td><td class="r num">¥'+(u[i]*100).toLocaleString()+'</td><td class="r num">¥'+Math.round(u[i]*100*x).toLocaleString()+'</td></tr>'}).join('')}
document.getElementById('add').onclick=function(){add()};document.getElementById('budget').addEventListener('input',calc);[14.1,24.8,21,28.5,212.3].forEach(add);calc()})();
</script>"""
        self.put(page.path, page.render(f"合成オッズ計算ツール｜ボートレース・競馬の配分計算｜{SITE_NAME}",
                                        "合成オッズを自動計算。複数の買い目のオッズを入れると、合成オッズと、どれが当たっても払戻がそろう100円単位の配分を表示します。", body, [("", "合成オッズ計算")]))
        page = Page("guide/sanrentan.html")
        body = """<h1>3連単の買い方と、長く続けると負けやすい理由</h1>
<section class="panel"><h2>3連単とは</h2><p>1着・2着・3着の艇を、着順どおりに当てる買い方です。組み合わせは6×5×4＝120通り。当てるのは難しい分、配当は高くなります。</p></section>
<section class="panel"><h2>控除率（払戻率）</h2><p>ボートレースは、売上の一部を差し引いた残りを的中者で分け合う仕組みです。3連単の払戻率は約75%で、でたらめに買い続けると、平均して賭けた金額の75%しか戻らない計算になります。</p>
<p>当サイトが過去9千レースで検証したところ、オッズの高い目（300倍以上）を全部買うと回収率は約55%、オッズの低い目（1〜20倍）は約80%でした。人気薄ほど買われすぎていて、穴狙いは数字の上ではいちばん不利です。</p></section>
<section class="panel"><h2>点数と合成オッズ</h2><p>本命から10点以上広げて買うと、合成オッズが1〜2倍台になり、当たっても利益はほとんど出ません。当サイトの推奨買い目は、合成オッズが5倍を下回らない範囲で組んでいます。</p></section>""" + self.guide_foot(page, page.path)
        self.put(page.path, page.render(f"3連単の買い方と控除率｜ボートレース初心者ガイド｜{SITE_NAME}",
                                        "ボートレース3連単の基本、払戻率（控除率）の仕組み、オッズ帯ごとの回収率の違い、点数と合成オッズの考え方を解説。", body, [("guide/index.html", "初心者ガイド"), ("", "3連単の買い方")]))
        page = Page("guide/course.html")
        n = self.S.nc
        cr = " ".join(f"{c}コース{n[c][1] / n[c][0] * 100:.1f}%" for c in range(1, 7) if n[c][0])
        body = f"""<h1>コースと決まり手の基本</h1>
<section class="panel"><h2>コースの有利不利</h2><p>ボートレースはスタート後の最初のターン（1マーク）を内側で回れる艇が有利です。直近1年の全国の1着率は {e(cr)} です。</p></section>
<section class="panel"><h2>決まり手</h2><ul class="comments"><li><b>逃げ</b>：1コースの艇がそのまま先頭で1マークを回って勝つ。</li><li><b>差し</b>：先に回った艇の内側を突いて抜け出す。2コースに多い。</li><li><b>捲り</b>：外から内側の艇を一気に回り込む。3・4コースに多い。</li><li><b>捲り差し</b>：外の艇が内の艇を捲りつつ、その内側を差す。</li><li><b>抜き・恵まれ</b>：1マーク後に逆転する、他艇の失格などで繰り上がる。</li></ul></section>
<section class="panel"><h2>選手のコース別成績を見る</h2><p>同じ選手でもコースによって成績は大きく変わります。<a href="../targets.html">狙い目レーサーまとめ</a>や各選手のページで、コース別の1着率や決まり手を確認できます。</p></section>""" + self.guide_foot(page, page.path)
        self.put(page.path, page.render(f"ボートレースのコースと決まり手の基本｜{SITE_NAME}", "ボートレースのコースごとの有利不利（全国の1着率）と、逃げ・差し・捲り・捲り差しなど決まり手の基本を解説。", body, [("guide/index.html", "初心者ガイド"), ("", "コースと決まり手")]))
        self.guide_pages()
        for path, title, route, desc in (("stats.html", "的中実績", "stats", "艇ログの推奨買い目の的中率・回収率を、締切前に掲載した買い目だけで毎日自動集計。"),
                                         ("logic.html", "予想の根拠", "logic", "艇ログの予想モデルの仕組みと、過去データでの検証結果（的中率・回収率・コース巧者の分析）を公開。")):
            page = Page(path)
            forward=''
            if path=='stats.html':
                report=load_json(DATA/'forward_ana.json',{}) or {}
                base=report.get('baseline_on_same_races') or {}
                shadow=report.get('shadow') or {}
                forward=('<section class="panel evidence-reason"><h2>締切前固定の前向き仮想購入</h2>'
                         '<p>AIとオッズで選んだ外艇の穴券を、本線＋押さえと同じレースで比べています（各券100円の仮想購入）。</p>'
                         f'<div class="tbl-wrap"><table><thead><tr><th>戦略</th><th>決済件数</th><th>的中率</th><th>総回収率</th></tr></thead><tbody><tr><td>本線＋押さえ（比較対象レース）</td><td>{base.get("races",0)}</td><td>{pct(base.get("hits",0)/base["races"]) if base.get("races") else "未算出"}</td><td>{pct(base.get("gross_roi"),1) if base.get("gross_roi") is not None else "未算出"}</td></tr>'
                         f'<tr><td>根拠付き穴券（検証中）</td><td>{shadow.get("races",0)}</td><td>{pct(shadow.get("hits",0)/shadow["races"]) if shadow.get("races") else "未算出"}</td><td>{pct(shadow.get("gross_roi"),1) if shadow.get("gross_roi") is not None else "未算出"}</td></tr></tbody></table></div>'
                         '<p class="sub">締切前に固定した券だけを数えています。利益を保証するものではありません。</p></section>')
                inside_report=load_json(DATA/'in_survivor_forward.json',{}) or {}
                inside=inside_report.get('shadow') or {}
                paired=inside_report.get('baseline_on_same_races') or {}
                forward+=('<section class="panel"><h2>イン残り高配当の前向き研究</h2>'
                          '<p>1コースが残り、3コースが2・3着に入る高配当券（締切前に最大2点固定）を、同じレースの採用予想と比べています。</p>'
                          f'<div class="tbl-wrap"><table><thead><tr><th>同じ対象レース</th><th>決済件数</th><th>的中率</th><th>総回収率</th></tr></thead><tbody>'
                          f'<tr><td>採用予想</td><td>{paired.get("races",0)}</td><td>{pct(paired.get("hits",0)/paired["races"]) if paired.get("races") else "未算出"}</td><td>{pct(paired.get("gross_roi"),1) if paired.get("gross_roi") is not None else "未算出"}</td></tr>'
                          f'<tr><td>イン残り研究券</td><td>{inside.get("races",0)}</td><td>{pct(inside.get("hits",0)/inside["races"]) if inside.get("races") else "未算出"}</td><td>{pct(inside.get("gross_roi"),1) if inside.get("gross_roi") is not None else "未算出"}</td></tr>'
                          '</tbody></table></div><p class="sub">各券100円の仮想購入。</p></section>')
            if path == 'logic.html':
                # Keep existing shared URLs working while showing the unified page.
                forward = ''
            body = ('<div id="app"><h1>実績と根拠 <small>的中率・回収率</small></h1><p class="empty">読み込み中…</p></div>'
                    + ('<details class="evidence-fold"><summary>締切前に固定した研究券の成績</summary>'+forward+'</details>' if forward else '')
                    + '<details id="logic-details" class="evidence-fold"><summary>予想の仕組み・過去データでの検証を見る</summary>'
                      '<div id="logic-body"><p class="sub">開くと検証データを読み込みます。</p></div></details>')
            script = f'<script>window.__ROUTE__="stats";window.__OPEN_LOGIC__={str(path == "logic.html").lower()};</script><script src="{page.asset("app.js")}"></script>'
            self.put(path, page.render(f"的中率・回収率（実績と根拠）｜{SITE_NAME}", desc, body, [("", "実績と根拠")], script=script, noindex=path == 'logic.html'))
        about = (OUT / "about_body.html")
        if about.exists():
            page = Page("about.html")
            self.put("about.html", page.render(f"このサイトについて｜{SITE_NAME}", "艇ログの運営者情報、予想の仕組み、免責事項、プライバシーポリシー。", about.read_text(encoding="utf-8"), [("", "このサイトについて")]))

    # ------------------------------------------------------------ 全体
    def races(self):
        from .race_days import load_details
        today = self.idx.get('date') or self.now.strftime('%Y%m%d')
        self.day_races = load_details(DATA, today, overlay=snapshot_dir())
        # A new or historical entrant may be missing from the current roster.
        # Include those entrants so the race links have real profile pages.
        self.race_roster = {}
        for day in sorted(self.day_races, reverse=True):
            for race in self.day_races[day]:
                for boat in (race.get('racelist') or {}).get('boats', []):
                    if not isinstance(boat, dict):
                        continue
                    toban = str(boat.get('toban') or '')
                    if re.fullmatch(r'[0-9]{4}', toban) and toban not in self.racers and boat.get('name'):
                        self.race_roster.setdefault(toban, {'name': boat['name'], 'historical': True})
        if self.race_roster:
            self.racers.update(self.race_roster)
        cache = getattr(self, 'build_cache', None)
        import hashlib
        oldest = self.race_page_from()
        for day, races in sorted(self.day_races.items()):
            if day < oldest:
                continue   # RACE_PAGE_DAYS より古い日はページを作らない（開催ページ・結果・選手の集計にはデータを使う）
            def render_day():
                for race in races:
                    if race.get('racelist') or race.get('result'):
                        self.race_page(day, race['jcd'], race)
            if cache and day < today:
                signature = hashlib.sha256(json.dumps(races, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                cache.phase(self, 'races-' + day,
                            [self.now.strftime('%Y%m%d'), SITE_URL, today, signature, getattr(self, 'exhibition_records', []), self.meeting_cache_inputs(day)], render_day)
            else:
                render_day()
        # 今日のレースは出走表がまだでもページを作る（リンク切れ防止）
        d = self.idx.get("date")
        for v in self.idx.get("venues", []):
            for r in v.get("races", []):
                path = f"race/{d}/{SLUG[v['jcd']]}-{r['rno']}.html"
                if path not in self.files:
                    stub = {"date": d, "jcd": v["jcd"], "venue": v["name"], "rno": r["rno"], "deadline": r.get("deadline", "")}
                    if r.get("result"):
                        stub["result"] = {"trifecta": r["result"], "trifecta_payout": r.get("payout"), "finished": True}
                    self.race_page(d, v["jcd"], stub)

    def season_page(self):
        from .database_sources import BASE, read_json
        from .season_views import render
        from .season_conditions import current_conditions
        from .season_watch import calendars
        page = Page('database/season.html')
        report = read_json(BASE / 'season_watch/summary.json.gz')
        if report:
            report = current_conditions(report, self.idx,
                lambda d,j,r: load_json(DATA/'races'/d/f'{j}{r:02}.json', {}), self.now, calendars())
        body = render(page, report)
        body += self.freshness_block(page, self.idx.get('updated_at', ''))
        self.put(page.path, page.render(f'期末A1・A2ボーダー｜{SITE_NAME}',
                 'A1・A2の参考ボーダー、現在級と勝率の差、出走回数の条件。勝率の高い順・低い順で選手を比較できます。',
                 body, [('racer/index.html', '情報検索'), ('', '期末A1・A2ボーダー')]))

    def not_found(self):
        page = Page("404.html", absolute=True)
        body = f'<h1>ページが見つかりません</h1><p>URLが変わったか、まだ作られていないページです。</p><p><a href="{page.u("index.html")}">今日のレース一覧へ</a></p>'
        self.put("404.html", page.render(f"ページが見つかりません｜{SITE_NAME}", "ページが見つかりません。", body, noindex=True))

    def exhibition_page(self):
        page = Page('exhibition.html')
        body = (f'<h1>展示映像ページは公開を休止しました</h1>'
                f'<p>展示タイム・進入情報は、各レースの「展示」で確認できます。</p>'
                f'<p><a href="{page.u("index.html")}">今日のレース一覧へ →</a></p>')
        self.put(page.path, page.render('展示映像ページの休止｜艇ろぐ', '各レースの展示情報をご利用ください。',
                                       body, [('', '公開休止')], noindex=True))

    def player_info_pages(self):
        from .database_sources import BASE, read_json
        from .season_watch import calendars
        from .fl_leave import published_records
        from .player_info import hub, build_f_report, f_page, prize_page, prize_final, programme_snapshots
        today=self.now.strftime('%Y%m%d')
        prizes=read_json(BASE/'prizes/latest.json',{}) or {}
        women=read_json(BASE/'prizes/women.json',{}) or {}
        report=read_json(BASE/'season_watch/summary.json.gz',{}) or {}
        races=(race for rows in getattr(self,'day_races',{}).values() for race in rows)
        fdata=build_f_report(report,programme_snapshots(races,today),published_records(today),today,self.racers)
        for path,title,body in (
            ('players.html','選手情報',lambda p:hub(p,prizes,prize_final(prizes,calendars(),today),
                                                 women,prize_final(women,calendars(),today,True))),
            ('players-f.html','F・休みの確認',lambda p:f_page(p,fdata)),
            ('players-prizes.html','賞金ランキング・グランプリ',lambda p:prize_page(p,prizes,today,calendars())),
            ('players-prizes-women.html','女子賞金・クイーンズクライマックス',lambda p:prize_page(p,women,today,calendars(),women=True))):
            page=Page(path)
            crumbs=[('racer/index.html','情報検索'),('players.html','選手情報'),('',title)] if path!='players.html' else [('racer/index.html','情報検索'),('',title)]
            content=self.freshness_block(page,self.idx.get('updated_at',''))+body(page)
            head_title,head_desc=(('競艇選手情報｜F・休み・期末ボーダー・賞金ランキング・歴代優勝者',
                                   '競艇選手のF・休み、期末勝率とA1/A2ボーダー、賞金ランキング、SG・G1の歴代優勝者を公式資料から確認。')
                                  if path=='players.html' else (title,title+'を公式資料と保存データから確認。'))
            self.put(path,page.render(f'{head_title}｜{SITE_NAME}',head_desc,content,crumbs))

    def sitemap_lastmod(self, path, today):
        """内容が変わった日として確かなものだけ返す（YYYY-MM-DD）。わからないページは None（lastmod を書かない）。
        レース・日別の結果はその日。選手は最後の保存レースの日（今日出走するなら今日）。
        トップ・オッズ・今日の結果・場ページは毎回の更新で今日の中身に変わるので今日。"""
        iso = lambda d: f'{d[:4]}-{d[4:6]}-{d[6:8]}'
        m = re.fullmatch(r'(?:race|results)/(\d{8})(?:/[^/]+)?\.html', path)
        if m:
            return iso(m.group(1))
        known = getattr(self, 'seo_lastmod', {}).get(path)
        if known:
            return iso(known)
        if path in ('index.html', 'odds.html', 'results.html') or re.fullmatch(r'venue/[a-z]+\.html', path):
            return iso(today)
        return None

    def sitemap(self):
        groups = defaultdict(list)
        today = self.idx.get('date') or self.now.strftime('%Y%m%d')
        race_from = (datetime.strptime(today, '%Y%m%d') - timedelta(days=SITEMAP_RACE_DAYS - 1)).strftime('%Y%m%d')
        skip = getattr(self, 'sitemap_skip', set())
        for path, markup in sorted(self.files.items()):
            if not path.endswith('.html') or path == '404.html':
                continue
            m = re.fullmatch(r'race/(\d{8})/[^/]+\.html', path)
            if (m and m.group(1) < race_from) or path in skip:
                continue
            if path in getattr(self, '_streamed', ()):
                with (OUT / path).open(encoding='utf-8') as stream:
                    markup = stream.read(8192)
            if 'content="noindex"' in markup.partition('</head>')[0]:
                continue
            folder = path.split('/', 1)[0]
            group = {'race': 'races', 'races': 'races', 'results': 'races',
                     'racer': 'racers', 'venue': 'venues', 'database': 'database'}.get(folder, 'pages')
            groups[group].append((e(SITE_URL + public_url('/' + path)), self.sitemap_lastmod(path, today)))
        xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        ns = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        children = []
        for group, urls in sorted(groups.items()):
            path = f'sitemap-{group}.xml'
            # ビルドした日時は使わない（中身が変わった日ではないため）。確かな日だけ lastmod に書く
            entries = ''.join(f'<url><loc>{url}</loc>{f"<lastmod>{lm}</lastmod>" if lm else ""}</url>' for url, lm in urls)
            self.put(path, f'{xml}<urlset {ns}>{entries}</urlset>')
            children.append(f'<sitemap><loc>{e(SITE_URL)}/{path}</loc></sitemap>')
        self.put("sitemap.xml", f'{xml}<sitemapindex {ns}>{"".join(children)}</sitemapindex>')
        self.put("robots.txt", f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n")
        self.put("_redirects", self.redirects())

    def redirects(self):
        """Cloudflare Pages の _redirects。レースのページを作らない古い日（RACE_PAGE_DAYS より前、1か月以内）の
        レースの URL は、その日の結果・払戻金のページ（results/日付）へ 301（URL が 404 にならない）。1日1行（動的な規則の上限は100）。
        2027-01-01：移し先を、登録しない開催ページ（races/日付・noindex）から、登録できる結果のページに変えた。
        登録済みだったレースのページが「登録しないページへの移動」になり、登録済みが毎日約190ずつ減っていたため"""
        from .race_days import days
        today = self.idx.get("date") or self.now.strftime("%Y%m%d")
        oldest = self.race_page_from()
        have = set(getattr(self, "day_races", {}) or {})   # results_pages が結果のページを作る日（保存のある日）
        return "".join(f"/race/{d}/*  {'/results/' + d if d in have else '/races/' + d}  301\n" for d in days(today) if d < oldest)

    def build(self, cache=None):
        self.build_cache = cache
        self.output_root = OUT
        if not hasattr(self, '_streamed'):
            self._streamed = set()
        if self.S is None:
            raise RuntimeError("course_stats.json.gz がありません")
        self.races()
        from .day_browser import build as build_day_browser
        build_day_browser(self)
        self.freshness_manifest()
        self.results_pages()
        self.odds_page()
        self.index_page()
        self.targets_page()
        self.venue_pages()
        self.motor_pages()
        self.racer_pages()
        self.st_pages()
        self.static_pages()
        self.exhibition_page()
        self.player_info_pages()
        self.share_page()
        self.grade_page()
        self.weekly_page()
        self.season_page()
        self.not_found()
        self.sitemap()
        return self.files

    def write(self):
        from .race_days import prune_generated
        prune_generated(OUT, self.idx.get('date') or self.now.strftime('%Y%m%d'))
        for p, text in self.files.items():
            if p in getattr(self,'_streamed',set()):continue
            f = OUT / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")
        for p, b in self.bins.items():
            f = OUT / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b)
        cache = getattr(self, 'build_cache', None)
        if cache:
            self.cached_database_assets(cache)
            cache.finish()
        else:
            self.write_database_assets()
        print("pages", len(self.files), "images", len(self.bins))

    def cached_database_assets(self, cache):
        """選手の全出走結果と、月ごとのレース結果（2026-12-30 に入れ物を分けた）。
        鍵は、それぞれが読むものだけの版（build_cache.archive_revisions）。以前は1つの入れ物（2.5GB）で、scraper のどれかが
        変わると全部を書き直していた（手元で235秒。12/29 の 436〜540秒の回の大部分）。今は変わった月・選手の分だけ。"""
        from .build_cache import archive_revisions, hydrate
        from . import race_archive
        as_of = self.now.strftime('%Y%m%d')
        revs = archive_revisions(ROOT)

        def players():
            hydrate(ROOT, 'scraper/database/player_history')
            return race_archive.write_players(OUT)
        cache.phase(self, 'archive-players', [], players, archive=True, revision=revs['players'])
        for month in [m for m in revs['months'] if m <= as_of[:6]]:   # 一覧は git から（checkout で外した月も入る）
            def one(month=month):
                hydrate(ROOT, 'scraper/database/races')
                return [race_archive.write_month(OUT, month, as_of)]
            # 今月の分は、今日より前の結果だけを載せるので日付も鍵に入れる。先月までは入力が変わったときだけ
            cache.phase(self, 'archive-races-' + month, [month, as_of if month == as_of[:6] else 'past'], one,
                        archive=True, revision=revs['month'](month))

    def write_database_assets(self):
        from .build_cache import hydrate
        hydrate(ROOT, 'scraper/database/player_history', 'scraper/database/races')
        from . import race_archive
        rows = race_archive.write_players(OUT)
        race_archive.write_assets(OUT, self.now.strftime('%Y%m%d'))
        return rows + ['data/database/races/' + m + '.json' for m in race_archive.months(self.now.strftime('%Y%m%d'))]


MADE_LIST = ROOT / '.cache' / 'sitegen-made.txt'


def record_made(site, path=MADE_LIST):
    """この回に作った公開ファイルの一覧を残す（2026-12-28）。
    update は1回に2度ページを作る（先の公開と通常の公開）。tools/deploy_site.py はこの一覧で、
    最後の生成が作っていない site/ のファイル（先の生成の残り）を数え、上限を超えるときは送らない。
    data/players・data/database（write_database_assets の出力）は一覧に入れず、deploy_site がいつも送る。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(set(site.files) | set(site.bins))
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text('\n'.join(rows) + '\n', encoding='utf-8')
    tmp.replace(path)
    return len(rows)


def main():
    import argparse
    import os
    from .build_cache import BuildCache, source_revision
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache-dir', help='Disposable generated public files; missing/changed inputs rebuild')
    args = ap.parse_args()
    s = Site()
    s.stream_output=True
    s._streamed=set()
    # 速い経路（tools/fast_loop.py）は、作り直しに使ってよい秒数を SITEGEN_REBUILD_BUDGET で渡す（無ければ上限なし）
    budget = os.environ.get('SITEGEN_REBUILD_BUDGET', '').strip()
    cache = (BuildCache(args.cache_dir, source_revision(ROOT), rebuild_budget=float(budget) if budget else None)
             if args.cache_dir else None)
    s.build(cache)
    s.write()
    record_made(s)
    if cache:
        # 作ったページが git の「追跡していないファイル」に見えると、次に作るときの鍵が変わり全部作り直しになる
        # （2026-12-28：先の公開が約9分かかり、展示が締切に間に合わなかった）。起きたらログに出す（.gitignore に足す）
        if source_revision(ROOT) != cache.revision:
            import subprocess
            rows = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=all', '--', 'scraper', 'history',
                                   'site', 'requirements.txt', ':!site/data'], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
            print(f'WARNING build_cache: 作ったページで鍵が変わりました（{len(rows)}件、.gitignore に足す）: '
                  + ' '.join(r[3:] for r in rows[:20]), flush=True)


if __name__ == "__main__":
    main()
