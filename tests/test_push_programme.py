import json
from scraper.sitegen import Site


def test_cancelled_venues_and_races_are_not_notified():
    s=Site.__new__(Site)
    s.idx={'date':'20261027','venues':[
        {'jcd':'01','cancelled':True,'races':[{'rno':1,'deadline':'12:00'}]},
        {'jcd':'03','races':[{'rno':1,'deadline':'12:00','cancelled':True},{'rno':2,'deadline':'13:00'}]}]}
    files={};s.put=lambda p,v:files.__setitem__(p,v)
    s.fav_today({'1234':[('20261027','01',1,1),('20261027','03',1,4),('20261027','03',2,6)]})
    rows=json.loads(files['fav-today.json'])['racers']['1234']
    assert len(rows)==1 and rows[0][1]==2 and rows[0][4]==6


def test_absent_boats_are_not_in_today_or_the_morning_push(tmp_path, monkeypatch):
    """欠場（出走表・直前情報の is-miss、結果の「欠」）は「今日の出走」と朝の通知に入れない"""
    import scraper.sitegen as sg
    d=tmp_path/'races'/'20261214';d.mkdir(parents=True)
    boats=[{'frame':f,'toban':str(1000+f)} for f in range(1,7)]
    boats[1]['absent']=True                                             # 2号艇：出走表で欠場
    (d/'0101.json').write_text(json.dumps({'racelist':{'boats':boats},'before':{'boats':[{'frame':3,'absent':True}]}}),encoding='utf-8')
    (d/'0102.json').write_text(json.dumps({'racelist':{'boats':[dict(b,absent=False) for b in boats]},
                                           'result':{'order':[{'frame':4,'place':'欠'}]}}),encoding='utf-8')
    monkeypatch.setattr(sg,'DATA',tmp_path)
    s=Site.__new__(Site)
    s.idx={'date':'20261214','venues':[{'jcd':'01','races':[{'rno':1,'deadline':'12:00'},{'rno':2,'deadline':'12:30'}]}]}
    today=s.today_entries()
    assert [x[2] for x in today['1002']]==[2] and [x[2] for x in today['1003']]==[2] and [x[2] for x in today['1004']]==[1]
    assert [x[2] for x in today['1001']]==[1,2]
    files={};s.put=lambda p,v:files.__setitem__(p,v)
    s.fav_today(today)
    feed=json.loads(files['fav-today.json'])['racers']
    assert [r[1] for r in feed['1002']]==[2] and [r[1] for r in feed['1004']]==[1]
