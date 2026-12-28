"""スマホのナビの文字切れ（2026-12-28）：ヘッダーに backdrop-filter があると、position:fixed のナビはヘッダーを基準に置かれ、
ヘッダーの下端から上へはみ出す（iPhone は下の安全領域の分さらに上へずれて文字が半分切れる）。スマホではナビをヘッダーの中の普通の行にする。"""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / 'site' / 'style.css').read_text(encoding='utf-8')


def _mobile_blocks():
    out = []
    for m in re.finditer(r'@media\s*\(max-width:\s*720px\)\s*\{', CSS):
        i, depth = m.end(), 1
        while depth:
            depth += {'{': 1, '}': -1}.get(CSS[i], 0)
            i += 1
        out.append((m.start(), CSS[m.end():i - 1]))
    return out


def test_mobile_nav_is_in_flow_after_the_fixed_rule():
    fixed = CSS.index('.nav{position:fixed;left:0;right:0;bottom:0')
    fix = [(pos, body) for pos, body in _mobile_blocks() if re.search(r'\.nav\{[^}]*position:static', body)]
    assert fix, 'スマホでナビを普通の行にする規則がない'
    pos, body = fix[-1]
    assert pos > fixed  # 固定の規則より後ろで上書きする
    nav = re.search(r'\.nav\{([^}]*)\}', body)[1]
    assert 'overflow:visible' in nav  # 上下の文字を切らない
    assert 'safe-area-inset-bottom' not in nav  # 上に置くので下の安全領域の余白は足さない
    # ナビの裏に隠れていたロゴは出さない（見た目は今まで通り、ナビ1段）
    assert re.search(r'\.top \.brand[^{]*\{display:none', body)


def test_header_blur_is_still_present_so_the_fix_is_needed():
    # ヘッダーの backdrop-filter（固定位置の基準を作る）はそのまま。消したらナビが画面の下へ移るので、この修正と一緒に見直す
    assert re.search(r'\.top\{[^}]*backdrop-filter:blur', CSS)
