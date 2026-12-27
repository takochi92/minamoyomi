"""Read-only player database built from saved official results, separate from predictions.

Rates are observed frequencies, never predicted probabilities or lifetime records.
Only records dated before the build day are included. No network requests are made.
"""
from __future__ import annotations

import gzip
import html
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

HISTORY = Path(__file__).resolve().parent.parent / "history"
KIM = ("逃げ", "差し", "まくり", "まくり差し", "抜き", "恵まれ")
WINDOWS = (("90", "直近3か月"), ("365", "直近1年"), ("730", "直近2年"), ("all", "保存全期間"))
# Row: date, venue, race, frame, course, place/code, ST centiseconds, F/L,
# exhibition centiseconds, motor, boat, winner's decision, winner's course, payout.


def metric(rows):
    n = st_sum = st_n = f = l = 0
    places, decisions = [0] * 6, dict.fromkeys(KIM, 0)
    for r in rows:
        if r[4] not in (1, 2, 3, 4, 5, 6) or r[5] in ("K0", "L0"):
            continue
        n += 1
        if isinstance(r[5], int) and 1 <= r[5] <= 6:
            places[r[5] - 1] += 1
        if r[5] == 1 and r[11] in decisions:
            decisions[r[11]] += 1
        if r[6] is not None and not r[7]:
            st_sum += r[6]
            st_n += 1
        f += r[7] == "F"
        l += r[7] == "L"
    return {"n": n, "places": places, "st": round(st_sum / st_n / 100, 3) if st_n else None,
            "st_n": st_n, "f": f, "l": l, "kim": decisions, "other": n - sum(places)}


def grouped(rows, key):
    groups = defaultdict(list)
    for r in rows:
        groups[str(key(r))].append(r)
    return {k: metric(v) for k, v in groups.items()}


def summarize(rows):
    inside = [r for r in rows if r[4] == 1 and r[5] not in ("K0", "L0")]
    losses = defaultdict(int)
    for r in inside:
        if r[12] and r[12] != 1:
            losses[f"{r[12]}コース・{r[11] or '決まり手不明'}"] += 1
    remain = [r for r in rows if r[4] in range(2, 7) and r[12] == 1 and r[11] == "逃げ"]
    return {"total": metric(rows), "course": grouped([r for r in rows if r[4] in range(1, 7)], lambda r: r[4]),
            "frame": grouped(rows, lambda r: r[3]), "venue": grouped(rows, lambda r: r[1]),
            "exhibition": grouped([r for r in rows if len(r) > 14 and r[14] is not None], lambda r: r[14]),
            "inside_n": len(inside), "losses": dict(sorted(losses.items(), key=lambda x: -x[1])),
            "remain": grouped(remain, lambda r: r[4])}


def build_index(races, as_of):
    """Compact per-player rows. Tied exhibitions use competition ranking (1,1,3...)."""
    out = defaultdict(list)
    first = last = ""
    count = 0
    for race in races:
        if race[0] >= as_of:
            continue
        first = min(first or race[0], race[0])
        last = max(last, race[0])
        count += 1
        ents = race[11]
        winners = [x for x in ents if x[5] == 1]
        winner_course = winners[0][2] if len(winners) == 1 else None
        exhibitions = [x[6] for x in ents if len(x) > 6 and x[6] is not None and x[6] > 0]
        for ent in ents:
            ex = ent[6] if len(ent) > 6 else None
            rank = 1 + sum(x < ex for x in exhibitions) if len(exhibitions) == 6 and ex else None
            row = [race[0], race[1], race[2], ent[0], ent[2], ent[5], ent[3], ent[4], ex,
                   ent[8] if len(ent) > 8 else None, ent[9] if len(ent) > 9 else None,
                   race[3], winner_course, race[9], rank]
            out[str(ent[1])].append(row)
    for rows in out.values():
        rows.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    return {"from": first, "through": last, "as_of": as_of, "races": count, "players": dict(out)}


@lru_cache(maxsize=1)
def _load(signature, as_of):
    def records():
        for filename, _, _ in signature:
            with gzip.open(filename, "rt", encoding="utf-8") as f:
                yield from map(json.loads, f)
    return build_index(records(), as_of)


