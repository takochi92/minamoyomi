"""Display-only player information; never fed into betting predictions."""
import json
from datetime import datetime
from html import escape as e
from urllib.parse import urlparse
from .season_watch import period

GP_GUIDE='https://www.boatrace.jp/owsp/sp/extra/enjoy/guide/level1/l1_01_02_03.html'


def date(value):
    return f'{value[:4]}/{value[4:6]}/{value[6:8]}' if value else '未確認'


def payload(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')


def official_url(url):
    try:
        p=urlparse(url)
        return p.scheme=='https' and p.hostname in {'www.boatrace.jp','boatrace.jp','www.boatrace-tsu.com','www.boatrace-hamanako.jp','omurakyotei.jp','pic.omurakyotei.jp','www.boatrace-grandprix.jp'}
    except (TypeError,ValueError):
        return False


def programme_snapshots(races, today):
    out={};known_f={}
    for race in races:
        day=race.get('date','')
        if not re_date(day) or day>today:
            continue
        boats=(race.get('racelist') or {}).get('boats',[])
        identities={b.get('frame'):str(b.get('toban','')) for b in boats}
        if (race.get('result') or {}).get('finished'):
            for result in race['result'].get('order',[]):
                t=identities.get(result.get('frame'))
                if t and str(result.get('place','')).upper()=='F':known_f[t]=max(known_f.get(t,''),day)
        for boat in boats:
            t=str(boat.get('toban',''))
            if not (len(t)==4 and t.isdigit()) or boat.get('f_known') is not True or type(boat.get('f')) is not int:
                continue
            row={'date':day,'jcd':race['jcd'],'rno':race['rno'],'f':boat['f']}
            if t not in out or (day,row['rno'])>(out[t]['date'],out[t]['rno']):out[t]=row
    for t,day in known_f.items():
        if t in out:out[t]['known_f_date']=day
    return out


def re_date(value):
    try:
        return len(value)==8 and datetime.strptime(value,'%Y%m%d').strftime('%Y%m%d')==value
    except (ValueError,TypeError):
        return False


def build_f_report(report, snapshots, leaves, today, racers):
    current=period(today)
    histories={p['toban']:p for p in report.get('f_players',[]) if p.get('toban')}
    rests={}
    for r in leaves.get('records',[]):
        if official_url(r.get('source')):
            rests.setdefault(r['toban'],[]).append(r)
    # 今期のレース結果のF。出走表に出る前の選手も、ここで拾う
    results={str(p['toban']):[x for x in p.get('f') or [] if current['from']<=x.get('date','')<=today]
             for p in report.get('players',[]) if p.get('toban') and isinstance(p.get('f'),list)}
    results={t:v for t,v in results.items() if v}
    ids=set(histories)|set(snapshots)|set(rests)|set(results)
    rows=[]
    rollover_ready=not report.get('f_preparing',True) and report.get('period')==current
    for t in sorted(ids):
        info=racers.get(t,{})
        history=histories.get(t,{})
        snapshot=snapshots.get(t)
        if snapshot and not current['from']<=snapshot.get('date','')<=today:
            snapshot=None
        f=snapshot.get('f') if snapshot else None
        if type(f) is not int or not 0<=f<=9:
            f=None;snapshot=None
        counted=len(results.get(t,[]))
        if counted and (f is None or counted>f):
            f=counted   # 結果のFのほうが新しい（出走表の取りこみ前）
        rest=rests.get(t,[])
        if not history and not rest and not f:
            continue
        previous_events=[x for x in history.get('events',[]) if report.get('f_period',{}).get('from','')<=x.get('date','')<current['from']]
        hidden=bool(rollover_ready and f==0 and previous_events and not history.get('current_f_known'))
        pending=[r for r in rest if r.get('status') in {'scheduled','in_period','snapshot_unserved'}]
        served=[r for r in rest if r.get('status')=='served_confirmed' and r.get('explicit_served') is True and r.get('document_date','')>=max(history.get('last_f',''),(snapshot or {}).get('date','')) and (not (snapshot or {}).get('known_f_date') or snapshot['known_f_date']<r.get('document_date',''))]
        cleared=max((r.get('document_date','') for r in served),default='')
        pending_date=max((r.get('document_date','') for r in pending),default='')
        state='served' if served and cleared>pending_date else 'unserved' if pending else 'served' if served else 'unknown'
        inferred=(report.get('f_rest') or {}).get(t) or {}
        if state=='unknown' and inferred.get('state') in {'unserved_sure','served_estimated'}:
            state=inferred['state']
        row={'toban':t,'name':info.get('name') or history.get('name') or (rest[0].get('name') if rest else t),
             'kana':info.get('kana',''),'branch':info.get('branch') or history.get('branch',''),
             'f':f,'programme':snapshot,'history_count':len(history.get('events',[])),
             'last_f':max([x['date'] for x in results.get(t,[])]+[history.get('last_f','')]),'rests':rest,'rollover':hidden,'leave_state':state,
             'rest':{k:inferred.get(k) for k in ('need','rest_from','back') if inferred.get(k)},
             'prev_f':len(previous_events),'prev_last':max((x.get('date','') for x in previous_events),default='')}
        rows.append(row)
    return {'kind':'f','as_of':today,'through':report.get('through',''),'period':report.get('f_period',{}),
            'new_start':report.get('new_start',''),'preparing':report.get('f_preparing',True),'rows':rows}


CLOSING_EVENT={False:'チャレンジカップ',True:'レディースチャレンジカップ'}


def prize_final(report, events, today, women=False):
    """公式の集計期間が終わった最終データか。

    公式の掲載期間の終わりが、選出を締め切る大会（公式日程のチャレンジカップ／レディースチャレンジカップ）の
    最終日と同じで、その日が過ぎていること。加えて、直近3日以内に公式ページを確認できていること
    （確認のたびに checked_at が新しくなる。公式が変わっていない＝最新、を確かめ続けている間だけ）。"""
    through=(report or {}).get('through','')
    close=next((x['through'] for doc in events or [] for x in doc.get('events',[])
                if x.get('title')==CLOSING_EVENT[women] and x.get('through','')[:4]==str(report.get('year',''))),None) if report else None
    if not close or through!=close or today<=close:
        return False
    try:
        checked=datetime.fromisoformat(report.get('checked_at','')).strftime('%Y%m%d')
    except ValueError:
        return False
    return (datetime.strptime(today,'%Y%m%d')-datetime.strptime(checked,'%Y%m%d')).days<=3


def closed_label(report):
    t=report['through']
    return f'{report.get("year",t[:4])}年の獲得賞金は{int(t[4:6])}/{int(t[6:])}分で集計終了'


def hub(page, prizes, final=False, women=None, women_final=False):
    stamp=(closed_label(prizes) if final else f'公式掲載 {date(prizes.get("through"))}まで') if prizes else '公式データを確認中'
    women_stamp=closed_label(women) if women and women_final else '女子の賞金争いを見る'
    return f'''<h1>選手情報</h1><p class="sub">F・休み、期末勝率、年末の賞金争いをまとめて確認。</p>
<div class="pi-hub">
<a href="{page.u('players-f.html')}"><h2>F・休みの確認</h2><p>出走表のF本数・F2以上、公式記載の未消化休み、期またぎFの確認。</p><span>選手名・登録番号で検索 →</span></a>
<a href="{page.u('database/season.html')}"><h2>期末勝率・A1/A2ボーダー</h2><p>現在の参考勝率、あと何走で何点・何着が必要かを確認。</p><span>期末の条件を見る →</span></a>
<a href="{page.u('players-prizes.html')}"><h2>賞金・グランプリ</h2><p>総合ランキングと18位ライン。</p><span>{e(stamp)} →</span></a>
<a href="{page.u('players-prizes-women.html')}"><h2>女子賞金・クイーンズクライマックス</h2><p>女子ランキングと12位ライン。</p><span>{e(women_stamp)} →</span></a>
</div><p class="sub"><a href="{page.u('racer/index.html')}">通常の選手・モーター検索 →</a></p>'''


def f_page(page, data):
    return f'''<h1>F・休み</h1>
<div class="pi-controls"><input id="pi-q" type="search" placeholder="選手名・登録番号・支部" aria-label="選手を検索"></div>
<section aria-labelledby="pi-list-title"><h2 id="pi-list-title">今期のF持ち（{date(data.get("new_start"))}から）</h2>
<div class="pi-controls">
<select id="pi-filter" aria-label="しぼりこみ"><option value="f">Fあり</option><option value="f2">F2以上</option><option value="leave">休み 未</option><option value="served">休み 済</option><option value="all">すべて</option></select>
<select id="pi-sort" aria-label="ならべかえ"><option value="f">F本数が多い順</option><option value="kana">名前順</option><option value="toban">登録番号順</option></select></div>
<p class="pi-legend">休み：<b class="pi-mark pi-mark-unserved">未</b> まだ休んでいない　<b class="pi-mark pi-mark-served">済</b> 休みが終わった（<small>推</small>＝レース結果からの推定）</p>
<p id="pi-count" class="sub" role="status"></p><div id="pi-list" class="pi-list"></div><button id="pi-more" class="btn" type="button" hidden>もっと見る</button></section>
<details class="more"><summary>未・済の決め方</summary><p>F休みは、期の1本目のFで30日、2本目で60日、3本目で90日。分けずに続けて取ります。</p>
<p><b>未</b>：Fのあと、必要な日数ぶん続けてレースに出ていない時期が一度もない選手です。休みはまだ終わっていません（レース結果から確実に言えます）。公式資料に未消化とある選手も未です。</p>
<p><b>済</b>：公式資料に消化済みとある選手。<small>推</small>が付いたものは、Fのあと必要な日数ぶん続けてレースに出ていない時期がある選手です。けが・病気の欠場と区別できないので推定です。</p>
<p>F本数は、各選手のいちばん新しい出走表の数字です。前期のFは数えていません。</p>
<p class="sub">F履歴は{date(data.get('through'))}の保存結果まで。</p></details>
<script id="pi-data" type="application/json">{payload(data)}</script><script src="{page.asset('player-info.js')}" defer></script>'''


def prize_page(page, report, today, events, women=False):
    label='女子賞金・クイーンズクライマックス' if women else '賞金ランキング・グランプリ'
    theme='queens' if women else 'grand-prix'
    english='QUEENS CLIMAX' if women else 'GRAND PRIX'
    heading='クイーンズクライマックス' if women else 'グランプリ'
    year=report.get('year',today[:4])
    intro=(f'<header class="pi-finale pi-finale-{theme}"><img class="pi-finale-art" src="{page.asset("img/prizes/"+theme+"-hero.webp")}" width="1600" height="533" alt="" fetchpriority="high">'
           f'<div class="pi-finale-copy"><span class="pi-finale-eyebrow">{e(str(year))} · YEAR-END RACE</span>'
           f'<p class="pi-finale-title" aria-hidden="true">{english}</p><h1>{heading}<small>{"女子賞金ランキング" if women else "獲得賞金ランキング"}</small></h1></div>'
           '<span class="pi-finale-brand">艇ろぐ / PRIZE RANKING</span></header>'
           f'<nav class="pi-prize-tabs" aria-label="賞金ランキングの切り替え"><a href="{page.u("players-prizes.html")}"'+(' class="on" aria-current="page"' if not women else '')+'>総合・グランプリ</a><a href="'+page.u('players-prizes-women.html')+'"'+(' class="on" aria-current="page"' if women else '')+'>女子・クイーンズ</a></nav>')
    if not report:
        return intro+'<p>公式賞金ランキングを確認中です。</p>'
    rows=report.get('players',[])
    by_rank={r['rank']:r for r in rows}
    cutoff=12 if women else 18
    eighteenth=by_rank.get(cutoff,{}).get('amount')
    sixth=by_rank.get(6,{}).get('amount')
    data={'kind':'prizes','year':report['year'],'through':report['through'],'source':report['source'],'cutoff':cutoff,'women':women,
          'rows':[{**r,'gapBorder':r['amount']-eighteenth if eighteenth is not None else None,'gap18':r['amount']-eighteenth if eighteenth is not None else None,'gap6':r['amount']-sixth if sixth is not None else None} for r in rows]}
    event_name='クイーンズクライマックス' if women else 'グランプリ'
    event=next((x for doc in events for x in doc.get('events',[]) if x.get('title')==event_name and x['from'][:4]==str(report['year'])),None)
    venue={'24':'大村','12':'住之江'}.get((event or {}).get('jcd'),'')
    schedule=(f'<p class="sub">{date(event["from"])}〜{date(event["through"])} ／ {venue}</p>' if event else '')
    age=(datetime.strptime(today,'%Y%m%d')-datetime.strptime(report['through'],'%Y%m%d')).days
    final=prize_final(report,events,today,women)
    # 集計が終わった最終データは古さの警告ではなく、集計終了の事実を出す
    warning='' if final or age<=7 else '<p class="pi-note">公式掲載日から7日以上経過しています。最新の選出発表も確認してください。</p>'
    period=(f'{e(closed_label(report))}（{CLOSING_EVENT[women]}最終日まで・{date(report["from"])}〜{date(report["through"])}の公式掲載分）。' if final else
            f'{report["year"]}年 ／ {date(report["from"])}〜{date(report["through"])}の公式掲載分。日次で確認します。')
    now_label='最終集計' if final else '現在順位'
    line_label=f'集計終了時の{cutoff}位ライン' if final else f'現在の{cutoff}位ライン'
    source=(f'<a href="{e(report["source"],quote=True)}" target="_blank" rel="noopener">公式賞金ランキング ↗</a>' if official_url(report.get('source')) else '出典確認中')
    selection=(f'<details class="more pi-selection"><summary>{event_name}の出場条件</summary>'
               f'<p>本戦はチャレンジカップ・レディースチャレンジカップ終了時点の女子賞金上位12人です。重賞優勝による優先枠ではありません。併設のシリーズ戦は別にあります。</p>' if women else
               '<details class="more pi-selection"><summary>グランプリの出場条件</summary><p>本戦はチャレンジカップ終了時点の賞金上位18人です。周年・G1優勝による優先枠ではありません。</p>')
    selection+=('<p>周年などのG1優勝者が選出対象になるのは、ボートレースクラシックなど別の大会です。対象期間・出場資格は各大会の公式発表で確認します。</p>'
                '<p><a href="https://www.boatrace.jp/owpc/pc/data/record/list?category=3000" target="_blank" rel="noopener">公式クイーンズ基準</a> ／ '
                f'<a href="{GP_GUIDE}" target="_blank" rel="noopener">公式グランプリ基準</a> ／ '
                '<a href="https://www.boatrace.jp/owpc/pc/extra/enjoy/guide/jiten/30/y_143.html" target="_blank" rel="noopener">公式クラシック基準</a></p></details>')
    podium=('<section class="pi-leaders"><div class="pi-leaders-heading"><h2>賞金ランキング TOP 3</h2><span>'+now_label+'</span></div><div class="pi-podium">'
            +''.join(f'<a class="pi-medal pi-medal-{r["rank"]}" href="{page.u("racer/"+r["toban"]+".html")}" aria-label="賞金{r["rank"]}位 {e(r["name"])} {r["amount"]:,}円">'
                     f'<span class="pi-rank-metal pi-metal-{r["rank"]}" aria-hidden="true"><span>{r["rank"]}</span></span>'
                     f'<small class="pi-leader-label">{("GOLD","SILVER","BRONZE")[r["rank"]-1]} <span>／ {r["rank"]}位</span></small>'
                     f'<strong>{e(r["name"])}</strong><b class="num">{r["amount"]:,}<small>円</small></b></a>' for r in rows if r['rank']<=3)
            +'</div></section>')
    border=by_rank.get(cutoff);next_player=by_rank.get(cutoff+1)
    border_card=(f'<section class="pi-border-summary"><span>{event_name}・{line_label}</span><strong>{border["amount"]:,}円</strong><p>{e(border["name"])} ／ {cutoff+1}位との差 {border["amount"]-next_player["amount"]:,}円</p><small>賞金順の参考ライン・出場確定ではありません</small>{schedule}</section>' if border and next_player else '')
    return intro+f'''<p class="sub">{period}</p>{warning}
{podium}{border_card}<p class="pi-line-legend">賞金順で現在ライン内か、ラインまでいくらかを表示します。</p>{selection}
<div class="pi-controls"><input id="pi-q" type="search" placeholder="選手名・登録番号" aria-label="賞金ランキングの選手を検索"><select id="pi-filter" aria-label="賞金順位の絞り込み"><option value="all">掲載順位すべて</option><option value="border">{cutoff}位前後（{cutoff-5}〜{cutoff+6}位）</option><option value="top18">上位{cutoff}位</option>{'' if women else '<option value="top6">上位6位</option>'}</select></div>
<details class="more"><summary>集計・出典</summary><p>差額は同じ掲載時点の{cutoff}位との比較です。最終ボーダーの予測額ではありません。掲載順位だけで出場確定とは判断しません。出場資格・欠場を含む正式発表を優先します。</p><p class="sub">{source}</p></details>
<p id="pi-count" class="sub" role="status"></p><div id="pi-list" class="pi-list"></div><button id="pi-more" class="btn" type="button" hidden>もっと見る</button>
<script id="pi-data" type="application/json">{payload(data)}</script><script src="{page.asset('player-info.js')}" defer></script>'''
