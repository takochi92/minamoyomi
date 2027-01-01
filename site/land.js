/* 流入の内訳を数える（2027-01-01）。外から来た最初の1表示だけ、来た元の種類（検索・X・note・直接・その他）と
   ページの種類（トップ・オッズ・レースなど）の2つを送る。URL・リファラーそのもの・Cookie・localStorage は送らない・使わない。
   サイトの中の移動・再読み込み・戻るは数えない。送信は navigator.sendBeacon（表示を遅くしない）。 */
(function () {
  'use strict';
  // 名前は functions/api/land.js と supabase/migrations/*_page_land.sql と同じ（tests/test_land.cjs で確認）
  var SRCS = ['search', 'x', 'note', 'direct', 'other'];
  var KINDS = ['top', 'odds', 'race', 'results', 'venue', 'racer', 'motor', 'other'];
  function srcOf(ref, here, query) {
    var m = /(?:^|[?&])utm_source=([^&#]*)/.exec(query || '');
    var u = m ? decodeURIComponent(m[1]).toLowerCase() : '';
    if (u === 'x' || u === 'twitter') return 'x';
    if (u === 'note') return 'note';
    if (!ref) return 'direct';
    var host;
    try { host = new URL(ref).hostname.toLowerCase(); } catch (_) { return 'other'; }
    if (host === here) return null;   // サイトの中の移動
    if (/(^|\.)(google\.[a-z.]+|bing\.com|yahoo\.co\.jp|yahoo\.com|duckduckgo\.com|search\.brave\.com|ecosia\.org)$/.test(host)) return 'search';
    if (/(^|\.)(t\.co|x\.com|twitter\.com)$/.test(host)) return 'x';
    if (/(^|\.)note\.com$/.test(host)) return 'note';
    return 'other';
  }
  function kindOf(path) {
    var p = path.replace(/\.html$/, '');
    if (p === '/' || p === '/index') return 'top';
    if (p === '/odds') return 'odds';
    if (/^\/race\//.test(p)) return 'race';
    if (/^\/(results|races)(\/|$)/.test(p)) return 'results';
    if (/^\/venue\//.test(p)) return 'venue';
    if (/^\/racer\//.test(p)) return 'racer';
    if (/^\/motor/.test(p)) return 'motor';
    return 'other';
  }
  window.__teilogLand = { srcOf: srcOf, kindOf: kindOf, SRCS: SRCS, KINDS: KINDS };
  if (!navigator.sendBeacon || navigator.webdriver) return;
  try {
    var nav = performance.getEntriesByType ? performance.getEntriesByType('navigation')[0] : null;
    if (nav && nav.type && nav.type !== 'navigate') return;   // 再読み込み・戻る・進む
    var src = srcOf(document.referrer, location.hostname.toLowerCase(), location.search);
    if (!src) return;
    var root = window.SITE_ROOT || '/';
    navigator.sendBeacon(root + 'api/land', JSON.stringify({ src: src, kind: kindOf(location.pathname) }));
  } catch (_) {}
})();
