"""Small static landing page; interactive lists are loaded only on this page."""
from html import escape as e
import json


def date(s):
    return f'{s[:4]}/{s[4:6]}/{s[6:]}' if s else '集計待ち'


def render(page, report):
    if not report:
        return '<h1>期末A1・A2ボーダー</h1><p>公式保存データを集計しています。</p>'
    period = report['period']
    cards = []
    for tier in ('A1', 'A2'):
        b = report['borders'][tier]
        value = f'{b["win"]:.2f}' if b['win'] is not None else '—'
        if b.get('low') is not None and f'{b["low"]:.2f}' != f'{b["high"]:.2f}':
            value = f'{b["low"]:.2f}〜{b["high"]:.2f}'
        prior = f'{b["previous_official"]:.2f}' if b['previous_official'] is not None else '—'
        if b['win'] is None:value=prior
        cards.append(f'<article class="sw-border"><span>{tier} 目標勝率 <small>{"参考目安" if b["win"] is not None else "前回公式を使用"}</small></span><strong>{value}</strong>'
                     f'<small>出走条件 {90 if tier == "A1" else 80}走</small></article>')
    quality = f'<p class="sw-warning">対象期間内に公式ファイル未確認の日が{len(report["missing_days"])}日あります。欠落により数値が変わる可能性があります。</p>' if report['missing_days'] else ''
    if report.get('grade_unresolved_races'):
        quality += '<p class="sw-warning">級区分が確認できないレースがあるため、今期の試算は見送り。初期値は前回の公式ボーダーです。</p>'
    public = {k: v for k, v in report.items() if k not in {'f_period', 'f_preparing', 'new_start', 'f_players', 'fl_leave'}}
    public['players'] = [{k: v for k, v in p.items() if k != 'f'} for p in report['players']]
    payload = json.dumps(public, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    class_period = report.get('current_class_period')
    class_note = (class_period[:4] + '年' + ('前期' if class_period.endswith('-1') else '後期')) if class_period else '未確認'
    return f'''<h1>期末A1・A2ボーダー</h1>
<p class="sub">審査期限 {date(period['through'])} ／ {date(report['through'])}の結果まで</p>

<section class="sw-overview" id="border"><h2>目標勝率 <small>公式確定ではありません</small></h2>
<div class="sw-borders">{''.join(cards)}</div>
<details class="sw-method"><summary>条件・計算方法・出典</summary><p class="sw-warning">勝率だけでは決まりません（出走回数・2連対率30％・3連対率40％・事故率0.70以下など）。試算は参考名簿{report['roster_n']:,}人の20％枠。</p>{quality}<p>公式の競走成績から、SG・G1・G2と優勝戦の加点を入れて再計算。公式の勝率と一致しないことがあります。事故点は結果から分かる分だけ。A1は90走、A2は80走以上で試算し、加点が分からない走は0〜4点の幅で出します。</p>
<p><a href="https://www.boatrace.jp/owpc/pc/extra/enjoy/guide/jiten/07/y_047.html" target="_blank" rel="noopener">公式の級別基準</a> ／ <a href="https://www.boatrace.jp/owpc/pc/site/news/2025/04/42234/" target="_blank" rel="noopener">2025年5月からの改正</a> ／ <a href="https://www.boatrace.jp/owpc/pc/extra/enjoy/guide/jiten/17/y_164.html" target="_blank" rel="noopener">着順点</a></p></details></section>
<section class="panel sw-browser"><h2>あと何走・何着が必要？</h2>
<div class="sw-controls"><label>見る級<select id="sw-tier"><option>A1</option><option>A2</option></select></label><label>目標勝率<input id="sw-target" type="number" min="0" max="12" step="0.01" value="{report['borders']['A1']['win'] or report['borders']['A1']['previous_official'] or 6.3:.2f}"></label>
</div><details class="sw-method" id="sw-advanced"><summary>絞り込み・並び順</summary><div class="sw-controls"><label>絞り込み<select id="sw-scope"><option value="near">ライン±0.30</option><option value="up">上の級を目指す目安</option><option value="keep">現在同級のライン付近</option><option value="below">現在級の目安割れ</option><option value="short">出走回数が不足</option><option value="all">全選手</option></select></label><label>並び順<select id="sw-sort"><option value="desc">勝率の高い順</option><option value="asc">勝率の低い順</option><option value="near">目標に近い順</option></select></label></div></details>
<input class="sw-search" id="sw-q" type="search" aria-label="選手名・登録番号・支部で検索" placeholder="選手名・登録番号・支部で検索">
<div class="sw-condition-controls"><label>残り出走<select id="sw-mode"><option value="auto">本日の確認済み出走</option><option value="scenario">残り走数を指定（仮定）</option></select></label>
<div id="sw-scenario" hidden><label>残り走数（仮定）<input id="sw-remaining" type="number" min="1" max="12" step="1" value="2"></label>
<label>競走（仮定）<select id="sw-kind"><option value="general">一般・G3</option><option value="graded">G1・G2</option><option value="sg">SG</option></select></label>
<label class="sw-final"><input id="sw-final" type="checkbox">最後の１走は優勝戦と仮定</label></div></div>
<details class="sw-method"><summary>必要点の計算について</summary><p>現在級：{class_note}の適用級。審査対象期と級の適用期は別です。</p><p>必要点＝目標勝率×（いまの出走数＋残り走数）−いまの着順点の合計（整数に切り上げ）。今後の事故・欠場・同着は無いと仮定した目安です。</p></details>
<p class="sub" id="sw-count" aria-live="polite"></p><div class="sw-list" id="sw-list"></div><button class="btn" id="sw-more" type="button" hidden>もっと見る</button>
<noscript><p>一覧の表示には JavaScript が必要です。</p></noscript></section>
<p class="sub"><a href="{page.u('racer/index.html')}">選手・モーター検索へ戻る →</a></p>
<script id="sw-data" type="application/json">{payload}</script><script src="{page.asset('season.js')}" defer></script>'''
