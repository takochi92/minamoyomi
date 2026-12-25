"""出走表の下の「今節成績」（案3改B、2026-12-25）と、なくなった「節間」タブを指していた文言3か所。
数字は解析タブ「節間の比較」と同じ集計を使い、当日分の範囲も変えない。"""
import copy
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scraper import meeting as M, sitegen  # noqa: E402
from test_meeting import compact  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FEED = {'jcd': '23', 'start': '20261027', 'end': '20261031', 'title': 'テスト杯'}


def make_site(tmp_path, monkeypatch, day, history, feed=FEED):
    s = sitegen.Site.__new__(sitegen.Site)
    s.idx = {'date': day}
    s._meeting_feeds = [feed] if feed else []
    s._meeting_index = M.MeetingIndex(history)
    s.day_means = lambda *_: {}
    monkeypatch.setattr(sitegen, 'DATA', tmp_path)
    return s


def race(day, rno=5):
    return {'date': day, 'jcd': '23', 'rno': rno,
            'racelist': {'boats': [{'frame': f, 'toban': str(4000 + f), 'name': f'選手{f}', 'motor_no': 10 + f} for f in range(1, 7)]}}


def history():
    """1日目に2走（1R・7R）、2日目に1走（3R）。2日目は6号艇が出走なし、2号艇はF"""
    day2 = compact('20261028', 3)
    day2[11] = day2[11][:5]
    day2[11][1][4] = 'F'
    day2[11][1][5] = 'F'
    return [compact('20261027', 1), compact('20261027', 7), day2]


def test_section_shows_daily_finishes_as_chips_and_the_same_average_as_the_meeting_table(tmp_path, monkeypatch):
    s = make_site(tmp_path, monkeypatch, '20261029', history())
    r = race('20261029')
    keep = copy.deepcopy(r)
    line, sec = s.konsetsu_block('20261029', '23', r)
    assert line == ''
    doc = BeautifulSoup(sec, 'html.parser')
    box = doc.select_one('section.rl-sec.ks-sec')
    assert box.h2.get_text() == '今節成績'
    # 3日目（当日）はまだ誰も走っていないので列を出さない。日ラベルは「N日目」
    assert [th.get_text() for th in box.select('thead th')] == ['艇・選手', '1日目', '2日目', '平均展示']
    rows = box.select('tbody tr')
    assert len(rows) == 6
    one = rows[0].select('td')
    assert [c.get_text() for c in one[1].select('.ks-c')] == ['1', '1']             # 同じ日の2走は札を2枚
    assert all('w' in c['class'] for c in one[1].select('.ks-c'))                    # 1着だけ強調
    assert one[1].select_one('.ks-cs')['aria-label'] == '1日目 1着・1着'
    three = rows[2].select('td')
    assert [c.get_text() for c in three[1].select('.ks-c')] == ['3', '3'] and not three[1].select('.ks-c.w')
    two = rows[1].select('td')
    assert two[2].select_one('.ks-c')['class'] == ['ks-c', 'x', 'num'] and two[2].get_text() == 'F'
    six = rows[5].select('td')
    assert six[2].get_text() == '–'                                                   # その日に記録がない選手
    # 平均展示は「節間の比較」と同じ数字
    kw = BeautifulSoup(s.meeting_block('20261029', '23', r, sitegen.Page('race/20261029/karatsu-5.html')), 'html.parser')
    same = [tr.select_one('td[data-label="平均展示"] b').get_text() for tr in kw.select('.meeting-table tbody tr')]
    assert [tr.select_one('.ks-ex').get_text() for tr in rows] == same == ['6.71', '6.72', '6.73', '6.74', '6.75', '6.76']
    assert r == keep                                                                  # レースのデータは変えない


def test_today_counts_the_same_range_as_the_meeting_table(tmp_path, monkeypatch):
    """当日分は表示中のレース以降の結果も含む（集計の範囲は「節間の比較」のまま）"""
    s = make_site(tmp_path, monkeypatch, '20261029', history() + [compact('20261029', 9)])
    line, sec = s.konsetsu_block('20261029', '23', race('20261029', rno=5))
    assert [th.get_text() for th in BeautifulSoup(sec, 'html.parser').select('thead th')][-2:] == ['3日目', '平均展示']


