"""Public HTML routes, independent of Cloudflare Pages' on-disk filenames."""
import re
from urllib.parse import urljoin, urlsplit, urlunsplit


def public_url(url):
    parts = urlsplit(url)
    path = parts.path
    if path.endswith('index.html') and (path == 'index.html' or path.endswith('/index.html')):
        path = path[:-10] or '/'
    elif path.endswith('.html'):
        path = path[:-5]
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def html_links(html, page_path, site_url):
    """Normalize legacy literal links as well as links built through Page.u."""
    base = site_url + public_url('/' + page_path)

    def replace(match):
        target = match[2]
        resolved = urljoin(base, target)
        if urlsplit(resolved).netloc != urlsplit(site_url).netloc:
            return match[0]
        if not urlsplit(resolved).path.endswith('.html'):
            return match[0]
        return match[1] + public_url(resolved).removeprefix(site_url) + match[3]

    return re.sub(r'''(\s(?:href|action)=["'])([^"'?#]*\.html(?:[?#][^"']*)?)(["'])''', replace, html)


# 2026-12-27 SEO：選手ページへのリンクの文字は、字間スペースを詰めた名前にする（「桐 生 順 平」→「桐生順平」）。
# 検索される書き方と同じにするため。名前だけのリンク文字（漢字・かなと空白だけ、16字まで）に限る。data-name などの属性は変えない。
_CJK = '一-龥々〆ヵヶぁ-んァ-ヶー'
_RACER_A = re.compile(r'(<a\b[^>]*?\shref="[^"]*/racer/\d{4}(?:\.html)?(?:#[^"]*)?"[^>]*>)(.*?)(</a>)', re.S)
_NAME_ONLY = re.compile(f'[{_CJK} 　]{{2,16}}')
_PAD = re.compile(f'(?<=[{_CJK}])[ 　]+(?=[{_CJK}])')


def tight_racer_names(html):
    def text(m):
        node = m.group(2)
        core = node.strip()
        return m.group(1) + (node.replace(core, _PAD.sub('', core)) if core and _NAME_ONLY.fullmatch(core) else node)

    def anchor(m):
        return m.group(1) + re.sub(r'(^|>)([^<]+)', text, m.group(2)) + m.group(3)

    return _RACER_A.sub(anchor, html)
