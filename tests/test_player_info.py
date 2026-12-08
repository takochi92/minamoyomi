from copy import deepcopy
import json
import re
import pytest
from scraper.player_info import build_f_report, programme_snapshots, f_page, prize_page
from scraper.prize_rankings import parse_omura, parse_queens
from scraper.season_watch import period
from scraper.sitegen import Page


def test_new_information_pages_follow_public_revision_without_a_refresh_button(tmp_path,monkeypatch):
    from datetime import datetime
    from scraper import database_sources, fl_leave, season_watch
    from scraper.sitegen import Site
    monkeypatch.setattr(database_sources,'BASE',tmp_path)
    monkeypatch.setattr(fl_leave,'published_records',lambda _: {'records':[]})
    monkeypatch.setattr(season_watch,'calendars',lambda:[])
    s=Site.__new__(Site);s.now=datetime(2026,10,27);s.idx={'updated_at':'2026-10-27T20:00'}
    s.files={};s.racers={};s.day_races={};s.player_info_pages()
    for html in s.files.values():
        assert 'data-revision="2026-10-27T20:00"' in html and 'freshness.js' in html
        block=html.split('id="page-freshness"',1)[1].split('</div>',1)[0]
        assert '<button' not in block
        assert '<div hidden id="page-freshness"' in html and 'data-fresh-status' not in block


def ranking_html(n=20):
    return '<p>期間：2026年 1月 1日～2026年10月26日</p>'+''.join(
        f'<a href="https://www.boatrace.jp/owpc/pc/data/racersearch/profile?toban={4000+i}"><i data-rank="{i}"></i><div class="racer_info"><span>確認選手{i}</span></div><div class="prizemoney">¥{10000000-i*1000:,}</div></a>' for i in range(1,n+1))


def test_official_prizes_require_complete_consistent_date_rank_and_amount():
    raw=ranking_html()
    data=parse_omura(raw,2026)
    assert data['through']=='20261026' and len(data['players'])==20
    for bad in (raw.replace('2026年10月26日','2027年10月26日'),raw.replace('¥9,999,000','不明'),ranking_html(17),raw.replace('data-rank="20"','data-rank="21"'),raw.replace('toban=4020','toban=4019')):
        with pytest.raises(ValueError):parse_omura(bad,2026)


def test_prize_page_compares_same_snapshot_and_does_not_declare_qualification():
    data=parse_omura(ranking_html(),2026)
    data['source']='https://omurakyotei.jp/special/2026grandprix/prize_ranking/'
    text=prize_page(Page('players-prizes.html'),data,'20261027',[])
    payload=json.loads(re.search(r'id="pi-data" type="application/json">(.*?)</script>',text)[1])
    assert payload['rows'][17]['gap18']==0
    assert payload['rows'][18]['gap18']==-1000
    assert '出場確定とは判断しません' in text and '2026/10/26' in text


def test_final_tally_replaces_the_age_warning_only_while_the_official_page_is_still_checked():
    # 公式の集計期間がチャレンジカップ最終日で終わった最終データ：古さの警告ではなく「集計終了」を出す
    from scraper.player_info import prize_final, hub
    data=parse_omura(ranking_html(),2026)
    data.update(source='https://omurakyotei.jp/special/2026grandprix/prize_ranking/',through='20261129',checked_at='2026-12-08T06:50:00+09:00')
    events=[{'events':[{'title':'チャレンジカップ','from':'20261124','through':'20261129','jcd':'08'},
                       {'title':'レディースチャレンジカップ','from':'20261124','through':'20261129','jcd':'08'}]}]
    assert prize_final(data,events,'20261208')
    text=prize_page(Page('players-prizes.html'),data,'20261208',events)
    assert '2026年の獲得賞金は11/29分で集計終了' in text and '7日以上経過' not in text
    assert '最終集計' in text and '集計終了時の18位ライン' in text and '現在順位' not in text
    assert '2026年の獲得賞金は11/29分で集計終了 →' in hub(Page('players.html'),data,True)
    # 集計が続いている（期間がチャレンジカップより前で止まっている）なら従来の警告のまま
    running={**data,'through':'20261120'}
    assert not prize_final(running,events,'20261208')
    text=prize_page(Page('players-prizes.html'),running,'20261208',events)
    assert '7日以上経過' in text and '集計終了' not in text and '現在順位' in text
    assert '公式掲載 2026/11/20まで →' in hub(Page('players.html'),running,False)
    # 公式ページを確認できなくなったら（確認が3日より前）、最終とは言わない
    assert not prize_final({**data,'checked_at':'2026-12-01T06:50:00+09:00'},events,'20261208')
    # 締切の当日はまだ最終とは言わない／公式日程に締切の大会が無い年も言わない
    assert not prize_final(data,events,'20261129') and not prize_final(data,[],'20261208')
    # 女子：レディースチャレンジカップより後まで公式が集計している間は最終ではない
    women={**data,'through':'20261207'}
    assert not prize_final(women,events,'20261208',True)
    assert prize_final(data,events,'20261208',True)
    assert '2026年の獲得賞金は11/29分で集計終了 →' in hub(Page('players.html'),running,False,data,True)


