// 艇ろぐプレミアムのパスワードゲート（画面）。照合と Cookie はサーバー（/api/premium/*）で行う。
// 未認証の間は数字を一切出さない。マイノート（Googleログイン）とは別物。
(function () {
  'use strict';
  var roots = document.querySelectorAll('[data-premium-gate]');
  if (!roots.length) return;
  var state = null, waiting = null;
  // 立ち上がり（acceleration）は表示だけ外した（2027-01-01 本人判断：結果との相関が見えなかった）。計算とデータは残す
  var metrics = ['exhibition', 'straight', 'turn', 'overall'];
  var raceLabels = ['展示', '伸び', 'まわり足', '総評'];
  var marketKeys = ['exhibition', 'straight', 'turn', 'overall'];
  var marketLabels = ['展示', '直線', 'まわり足', '総合'];

  function el(tag, text, cls) {
    var x = document.createElement(tag);
    if (text !== undefined && text !== null) x.textContent = text;
    if (cls) x.className = cls;
    return x;
  }
  function api(path, options) {
    return fetch('/api/premium/' + path, Object.assign({credentials: 'same-origin', cache: 'no-store'}, options || {}))
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (b) { b._status = r.status; return b; }); });
  }
  function status() {
    if (!waiting) waiting = api('status').then(function (b) { state = !!b.unlocked; return state; }, function () { waiting = null; throw Error('offline'); });
    return waiting;
  }
  function grade(td, g) {
    if (!g || !/^[SABCD]$/.test(g)) { td.textContent = '—'; td.setAttribute('aria-label', '評価保留'); return; }
    var s = el('strong', g); s.dataset.grade = g; td.append(s);
  }

  // 江戸川は公式の直前情報が展示タイムだけ。直線・まわり足・総合は空になる（独自計測は採用前）
  var EDOGAWA = '江戸川は公式の数字が展示タイムだけのため、展示のみの評価です。';

  // ロック画面：案内文（オーナー指定の文面）＋パスワード入力欄。note の案内は URL を設定したときだけ
  function lock(root) {
    var box = root.querySelector('.premium-content');
    var wrap = el('div', null, 'premium-lock');
    wrap.append(el('h3', 'ここから先はプレミアムです'),
      el('p', 'プレミアム版モーター相場（展示・直線・総合・まわり足のS〜D評価。江戸川は展示のみ）、各レースのモーター評価、マイノートの収支グラフが見られます。'),
      el('p', '月額500円。お支払いはnoteメンバーシップで受け付けています。参加すると、メンバー限定記事で今月のパスワードが確認できます。'));
    var form = el('form', null, 'premium-form');
    var label = el('label', 'パスワード'), input = el('input');
    input.type = 'password'; input.name = 'password'; input.autocomplete = 'current-password'; input.required = true; input.maxLength = 200;
    label.append(input);
    var go = el('button', '開く', 'premium-action'); go.type = 'submit';
    var msg = el('p', null, 'premium-error'); msg.setAttribute('role', 'status');
    form.append(label, go, msg);
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      go.disabled = true; msg.textContent = '';
      api('login', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({password: input.value})})
        .then(function (b) {
          go.disabled = false;
          if (b.ok) { state = true; waiting = Promise.resolve(true); roots.forEach(open); return; }
          msg.textContent = b._status === 401 ? 'パスワードが違います。' : '今は開けません。少し待ってからお試しください。';
          input.select();
        }, function () { go.disabled = false; msg.textContent = '通信できませんでした。'; });
    });
    wrap.append(form);
    var note = root.dataset.noteUrl;
    if (note && /^https:\/\//.test(note)) {
      var a = el('a', 'noteメンバーシップのご案内はこちら', 'premium-link'); a.href = note; a.rel = 'noopener'; a.target = '_blank';
      wrap.append(a);
    }
    box.replaceChildren(wrap);
  }

  function relock(root) { state = false; waiting = Promise.resolve(false); lock(root); }

  function drawRace(root, data, reason, meeting) {
    var box = root.querySelector('.premium-content');
    if (!data || !data.rows || !data.rows.some(function (r) { return Object.keys(r.metrics || {}).length; })) {
      box.replaceChildren(el('p', reason === 'snapshot_late' ? '評価データの更新が遅れています。復旧までしばらくお待ちください。'
        : reason === 'new_motors' ? (meeting ? '🚧 新モーター切り替え'+meeting+'節目のため、集計中' : 'モーターが入れ替わったばかりのため、評価はデータがそろうまで保留しています。')
        : 'このレースに対応する評価データはまだありません。'));
      return;
    }
    var table = el('table', null, 'premium-table'); table.setAttribute('aria-label', 'モーター評価');
    var head = table.createTHead().insertRow();
    ['号機'].concat(raceLabels).forEach(function (t) { var th = el('th', t); th.scope = 'col'; head.append(th); });
    var body = table.createTBody();
    data.rows.slice().sort(function (a, b) { return a.frame - b.frame; }).forEach(function (row) {
      var tr = body.insertRow(), name = el('th'); name.scope = 'row';
      name.append(el('strong', row.frame + '艇'), el('small', row.motor ? row.motor + '号' : '—'));
      tr.append(name);
      metrics.forEach(function (m) { grade(tr.insertCell(), (row.metrics[m] || {}).grade); });
    });
    box.replaceChildren(el('p', data.through.replace(/^(....)(..)(..)$/, '$1/$2/$3') + '時点', 'premium-rating-date'), table);
    if (root.dataset.venue === '03') box.append(el('p', EDOGAWA, 'sub'));
  }

  function drawMarket(root, data) {
    var box = root.querySelector('.premium-content');
    var names = JSON.parse(root.dataset.venues || '{}');
    var venues = data && data.venues ? Object.keys(data.venues).sort() : [];
    // 新モーターで評価がまだない場は、黙って消さずに1行ずつ出す
    var wip = Object.keys((data && data.collecting) || {}).sort().map(function (v) {
      return el('p', '🚧 ' + (names[v] || v) + '：新モーター切り替え' + data.collecting[v] + '節目のため、集計中', 'motor-wip');
    });
    if (!venues.length) {
      box.replaceChildren.apply(box, [el('p', data ? 'いま評価を出せる場がありません（節の初日やモーター入れ替えの直後は保留になります）。' : '評価データの更新が遅れています。復旧までしばらくお待ちください。')].concat(wip));
      return;
    }
    var pick = el('select'); pick.setAttribute('aria-label', '場を選ぶ');
    venues.forEach(function (v) { var o = el('option', names[v] || v); o.value = v; pick.append(o); });
    var saved = null;
    try { saved = localStorage.getItem('premium-market-venue'); } catch (_) {}
    if (saved && venues.indexOf(saved) >= 0) pick.value = saved;
    var holder = el('div', null, 'tbl-wrap');
    function show() {
      try { localStorage.setItem('premium-market-venue', pick.value); } catch (_) {}
      var motors = data.venues[pick.value].motors;
      var table = el('table', null, 'premium-table premium-market'); table.setAttribute('aria-label', 'モーター相場');
      var head = table.createTHead().insertRow();
      ['モーター'].concat(marketLabels).forEach(function (t) { var th = el('th', t); th.scope = 'col'; head.append(th); });
      var body = table.createTBody();
      Object.keys(motors).sort(function (a, b) { return a - b; }).forEach(function (no) {
        var tr = body.insertRow(), th = el('th', no + '号'); th.scope = 'row'; tr.append(th);
        marketKeys.forEach(function (k) { grade(tr.insertCell(), motors[no][k]); });
      });
      holder.replaceChildren(table);
      if (pick.value === '03') holder.append(el('p', EDOGAWA, 'sub'));
    }
    pick.addEventListener('change', show);
    var bar = el('div', null, 'premium-market-bar');
    bar.append(pick, el('span', data.through.replace(/^(....)(..)(..)$/, '$1/$2/$3') + '時点', 'premium-rating-date'));
    box.replaceChildren.apply(box, [bar, holder,
      el('p', 'まわり足・総合は前節の値を引き継ぎ、今節の走りで毎日更新します。「—」は評価保留。', 'sub')].concat(wip));
    show();
  }

  function open(root) {
    var box = root.querySelector('.premium-content');
    box.replaceChildren(el('p', '読み込んでいます…'));
    var kind = root.dataset.premiumGate, ds = root.dataset;
    var req = kind === 'race'
      ? api('race?date=' + encodeURIComponent(ds.date) + '&venue=' + encodeURIComponent(ds.venue) + '&race=' + encodeURIComponent(ds.race))
      : api('motors');
    req.then(function (b) {
      if (b._status === 401) return relock(root);
      if (b._status !== 200) { box.replaceChildren(el('p', '今は読み込めません。少し待ってからお試しください。')); return; }
      if (kind === 'race') drawRace(root, b.evaluation, b.reason, b.meeting); else drawMarket(root, b.table);
    }, function () { box.replaceChildren(el('p', '通信できませんでした。')); });
  }

  function load(root) {
    if (root.dataset.loaded) return;
    root.dataset.loaded = '1';
    status().then(function (ok) { if (ok) open(root); else lock(root); },
      function () { delete root.dataset.loaded; root.querySelector('.premium-content').replaceChildren(el('p', '通信できませんでした。')); });
  }

  function init() {
    roots.forEach(function (root) {
      var tab = root.closest('.tabp');
      if (!tab) return load(root);
      // レースページのタブは、開いたときだけ問い合わせる
      if (!tab.hidden) load(root);
      new MutationObserver(function () { if (!tab.hidden) load(root); }).observe(tab, {attributes: true, attributeFilter: ['hidden']});
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