def test_first_day_without_records_is_one_line_under_the_table(tmp_path, monkeypatch):
    s = make_site(tmp_path, monkeypatch, '20261027', [])
    line, sec = s.konsetsu_block('20261027', '23', race('20261027'))
    assert sec == '' and '初日のため、成績・平均展示はまだありません' in line and 'class="ks-none"' in line
    # 初日でも、先に走った選手がいれば区画を出す（まだの選手は「–」）
    first = compact('20261027', 1)
    first[11] = first[11][:2]
    s = make_site(tmp_path, monkeypatch, '20261027', [first])
    line, sec = s.konsetsu_block('20261027', '23', race('20261027'))
    rows = BeautifulSoup(sec, 'html.parser').select('tbody tr')
    assert line == '' and rows[0].select('td')[1].get_text() == '1' and rows[5].select('td')[1].get_text() == '–'
    assert rows[5].select_one('.ks-ex').get_text() == '–'


def test_nothing_without_period_records_or_racelist(tmp_path, monkeypatch):
    s = make_site(tmp_path, monkeypatch, '20261029', [])
    assert s.konsetsu_block('20261029', '23', race('20261029')) == ('', '')            # 初日以外で記録なし
    s = make_site(tmp_path, monkeypatch, '20261029', history(), feed=None)
    assert s.konsetsu_block('20261029', '23', race('20261029')) == ('', '')            # 開催期間が分からない
    s = make_site(tmp_path, monkeypatch, '20261029', history())
    assert s.konsetsu_block('20261029', '23', {'date': '20261029', 'jcd': '23', 'rno': 5}) == ('', '')


def test_seven_day_meeting_uses_compact_columns(tmp_path, monkeypatch):
    """7日間の開催の最終日は7列になる。札と列を少し詰めるしるし（many）をつける"""
    feed = {'jcd': '23', 'start': '20261019', 'end': '20261025', 'title': '7日間'}
    s = make_site(tmp_path, monkeypatch, '20261025', [compact(f'202610{d}', 1) for d in range(19, 26)], feed=feed)
    table = BeautifulSoup(s.konsetsu_block('20261025', '23', race('20261025'))[1], 'html.parser').select_one('table')
    assert table['class'] == ['ks-tbl', 'many'] and len(table.select('thead th.dh')) == 7
    s = make_site(tmp_path, monkeypatch, '20261029', history())
    assert BeautifulSoup(s.konsetsu_block('20261029', '23', race('20261029'))[1], 'html.parser').select_one('table')['class'] == ['ks-tbl']


def test_race_page_places_section_under_racelist_and_keeps_kaiseki_detail(tmp_path, monkeypatch):
    from test_sitegen import _site
    monkeypatch.setattr(sitegen.Site, 'konsetsu_block',
                        lambda self, d, jcd, race: ('<p class="ks-none">LINE</p>', '<section class="rl-sec ks-sec">SECTION</section>'))
    s, files = _site(tmp_path)
    page = files['race/20260925/kiryu-12.html']
    yoso = page[page.index('data-p="yoso"'):page.index('data-p="kaiseki"')]
    assert (yoso.index('class="rl-tbl"') < yoso.index('LINE') < yoso.index('class="rl-note') < yoso.index('</section>', yoso.index('LINE'))
            < yoso.index('SECTION') < yoso.index('id="mynote"'))
    assert page.index('id="kuwashiku"') < page.index('id="setsukan"')                 # 解析タブの「くわしく」は残す
    # 旧「節間」タブを指していた文言3か所
    assert '「節間」タブ' not in page and '今節の平均は出走表タブの「今節成績」へ。' in page
    venue = files['venue/kiryu.html']
    assert re.search(r'href="[^"]*kiryu-12[^"]*#setsukan">今節</a>', venue) and '#setsukan">節間</a>' not in venue
    guide = files['guide/tenji.html']
    assert '「節間」タブ' not in guide and '今節の平均は出走表タブの「今節成績」と解析タブの「くわしく」' in guide


def test_style_keeps_compact_table_rules():
    css = (ROOT / 'site/style.css').read_text(encoding='utf-8')
    assert '.ks-tbl{width:auto;max-width:100%;justify-self:start;' in css               # 幅は中身に合わせて左寄せ
    assert '.ks-nm{font-size:13px;line-height:1.25;color:var(--ink);white-space:normal;word-break:keep-all}' in css   # 名前は切らない
    assert 'border-radius:2px;background:var(--surface2)' in css                       # 札の角丸は2px
    assert '.ks-sec{grid-template-columns:minmax(0,1fr);' in css                        # 区画が画面より広がらない
    assert '.ks-tbl.many .ks-c{min-width:12px;padding:0 1px}' in css                    # 7日以上は札を詰める