def load(as_of):
    from .database_sources import BASE, read_json
    catalog = read_json(BASE / 'catalog.json.gz')
    if catalog and catalog['as_of'] <= as_of:
        return {**catalog, 'players': {}, 'profiles': ProfileFiles(BASE / 'profiles'), 'compiled': True}
    signature = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(HISTORY.glob("*.jsonl.gz")))
    return _load(signature, as_of)


class ProfileFiles:
    """Read one player at a time, keeping the full archive out of RAM."""
    def __init__(self, directory):self.directory=directory;self.extra={}
    def __contains__(self, key):return key in self.extra or (self.directory/(key+'.json.gz')).exists()
    def __setitem__(self,key,value):self.extra[key]=value
    def __getitem__(self, key):
        if key in self.extra:return self.extra[key]
        with gzip.open(self.directory/(key+'.json.gz'),'rt',encoding='utf-8') as f:return json.load(f)


def profile(rows, as_of):
    day = datetime.strptime(as_of, "%Y%m%d")
    windows = {}
    for key, _ in WINDOWS:
        since = (day - timedelta(days=int(key))).strftime("%Y%m%d") if key != "all" else ""
        selected = [r for r in rows if since <= r[0] < as_of]
        windows[key] = {**summarize(selected), "from": min((r[0] for r in selected), default=""),
                        "through": max((r[0] for r in selected), default=""), "since": since}
    return {"windows": windows, "years": grouped(rows, lambda r: r[0][:4]), "rows": rows}


def date(value):
    return f"{value[:4]}/{value[4:6]}/{value[6:8]}" if value else "未保存"


def rate(n, d):
    return f"{100 * n / d:.1f}%" if d else "—"


def table(headers, rows):
    def labeled(row):
        column = 0
        def cell(match):
            nonlocal column
            label = headers[column] if column < len(headers) else ''
            lead = ' data-rd-lead="true"' if column == 0 else ''
            column += 1
            return f'<{match[1]}{match[2]} data-label="{html.escape(label, quote=True)}"{lead}>{match[3]}</{match[1]}>'
        return re.sub(r'<(td|th)([^>]*)>(.*?)</\1>', cell, row, flags=re.S)
    kind = ' data-rd-kind="stats"' if len(headers) == 7 and headers[2] == '1着率' else ''
    return '<div class="tbl-wrap rd-table-wrap"><table class="rd-table"'+kind+'><thead><tr>' + ''.join(f'<th scope="col">{html.escape(h)}</th>' for h in headers) + '</tr></thead><tbody>' + (''.join(labeled(row) for row in rows) or f'<tr><td colspan="{len(headers)}">該当する記録はありません</td></tr>') + '</tbody></table></div>'


def stats_row(label, m):
    p, n = m["places"], m["n"]
    small = '<br><small>少数例</small>' if 0 < n < 30 else ''
    return '<tr><th>' + html.escape(label) + small + '</th>' + ''.join(f'<td>{v}</td>' for v in (
        n, rate(p[0], n), rate(sum(p[:2]), n), rate(sum(p[:3]), n),
        f'{m["st"]:.2f} ({m["st_n"]})' if m["st"] is not None else '—', f'{m["f"]}/{m["l"]}')) + '</tr>'


def section(title, content, note="", fold=False):
    note_html = f'<details class="rd-help"><summary>集計条件を確認</summary><p class="sub">{html.escape(note)}</p></details>' if note else ''
    if fold:
        return f'<details class="panel rd-methods"><summary>{html.escape(title)}</summary>{content}{note_html}</details>'
    return f'<section class="panel rd-section"><h2>{html.escape(title)}</h2>{content}{note_html}</section>'


