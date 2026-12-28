"""スマホのナビの文字切れ（2026-12-28）：ヘッダーに backdrop-filter があると、position:fixed のナビはヘッダーを基準に置かれ、
ヘッダーの下端から上へはみ出す（iPhone は下の安全領域の分さらに上へずれて文字が半分切れる）。スマホではナビをヘッダーの中の普通の行にする。
2回目（同日10時、実機 iPhone で上下が切れたまま）：ヘッダーを不透明・ぼかしなしにし、上の安全領域はヘッダーの中の余白にする。"""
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
    # PC のヘッダーの backdrop-filter はそのまま。スマホはナビを普通の行にしたうえで、ぼかしを外す（下の iOS のテスト）
    assert re.search(r'\.top\{[^}]*backdrop-filter:blur', CSS)


def _mobile_top_rule():
    rules = [(pos, re.search(r'(?<![\w.-])\.top\{([^}]*)\}', body)) for pos, body in _mobile_blocks()]
    rules = [(pos, m[1]) for pos, m in rules if m]
    assert rules, 'スマホのヘッダー（.top）の規則がない'
    return rules[-1]


def test_mobile_header_is_opaque_without_blur_for_ios_status_bar():
    # 実機 iPhone（2026-12-28 10時）：iOS 26 の Safari は、上端に不透明で backdrop-filter のない sticky/fixed の要素が
    # あるときだけ、その色で画面上の帯を塗る。ないと帯のあたりをぼかし、ナビの文字が上下に切れて見える
    pos, top = _mobile_top_rule()
    decl = dict(d.split(':', 1) for d in top.split(';') if ':' in d)
    assert decl.get('backdrop-filter') == 'none' and decl.get('-webkit-backdrop-filter') == 'none'
    assert re.fullmatch(r'#[0-9A-Fa-f]{6}', decl.get('background', '')), '背景は透けない色（#rrggbb）にする'
    # 後から来る .top の規則で、透ける背景やぼかしに戻されていない
    later = CSS[pos:]
    assert not re.search(r'(?<![\w.-])\.top\{[^}]*(?:backdrop-filter:blur|background:rgba)', later)
    # トップ（body.home）の色も透けない
    homes = re.findall(r'--h-bar:([^;}]+)', CSS)
    assert homes and all(re.fullmatch(r'#[0-9A-Fa-f]{6}', h.strip()) for h in homes)


def test_mobile_header_keeps_safe_area_inside_instead_of_moving_down():
    # 上の安全領域は、ヘッダーを下げる top ではなく、ヘッダーの中の余白にする。止まったときの下端の位置は同じで、
    # 安全領域の値がいくつでも（0 でも、途中で変わっても）ナビはその下、帯の後ろはヘッダーの色になる
    base = CSS.index('position:sticky;top:env(safe-area-inset-top,0px)')
    pos, top = _mobile_top_rule()
    assert pos > base
    decl = dict(d.split(':', 1) for d in top.split(';') if ':' in d)
    assert decl.get('top') == '0'
    assert decl.get('padding-top') == 'env(safe-area-inset-top,0px)'
