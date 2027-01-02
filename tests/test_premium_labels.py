"""プレミアムの表示から「立ち上がり」を外した（2027-01-01 本人判断：結果との相関が見えなかった）。計算とデータは残す。"""
import re
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / 'site'


def _arr(text, name):
    return re.findall(r"'([^']+)'", re.search(rf"var {name} = \[([^\]]*)\]", text)[1])


def test_race_tab_and_mynote_show_four_grades_without_tachiagari():
    for f, lab in (('premium-gate.js', 'raceLabels'), ('premium.js', 'labels')):
        s = (SITE / f).read_text(encoding='utf-8')
        assert _arr(s, 'metrics') == ['exhibition', 'straight', 'turn', 'overall'], f
        assert _arr(s, lab) == ['展示', '伸び', 'まわり足', '総評'], f
        assert '立ち上がり' not in s.split('var metrics')[1], f


def test_acceleration_is_still_calculated():
    from scraper import premium_motor
    src = Path(premium_motor.__file__).read_text(encoding='utf-8')
    assert 'for metric in ("turn", "acceleration", "overall")' in src


def test_premium_page_sample_image_matches_four_grades():
    """/premium の見本画像（撮り直し 2027-01-01）：代替テキストに立ち上がりがなく、width・height が画像の実寸と同じ"""
    import re
    from PIL import Image
    root = SITE.parent
    src = (root / 'scraper' / 'sitegen.py').read_text(encoding='utf-8')
    tag = re.search(r'<img src="\{page\.u\(\'img/premium-motor\.webp\'\)\}"[^>]*>', src)[0]
    assert '立ち上がり' not in tag and '展示・伸び・まわり足・総評' in tag
    w, h = (int(re.search(rf'{k}="(\d+)"', tag)[1]) for k in ('width', 'height'))
    assert Image.open(root / 'site' / 'img' / 'premium-motor.webp').size == (w, h)