def render(toban, info, data, meta, page, venues, slugs, today_html="", extras=""):
    """Server-render a usable 1-year overview; JS adds windows, tabs and pagination."""
    esc = html.escape
    name = re.sub(r'\s+', '', str(info['name']))  # 見出し用（字間スペースを詰める。data-name は元の表記のまま）
    class_label=esc(info['class'])+'級' if info.get('class') else '級別未収録'
    w = data["windows"]["365"]
    m = w["total"]
    n, p = m["n"], m["places"]
    head = f'''<header class="rd-hero"><a class="rd-back" href="index.html">← 情報検索</a>
<div class="rd-heading"><div><span class="eyebrow">RACER DATABASE / 登録番号 {esc(toban)}</span><div class="rd-name"><h1>{esc(name)}</h1><button type="button" class="fav-btn" data-toban="{esc(toban)}" data-name="{esc(info['name'])}" aria-label="お気に入り" aria-pressed="false" hidden>☆</button></div>
<p>{(esc(unicodedata.normalize('NFKC', info['kana'])) + ' · ') if info.get('kana') else ''}{esc(info.get('branch') or '所属未確認')} · {class_label}{(' · '+str(info['ki'])+'期') if info.get('ki') else ''} · <a href="{page.u('motor.html')}">モーター相場を見る →</a></p><p class="sub">{('過去の公式記録に掲載（現在の登録状況は未確認） · ' if info.get('historical') else '')}{esc(info.get('period',''))}</p><a href="{page.u('database/index.html')}">選手データバンク →</a></div><div class="rd-official"><small>公式期別勝率</small><strong>{format(info['win'], '.2f') if info.get('win') is not None else '—'}</strong><small>{esc(info.get('period') or meta.get('roster_source', '適用期未確認'))}</small></div></div>
<p class="sub">下の1着率・連対率は、艇ろぐが保存したレースから数えた値です。</p></header>
<section class="rd-controls" aria-label="成績の表示期間"><div class="rd-period">{''.join(f'<button type="button" data-rd-window="{k}" aria-pressed="{str(k == "365").lower()}" class="{"on" if k == "365" else ""}">{label}</button>' for k,label in WINDOWS)}</div>
<p class="sub" id="rd-period-label">直近1年 · {date(w['from'])}〜{date(w['through'])}の保存分</p>
<p class="rd-fresh">データ収録：{date(meta['from'])}〜{date(meta['through'])} · 当日分は翌朝以降に反映</p></section>
<nav class="rd-tabs" aria-label="選手データのメニュー">{''.join(f'<a href="#{k}">{v}</a>' for k,v in [('overview','概要'),('course','コース・枠'),('venue','場別'),('year','年別'),('period','公式期別'),('titles','優勝戦'),('exhibition','展示'),('history','全出走結果')])}</nav>
<section class="panel nb" id="racer-memo" data-toban="{esc(toban)}" data-name="{esc(info['name'])}" hidden></section>'''
    if today_html:
        head += section('今日の出走', '<ul class="comments">'+today_html+'</ul>')
    cards = ''.join(f'<div><span>{label}</span><strong>{value}</strong><small>{note}</small></div>' for label,value,note in (
        ('出走数', f'{n:,}', '保存された出走'), ('1着率', rate(p[0],n), f'{p[0]}勝 / {n}走'),
        ('2連対率',rate(sum(p[:2]),n),f'{sum(p[:2])}回 / {n}走'),('3連対率',rate(sum(p[:3]),n),f'{sum(p[:3])}回 / {n}走')))
    overview = f'<div class="rd-summary" id="rd-summary">{cards}</div><div id="rd-overview-detail">' + overview_detail(w) + '</div>'
    panels = '<div id="overview" class="rd-panel">' + section(f'{name}の成績の概要', overview) + '</div>'
    panels += '<div id="course" class="rd-panel">' + course_detail(w, name) + '</div>'
    panels += '<div id="venue" class="rd-panel">' + section(f'{name}の場別成績', stats_table(w['venue'], lambda j: venues.get(j,{}).get('name',j), lambda j: page.u('venue/'+slugs[j]+'.html') if j in slugs else ''), '出走数が少ない場は、ぶれが大きくなります。') + '</div>'
    from .database_views import matrix
    year_places=''.join('<details class="db-term"><summary>'+esc(y)+'年 · '+str(m['n'])+'走の着順分布</summary>'+matrix(['着順','回数','割合'],[[str(i+1)+'着',str(n),rate(n,m['n'])] for i,n in enumerate(m['places'])]+[['その他',str(m['other']),rate(m['other'],m['n'])]])+'</details>' for y,m in sorted(data['years'].items(),reverse=True))
    panels += '<div id="year" class="rd-panel">' + section(f'{name}の年別成績',stats_table(data['years'],lambda y:y+'年')+year_places, '暦年ごと。最初と最後の年は全期間がそろっていないことがあります。') + '</div>'
    from .database_views import period_panel, titles_panel, official_finals_panel
    panels += '<div id="period" class="rd-panel">'+period_panel(data.get('periods',[]),meta['as_of'])+'</div>'
    panels += '<div id="titles" class="rd-panel">'+official_finals_panel(data.get('official_finals',[]))+titles_panel(data.get('finals',[]),toban,venues)+'</div>'
    panels += '<div id="exhibition" class="rd-panel">' + section('展示タイム順位別の成績',stats_table(w['exhibition'],lambda k:k+'位'), '6艇の展示タイムがそろったレースだけ。同タイムは同順位。') + '</div>'
    years = sorted(data['years'], reverse=True)
    filters = '<div class="rd-filters"><label>年<select id="rd-year"><option value="">すべて</option>' + ''.join(f'<option>{y}</option>' for y in years) + '</select></label><label>場<select id="rd-venue"><option value="">全24場</option>' + ''.join(f'<option value="{j}">{esc(v["name"])}</option>' for j,v in sorted(venues.items())) + '</select></label><label>コース<select id="rd-course"><option value="">すべて</option>'+''.join(f'<option value="{c}">{c}コース</option>' for c in range(1,7))+'</select></label></div>'
    extra_filters='<label>格付<select id="rd-grade"><option value="">すべて</option>'+''.join(f'<option value="{g}">{g}</option>' for g in ('SG','PG1','G1','G2','G3'))+'<option value="unknown">未確認</option></select></label><label>結果<select id="rd-result"><option value="">すべて</option><option value="win">1着</option><option value="fl">F・L</option><option value="final">優勝戦</option></select></label>'
    filters=filters[:-6]+extra_filters+'</div>'
    history = filters + '<p class="sub">格付は公式の開催名で確認できた分だけ。</p><p class="sub" id="rd-history-count" aria-live="polite">全期間の保存結果。最新30件を表示しています。</p>' + '<div id="rd-history-table">' + history_table(data['rows'][:30], venues, slugs, page.u('')) + '</div><div class="rd-pagination"><button id="rd-prev" type="button" hidden>← 前へ</button><span id="rd-page"></span><button id="rd-next" type="button" hidden>次へ →</button></div><noscript>JavaScriptを有効にすると、全件の絞り込みとページ送りを利用できます。</noscript>'
    panels += '<div id="history" class="rd-panel">'+section('全出走結果（保存分）',history,'決まり手はレースの勝者のもの。号機の「—」は未保存。')+'</div>'
    notes = section('データの範囲・集計方法', f'<p>収録：{date(meta["from"])}〜{date(meta["through"])}（生涯通算成績ではありません）。</p><p>1着率などは進入コースが分かった出走が分母。欠場・出遅れ返還は除き、F・失格は含めます。ST平均はF・Lと未取得を除外（括弧は件数）。F/Lは発生回数で、未消化の本数ではありません。</p><p><a href="{page.u("database/coverage.html")}">収録状況・未確認項目</a></p>', '出典：BOAT RACE公式の競走成績・期別成績。日次で保存履歴を再集計します。', fold=True)
    payload = {**data, "name": name, "venues":{j:v['name'] for j,v in venues.items()},"slugs":slugs,"root":page.u('')}
    encoded = json.dumps(payload,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')
    return head+panels+extras+notes+f'<script id="rd-data" type="application/json">{encoded}</script><script src="{page.u("racer.js")}" defer></script>'


def stats_table(groups, label, href=None):
    from .racer_views import stats_table as view
    return view(groups, label, href)


def overview_detail(w):
    from .racer_views import overview_detail as view
    return view(w)


def course_detail(w, name=''):
    from .racer_views import course_detail as view
    return view(w, name)


def history_table(rows, venues, slugs, root):
    from .racer_views import history_table as view
    return view(rows, {j: v['name'] for j, v in venues.items()},root+'database/races.html')