def test_f_snapshots_never_treat_missing_or_previous_period_f_as_zero():
    rows=[{'date':'20261027','jcd':'04','rno':1,'racelist':{'boats':[
        {'toban':'4001','f':2,'f_known':True},{'toban':'4002','f':0,'f_known':False}]}}]
    snapshots=programme_snapshots(rows,'20261027')
    assert list(snapshots)==['4001'] and snapshots['4001']['f']==2
    report={'period':period('20261027'),'f_players':[{'toban':'4002','name':'不明','events':[]}], 'f_preparing':True}
    out=build_f_report(report,snapshots,{},'20261027',{})
    assert next(r for r in out['rows'] if r['toban']=='4002')['f'] is None
    old=deepcopy(snapshots);old['4001']['date']='20260430'
    assert not build_f_report({},old,{},'20261027',{})['rows']


def test_rollover_flag_is_only_a_crosscheck_and_never_claims_unserved_leave():
    report={'period':period('20261102'),'f_period':period('20261031'),'f_preparing':False,
            'f_players':[{'toban':'4001','name':'確認選手','events':[{'date':'20261031'}]}]}
    snapshot={'4001':{'date':'20261101','jcd':'04','rno':1,'f':0}}
    data=build_f_report(report,snapshot,{},'20261102',{})
    row=data['rows'][0]
    assert row['rollover'] is True and row['rests']==[] and row['leave_state']=='unknown'
    assert row['prev_f']==1 and row['prev_last']=='20261031'
    text=f_page(Page('players-f.html'),data)
    assert '隠れF' not in text and '分けずに続けて取ります' in text
    report['f_players'][0]['current_f_known']=True
    assert not build_f_report(report,snapshot,{},'20261102',{})['rows'][0]['rollover']


def test_public_payload_escapes_html_and_leaves_keep_the_original_basis():
    rest={'toban':'4001','name':'</script><script>bad</script>','source':'https://www.boatrace-tsu.com/test.pdf','document_date':'20261026','days':30,'start':None,'end':None,'status':'snapshot_unserved'}
    data=build_f_report({}, {}, {'records':[rest]},'20261027',{})
    assert data['rows'][0]['f'] is None and data['rows'][0]['rests'][0]['start'] is None
    text=f_page(Page('players-f.html'),data)
    assert '</script><script>bad' not in text and '\\u003c/script>' in text


def queens_html(n=18):
    return '<table id="rankingtable"><caption>2026年10月24日現在</caption><tbody>'+''.join(
        f'<tr data="{4500+i}"><td class="rank"><span class="rank">{i}</span></td><td class="racer"><span class="racer">確認女子{i}</span></td><td class="shibu">東京</td><td class="money"><span class="money">{40000000-i*10000:,}</span>円</td></tr>' for i in range(1,n+1))+'</tbody></table>'


