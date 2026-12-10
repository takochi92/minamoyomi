/* トップページの直帰・滞在を数える（1表示につき1回だけ送る）。
   送るのは 10秒いたか・50%までスクロールしたか・レースページへのリンクを押したか、の3つだけ。
   Cookie・localStorage は使わない。送信は navigator.sendBeacon（表示を遅くしない）。 */
(function () {
  'use strict';
  if (!navigator.sendBeacon) return;
  var root = window.SITE_ROOT || '/';
  var state = { stayed_10s: false, scrolled_50pct: false, clicked_race: false };
  var sent = false;
  setTimeout(function () { state.stayed_10s = true; }, 10000);
  function onScroll() {
    var d = document.documentElement, h = Math.max(d.scrollHeight, document.body ? document.body.scrollHeight : 0);
    if (h > 0 && (window.scrollY + window.innerHeight) / h >= 0.5) {
      state.scrolled_50pct = true;
      window.removeEventListener('scroll', onScroll);
    }
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  function onClick(ev) {
    var a = ev.target && ev.target.closest ? ev.target.closest('a[href]') : null;
    if (!a) return;
    try {
      var u = new URL(a.getAttribute('href'), location.href);
      if (u.origin === location.origin && /^\/race\//.test(u.pathname)) state.clicked_race = true;
    } catch (_) {}
  }
  document.addEventListener('click', onClick, true);
  document.addEventListener('auxclick', onClick, true);
  function send() {
    if (sent) return;
    sent = true;
    try {
      navigator.sendBeacon(root + 'api/dwell', JSON.stringify({ page: '/', stayed_10s: state.stayed_10s,
        scrolled_50pct: state.scrolled_50pct, clicked_race: state.clicked_race }));
    } catch (_) {}
  }
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'hidden') send(); });
  window.addEventListener('pagehide', send);
})();
