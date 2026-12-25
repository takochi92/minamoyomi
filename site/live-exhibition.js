/* 展示の速報（2026-12-25）。
   静的ページにまだ展示がない今日のレースだけで動く（sitegen が window.__RACE__.live_ex を立てたときだけ）。
   Supabase の表 live_exhibition を、公開キーで「読むだけ」。Realtime は Postgres Changes だけを聞く（Broadcast は聞かない：
   公開チャンネルはだれでも送れるため）。届いた値は範囲を確かめてから、展示タブ・水面気象・要約帯に「足す」だけ。
   静的の表示は消さない。つながらない・データが無いときは、今の静的表示のまま。予想・買い目・バフは変えない。 */
(function (root) {
  'use strict';
  var BOAT = { 1: ['#F4F6F8', '#1B1B1B'], 2: ['#23272B', '#FFFFFF'], 3: ['#E0362C', '#FFFFFF'],
               4: ['#2566D0', '#FFFFFF'], 5: ['#F2D231', '#1B1B1B'], 6: ['#2E9D4E', '#FFFFFF'] };
  var OPEN = 25 * 60000, CLOSE = 3 * 60000, BEAT = 25000;

  function num(v, lo, hi) { return typeof v === 'number' && isFinite(v) && v >= lo && v <= hi; }
  function opt(v, lo, hi) { return v === null || v === undefined ? null : (num(v, lo, hi) ? v : undefined); }

  // 表の1行を確かめて、表示に使う形にする。おかしな値が1つでもあれば null（何も表示しない）
  function clean(row, key) {
    if (!row || typeof row !== 'object' || row.race_key !== key || !Array.isArray(row.boats)) return null;
    var boats = [], frames = {}, se = [], courses = {}, seFrames = {}, wx = {};
    for (var i = 0; i < row.boats.length; i++) {
      var b = row.boats[i];
      if (!b || !num(b.frame, 1, 6) || b.frame % 1 || frames[b.frame]) return null;
      var t = opt(b.exhibit_time, 5.5, 8.5), tilt = opt(b.tilt, -1, 3.5);
      if (t === undefined || tilt === undefined) return null;
      frames[b.frame] = 1; boats.push({ frame: b.frame, t: t, tilt: tilt });
    }
    var list = Array.isArray(row.start_exhibition) ? row.start_exhibition : [];
    if (list.length > 6) return null;
    for (var j = 0; j < list.length; j++) {
      var x = list[j];
      if (!x || !num(x.course, 1, 6) || x.course % 1 || courses[x.course] || !num(x.frame, 1, 6) || x.frame % 1 || seFrames[x.frame]) return null;
      var st = opt(x.st, -1, 1.5), flag = x.flag || '';
      if (st === undefined || ['', 'F', 'L'].indexOf(flag) < 0) return null;
      courses[x.course] = seFrames[x.frame] = 1; se.push({ course: x.course, frame: x.frame, st: st, flag: flag });
    }
    var w = row.weather;
    if (w && typeof w === 'object') {
      if (typeof w.as_of === 'string' && /^\d{1,2}:\d{2}$/.test(w.as_of)) wx.as_of = w.as_of;
      if (typeof w.weather === 'string' && /^[぀-ヿ一-鿿]{1,6}$/.test(w.weather)) wx.weather = w.weather;
      [['wind_speed', 0, 40], ['wave_cm', 0, 200], ['air_temp', -20, 45], ['water_temp', -5, 40]].forEach(function (k) {
        if (num(w[k[0]], k[1], k[2])) wx[k[0]] = w[k[0]];
      });
    }
    var timed = boats.filter(function (b) { return b.t !== null; });
    if (!timed.length) return null;
    return { boats: boats, se: se, wx: wx, complete: timed.length === boats.length && se.length >= boats.length };
  }

  // 速い順の順位（同じタイムは同じ順位。sitegen の oriten_block と同じ数え方）
  function ranks(boats) {
    var vals = boats.filter(function (b) { return b.t !== null; }).map(function (b) { return b.t; }).sort(function (a, b) { return a - b; });
    var out = {};
    boats.forEach(function (b) { out[b.frame] = b.t === null ? null : vals.indexOf(b.t) + 1; });
    return out;
  }

  function stLabel(st, flag) {
    if (st === null) return flag === 'L' ? 'L' : '-';
    var s = Math.abs(st).toFixed(2).replace('0.', '.');
    return st < 0 || flag === 'F' ? 'F' + s : s;
  }
  function pyFloat(v) { return v % 1 === 0 ? v.toFixed(1) : String(v); }   // Python の str(float) と同じ見え方（4.0 など）

  // スタート展示の図（sitegen の slit_block と同じ寸法。艇の絵は公開済みの img/slit-boat-N.svg を置く）
  function slitSvg(se, ex, boatsRoot) {
    var W = 420, ROW = 54, TOP = 36, SLIT = 282, K = 350, H = TOP + 6 * ROW + 8, rows = '';
    se.slice().sort(function (a, b) { return a.course - b.course; }).forEach(function (x, i) {
      var y = TOP + i * ROW, c = BOAT[x.frame] || ['#888', '#fff'], nose, lab, col;
      if (x.st === null) { nose = SLIT - 190; lab = stLabel(null, x.flag); col = '#FF4D4D'; }
      else { nose = SLIT - x.st * K; lab = stLabel(x.st, x.flag); col = x.st < 0 || x.flag === 'F' ? '#FF4D4D' : 'var(--ink)'; }
      nose = Math.max(172, Math.min(W - 64, nose));
      var et = ex[x.frame];
      rows += '<g><rect x="0" y="' + y + '" width="' + W + '" height="' + ROW + '" fill="' + (i % 2 ? 'rgba(255,255,255,.025)' : 'transparent') + '"/>' +
        '<path d="M40 ' + (y + ROW - 1) + ' H' + (SLIT - 6) + '" stroke="#8bd1df" stroke-opacity=".13" stroke-width=".7" stroke-dasharray="3 7"/>' +
        '<rect x="8" y="' + (y + 14) + '" width="26" height="26" rx="7" fill="' + c[0] + '" stroke="rgba(255,255,255,.32)"/>' +
        '<text x="21" y="' + (y + 33) + '" text-anchor="middle" font-size="16" font-weight="800" fill="' + c[1] + '">' + x.course + '</text>' +
        '<image href="' + boatsRoot + 'slit-boat-' + x.frame + '.svg" x="' + (nose - 165).toFixed(1) + '" y="' + (y - 8) + '" width="180" height="70"/>' +
        '<text x="' + (W - 12) + '" y="' + (y + 24) + '" text-anchor="end" font-size="17" font-weight="800" fill="' + col + '" class="num">' + lab + '</text>' +
        (et ? '<text x="' + (W - 12) + '" y="' + (y + 40) + '" text-anchor="end" font-size="10" fill="var(--ink2)">展示 ' + String(et) + '</text>' : '') + '</g>';
    });
    return '<svg viewBox="0 0 ' + W + ' ' + H + '" width="100%" role="img" aria-label="スタート展示のスリット" style="display:block;max-width:600px">' +
      '<defs><linearGradient id="liveSlitWater" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#0b2634"/><stop offset=".55" stop-color="#12394a"/><stop offset="1" stop-color="#0b202d"/></linearGradient>' +
      '<linearGradient id="liveSlitLine" x1="0" y1="0" x2="1" y2="0"><stop stop-color="#ffd978" stop-opacity=".55"/><stop offset=".5" stop-color="#fff0b2"/><stop offset="1" stop-color="#e4a93e" stop-opacity=".65"/></linearGradient></defs>' +
      '<rect x="0" y="0" width="' + W + '" height="' + H + '" rx="13" fill="url(#liveSlitWater)"/>' +
      '<path d="M42 24 V' + (H - 10) + ' M' + SLIT + ' 24 V' + (H - 10) + '" stroke="#a9e3ed" stroke-opacity=".16" stroke-width="1"/>' +
      '<text x="21" y="22" text-anchor="middle" font-size="10" fill="#b5c9d0">コース</text>' +
      '<text x="' + SLIT + '" y="22" text-anchor="middle" font-size="10" font-weight="700" fill="#ffe3a0">スタートライン</text>' +
      '<text x="' + (W - 12) + '" y="22" text-anchor="end" font-size="10" fill="#b5c9d0">ST / 展示</text>' + rows +
      '<line x1="' + (SLIT - 3) + '" y1="' + (TOP - 5) + '" x2="' + (SLIT - 3) + '" y2="' + (H - 7) + '" stroke="url(#liveSlitLine)" stroke-width="2"/>' +
      '<line x1="' + (SLIT + 3) + '" y1="' + (TOP - 5) + '" x2="' + (SLIT + 3) + '" y2="' + (H - 7) + '" stroke="#ffd978" stroke-opacity=".38" stroke-width="1"/></svg>';
  }

  // 届いた値をページに足す（何度呼んでもよい）
  function apply(doc, d) {
    var tab = doc.querySelector('.tabp[data-p="tenji"]') || doc;
    var rk = ranks(d.boats), byFrame = {};
    d.boats.forEach(function (b) { byFrame[b.frame] = b; });
    tab.querySelectorAll('table.t-ori tbody tr').forEach(function (tr) {
      var bt = tr.querySelector('.bt'), f = bt && Number(bt.textContent), b = byFrame[f];
      var td = tr.querySelector('td[data-label="展示タイム"]');
      if (!b || b.t === null || !td) return;
      var r = rk[f], cls = r === 1 ? 'best' : r === 2 ? 'second' : r >= 5 ? 'sub' : '';
      td.className = 'r num' + (cls ? ' ' + cls : '');
      var v = td.querySelector('.ex-value'), s = td.querySelector('.ex-rank');
      if (v) v.textContent = b.t.toFixed(2);
      if (s) s.textContent = ' ' + r + '位';
    });
    tab.querySelectorAll('table.t-ex tbody tr').forEach(function (tr) {   // 普段との比較／チルト（sitegen と同じ +0.0 の書き方）
      var bt = tr.querySelector('.bt'), b = byFrame[bt && Number(bt.textContent)], td = tr.querySelector('td[data-label="チルト"]');
      if (b && b.tilt !== null && td) td.textContent = (b.tilt >= 0 ? '+' : '') + b.tilt.toFixed(1);
    });
    var status = doc.getElementById('live-ex-status');
    if (status) { status.textContent = '展示は先に表示しています（AI予想への反映は次の更新）。'; status.hidden = false; }
    doc.querySelectorAll('[data-live-ex-wait]').forEach(function (n) { n.hidden = true; });
    var slot = doc.getElementById('live-ex-slit');
    if (slot && d.se.length === 6 && !slot.getAttribute('data-filled')) {
      var ex = {};
      d.boats.forEach(function (b) { if (b.t !== null) ex[b.frame] = b.t; });
      var link = slot.getAttribute('data-st-link');
      slot.innerHTML = '<section class="panel slit"><h2>スタート展示 <small>艇の位置＝スタートの早さ（右ほど早い）</small></h2>' +
        slitSvg(d.se, ex, slot.getAttribute('data-boats-root') || '') +
        '<details class="more"><summary>くわしく</summary><p>黄色い線がスタートライン。展示（本番前のリハーサル）で線を越えるのが早かった艇ほど右にいます。赤字のFは展示でのフライング（本番ではありません）。</p></details>' +
        (link && /^[\w./-]+$/.test(link) ? '<p style="margin:0"><a href="' + link + '">本番STの目安・当地／今節の参考を見る →</a></p>' : '') + '</section>';
      slot.setAttribute('data-filled', '1');
      slot.hidden = false;
    }
    var unit = { wind_speed: 'm', wave_cm: 'cm', air_temp: '℃', water_temp: '℃' };
    Object.keys(d.wx).forEach(function (k) {
      doc.querySelectorAll('[data-wx="' + k + '"]').forEach(function (n) {
        n.textContent = typeof d.wx[k] === 'number' ? pyFloat(d.wx[k]) + (unit[k] || '') : d.wx[k];
      });
    });
    var tabBtn = doc.querySelector('.rtabs button[data-t="tenji"] small');
    if (tabBtn) tabBtn.parentNode.removeChild(tabBtn);
    var facts = doc.querySelector('.sumband .sb-facts');
    if (facts && !facts.querySelector('.sb-live')) {
      var chip = doc.createElement('span');
      chip.className = 'sb-live';
      chip.textContent = '展示 ';
      var b2 = doc.createElement('b'); b2.textContent = '速報あり'; chip.appendChild(b2);
      facts.appendChild(chip);
    }
  }

  var api = { clean: clean, ranks: ranks, stLabel: stLabel, slitSvg: slitSvg, apply: apply };
  root.TeiLiveEx = api;

  var doc = root.document, R = root.__RACE__, C = ((root.SITE_CONFIG || {}).account) || {};
  if (!doc || !R || !R.live_ex || !C.url || !C.publishableKey || !root.WebSocket || !root.fetch) return;
  if (!/^https:\/\/[a-z0-9]+\.supabase\.co$/.test(C.url) || !/^\d{8}$/.test(R.date) || !/^\d{2}$/.test(R.jcd) || !/^\d{1,2}:\d{2}$/.test(R.deadline || '')) return;
  var key = R.date + '-' + R.jcd + '-' + ('0' + R.rno).slice(-2);
  var dl = Date.parse(R.date.slice(0, 4) + '-' + R.date.slice(4, 6) + '-' + R.date.slice(6) + 'T' + ('0' + R.deadline).slice(-5) + ':00+09:00');
  var restUrl = C.url + '/rest/v1/live_exhibition?race_key=eq.' + key + '&select=race_key,boats,start_exhibition,weather';
  var wsUrl = C.url.replace('https://', 'wss://') + '/realtime/v1/websocket?apikey=' + encodeURIComponent(C.publishableKey) + '&vsn=1.0.0';
  var s = { ws: null, beat: null, ref: 0, done: false, tries: 0, polling: false, timer: null, gone: false };

  function got(row) {
    var d = clean(row, key);
    if (!d || s.done) return;
    try { apply(doc, d); } catch (e) { return; }
    if (d.complete) finish();
  }
  function readOnce() {
    return root.fetch(restUrl, { headers: { apikey: C.publishableKey, Accept: 'application/json' }, cache: 'no-store' }).then(function (r) {
      if (r.status === 404 || r.status === 400) { s.gone = true; finish(); return []; }   // 表がまだ無い：なにもしない
      return r.ok ? r.json() : [];
    }).then(function (rows) { if (Array.isArray(rows) && rows[0]) got(rows[0]); }).catch(function () {});
  }
  function closeWs() {
    if (s.beat) { root.clearInterval(s.beat); s.beat = null; }
    var ws = s.ws; s.ws = null;
    if (ws) { ws.onclose = ws.onmessage = ws.onerror = null; try { ws.close(); } catch (e) {} }
  }
  function finish() { s.done = true; closeWs(); if (s.timer) root.clearTimeout(s.timer); }
  function later(fn, ms) { if (s.timer) root.clearTimeout(s.timer); s.timer = root.setTimeout(fn, ms); }
  function poll() {   // Realtime が使えないとき：30秒おきに1回だけ読む（締切3分後まで）
    s.polling = true;
    if (s.done || Date.now() > dl + CLOSE) return finish();
    if (!doc.hidden) readOnce();
    later(poll, 30000);
  }
  function retry() {
    closeWs();
    if (s.done) return;
    s.tries++;
    if (s.tries > 3) return poll();
    later(start, 5000 * Math.pow(2, s.tries - 1));
  }
  function connect() {
    var ws;
    try { ws = new root.WebSocket(wsUrl); } catch (e) { return retry(); }
    s.ws = ws;
    var joinRef = String(++s.ref);
    ws.onopen = function () {
      var filter = 'race_key=eq.' + key;
      ws.send(JSON.stringify({ topic: 'realtime:live-ex-' + key, event: 'phx_join', ref: joinRef, join_ref: joinRef, payload: {
        config: { broadcast: { self: false }, presence: { key: '' }, private: false, postgres_changes: [
          { event: 'INSERT', schema: 'public', table: 'live_exhibition', filter: filter },
          { event: 'UPDATE', schema: 'public', table: 'live_exhibition', filter: filter }] },
        access_token: C.publishableKey } }));
      s.beat = root.setInterval(function () {
        try { ws.send(JSON.stringify({ topic: 'phoenix', event: 'heartbeat', payload: {}, ref: String(++s.ref) })); } catch (e) {}
      }, BEAT);
    };
    ws.onmessage = function (ev) {
      var m;
      try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (m.event === 'phx_reply' && m.ref === joinRef) {
        if (m.payload && m.payload.status === 'ok') { s.tries = 0; readOnce(); } else retry();
      } else if (m.event === 'system' && m.payload && m.payload.status === 'error') {
        closeWs(); poll();                       // 購読できない（設定前など）：読むだけに切り替える
      } else if (m.event === 'postgres_changes') {
        got(m.payload && m.payload.data && m.payload.data.record);
      } else if (m.event === 'phx_error' || m.event === 'phx_close') {
        retry();
      }
    };
    ws.onclose = function () { if (!s.done) retry(); };
  }
  function start() {
    if (s.done || s.polling) return;
    var now = Date.now();
    if (now > dl + CLOSE) return finish();
    if (now < dl - OPEN) return later(start, Math.min(dl - OPEN - now, 2147483000));
    if (doc.hidden || s.ws) return;
    connect();
    later(function () { finish(); }, dl + CLOSE - now);   // 締切3分後に切る
  }
  doc.addEventListener('visibilitychange', function () {
    if (doc.hidden) { closeWs(); if (!s.polling && !s.done) later(start, Math.max(0, dl - OPEN - Date.now())); }
    else if (!s.done) { if (s.polling) readOnce(); else { s.tries = 0; start(); } }
  });
  start();
})(this);