def test_queens_ranking_has_its_own_date_twelve_place_border_and_podium():
    report=parse_queens(queens_html(),2026)
    report['source']='https://www.boatrace-grandprix.jp/2026/qc/sp/ranking.php'
    text=prize_page(Page('players-prizes-women.html'),report,'20261027',[],women=True)
    data=json.loads(re.search(r'id="pi-data" type="application/json">(.*?)</script>',text)[1])
    assert data['cutoff']==12 and data['women'] is True and data['through']=='20261024'
    assert data['rows'][11]['gapBorder']==0 and data['rows'][12]['gapBorder']==-10000
    assert all(f'pi-medal-{i}' in text for i in (1,2,3))
    assert '現在の12位ライン' in text and '2026/10/24' in text
    with pytest.raises(ValueError):parse_queens(queens_html(11),2026)
    with pytest.raises(ValueError):parse_queens(queens_html().replace('2026年','2025年'),2026)


def test_served_badge_requires_explicit_current_evidence_and_no_later_f():
    document={'toban':'4001','source':'https://www.boatrace-tsu.com/cover.pdf','document_date':'20261027','status':'served_confirmed','explicit_served':True,'days':0}
    snapshots={'4001':{'date':'20261027','jcd':'09','rno':1,'f':1}}
    report={'f_players':[{'toban':'4001','last_f':'20261001','events':[]}]}
    assert build_f_report(report,snapshots,{'records':[document]},'20261027',{})['rows'][0]['leave_state']=='served'
    report['f_players'][0]['last_f']='20261028'
    assert build_f_report(report,snapshots,{'records':[document]},'20261028',{})['rows'][0]['leave_state']=='unknown'
    report['f_players'][0]['last_f']='20261001'
    snapshots['4001']['known_f_date']='20261027'
    assert build_f_report(report,snapshots,{'records':[document]},'20261027',{})['rows'][0]['leave_state']=='unknown'


def test_rest_state_is_sure_only_without_a_long_enough_break():
    """F休みは分けて取れない。必要な日数ぶん続けて休んだ時期が無ければ「未」は確実。"""
    from scraper.season_watch import rest_states
    def race(d, t, code=1):
        return [d, '04', 1, None, None, None, None, None, None, None, None, [[1, t, 1, 15, 'F' if code == 'F' else None, code]]]
    races = [race('20260601', '4001', 'F'), race('20260610', '4001'), race('20260620', '4001'), race('20261101', '4001'),  # 30日以上空く
             race('20260601', '4002', 'F'), race('20260620', '4002'), race('20260715', '4002'), race('20260801', '4002'),   # 最大24日
             race('20260601', '4003', 'F'), race('20260605', '4003', 'F'), race('20260801', '4003')]                       # F2で55日しか空かない
    out = rest_states(races, '20261115', '20260501')
    assert out['4001']['state'] == 'served_estimated' and out['4001']['rest_from'] == '20260621' and out['4001']['back'] == '20261101'
    assert out['4002']['state'] == 'served_estimated', 'Still away since August: the open gap counts'
    assert out['4003']['state'] == 'served_estimated', 'Away more than 90 days since August'
    two = rest_states(races[8:], '20261001', '20260501')
    assert two['4003']['state'] == 'unserved_sure' and two['4003']['need'] == 90, 'F2 needs 90 days in one block'
    short = rest_states(races[4:8], '20260815', '20260501')
    assert short['4002']['state'] == 'unserved_sure' and short['4002']['need'] == 30


def test_f_count_includes_results_before_the_next_programme():
    """Fのあと、まだ出走表に出ていない選手も一覧に出す。F2は結果の本数で数える。"""
    report={'period':period('20261116'),'f_period':period('20261031'),'f_preparing':False,'f_players':[],
            'players':[{'toban':'5038','name':'金田','f':[{'date':'20261105'},{'date':'20261107'}]},
                       {'toban':'4001','name':'前期','f':[]}]}
    data=build_f_report(report,{'5038':{'date':'20261106','jcd':'03','rno':1,'f':1}},{},'20261116',{})
    row=next(r for r in data['rows'] if r['toban']=='5038')
    assert row['f']==2 and row['last_f']=='20261107'
    assert not any(r['toban']=='4001' for r in data['rows'])
