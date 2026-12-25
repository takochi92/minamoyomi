// 展示の速報（site/live-exhibition.js）：値の検査・順位・スタート展示の図・ページへの足し方・Realtime のつなぎ方。
// Broadcast は聞かない（公開チャンネルはだれでも送れるため）。届かない・壊れているときは、静的の表示を変えない。
const assert = require('node:assert/strict'), fs = require('fs'), vm = require('vm');
const source = fs.readFileSync('site/live-exhibition.js', 'utf8');
const KEY = '20261225-09-06';
const T0 = Date.parse('2026-12-25T13:40:00+09:00');            // 締切 14:00 の20分前

function el(props = {}) {
  const e = { hidden: false, textContent: '', className: '', innerHTML: '', attrs: {}, children: [], q: {}, qa: {},
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }, setAttribute(k, v) { this.attrs[k] = String(v); },
    querySelector(s) { return this.q[s] || null; }, querySelectorAll(s) { return this.qa[s] || []; },
    appendChild(c) { this.children.push(c); c.parentNode = this; return c; },
    removeChild(c) { this.children = this.children.filter((x) => x !== c); c.removed = true; return c; } };
  return Object.assign(e, props);
}
function page() {
  const rows = [1, 2, 3, 4, 5, 6].map((f) => {
    const value = el({ textContent: '-' }), rank = el(), td = el({ className: 'r num ' });
    td.q = { '.ex-value': value, '.ex-rank': rank };
    return el({ q: { '.bt': el({ textContent: String(f) }), 'td[data-label="展示タイム"]': td }, td, value, rank });
  });
  const tilts = [1, 2, 3, 4, 5, 6].map((f) => { const td = el({ textContent: '-' }); return el({ q: { '.bt': el({ textContent: String(f) }), 'td[data-label="チルト"]': td }, td }); });
  const tab = el({ qa: { 'table.t-ori tbody tr': rows, 'table.t-ex tbody tr': tilts } });
  const tabBtn = el(), small = el({ textContent: '前' }); tabBtn.appendChild(small);
  const facts = el(), status = el({ hidden: true }), wait = el(), slot = el({ hidden: true, attrs: { 'data-boats-root': '../../img/', 'data-st-link': '/race/20261225/tsu-6-st' } });
  const wx = {}; for (const k of ['as_of', 'wind_speed', 'wave_cm', 'weather', 'air_temp', 'water_temp']) wx[k] = el({ textContent: '-' });
  const handlers = {};
  const doc = { hidden: false, rows, tilts, tab, small, facts, status, wait, slot, wx, handlers,
    querySelector(s) { return { '.tabp[data-p="tenji"]': tab, '.rtabs button[data-t="tenji"] small': small.removed ? null : small, '.sumband .sb-facts': facts }[s] || null; },
    querySelectorAll(s) {
      if (s === '[data-live-ex-wait]') return [wait];
      const m = /^\[data-wx="(\w+)"\]$/.exec(s); return m && wx[m[1]] ? [wx[m[1]]] : [];
    },
    getElementById(id) { return { 'live-ex-status': status, 'live-ex-slit': slot }[id] || null; },
    createElement() { return el(); }, addEventListener(n, f) { handlers[n] = f; } };
  facts.querySelector = (s) => facts.children.find((c) => s === '.sb-live' && c.className === 'sb-live') || null;
  return doc;
}
const row = (over = {}) => Object.assign({ race_key: KEY,
  boats: [6.62, 6.60, 6.60, 6.71, 6.65, 6.68].map((t, i) => ({ frame: i + 1, exhibit_time: t, tilt: i === 0 ? -0.5 : 0 })),
  start_exhibition: [[1, 1, -0.02, 'F'], [2, 2, 0.08, ''], [3, 3, 0.12, ''], [4, 5, 0.05, ''], [5, 6, 0.21, ''], [6, 4, null, 'L']].map(([course, frame, st, flag]) => ({ course, frame, st, flag })),
  weather: { as_of: '13:38', weather: '曇り', wind_speed: 4, wave_cm: 3, air_temp: 12.5, water_temp: 11 } }, over);

function load(extra = {}) {
  const timers = [], intervals = [], sockets = [], requests = [];
  let now = extra.now ?? T0;
  class FakeDate extends Date { static now() { return now; } }
  class WS {
    constructor(url) { this.url = url; this.sent = []; this.closed = false; sockets.push(this); }
    send(m) { this.sent.push(JSON.parse(m)); }
    close() { this.closed = true; }
    msg(m) { this.onmessage({ data: JSON.stringify(m) }); }
  }
  const doc = extra.doc || page();
  const ctx = { document: doc, Date: FakeDate, WebSocket: WS, JSON, Math, Number, String, Object, Array, encodeURIComponent, isFinite,
    SITE_CONFIG: { account: { url: 'https://abcdefgh.supabase.co', publishableKey: 'sb_publishable_test' } },
    __RACE__: 'race' in extra ? extra.race : { date: '20261225', jcd: '09', rno: 6, deadline: '14:00', live_ex: true },
    setTimeout: (f, ms) => { timers.push({ f, ms }); return timers.length; }, clearTimeout: () => {},
    setInterval: (f, ms) => { intervals.push({ f, ms }); return intervals.length; }, clearInterval: () => {},
    fetch: async (url, opt) => { requests.push({ url, opt }); return extra.respond ? extra.respond(url) : { ok: true, status: 200, json: async () => [] }; } };
  vm.runInNewContext(source, ctx);
  return { ctx, doc, timers, intervals, sockets, requests, setNow: (t) => { now = t; } };
}
const flush = () => new Promise((r) => setImmediate(r));
const j = (x) => JSON.parse(JSON.stringify(x));   // vm の中で作ったものは、形だけで比べる

(async () => {
  // 1) 検査・順位・ST の書き方（ページの外でも使える部品）
  const { ctx } = load({ race: undefined });
  const L = ctx.TeiLiveEx;
  const d = L.clean(row(), KEY);
  assert.equal(d.complete, true);
  assert.deepEqual(j(d.wx), { as_of: '13:38', weather: '曇り', wind_speed: 4, wave_cm: 3, air_temp: 12.5, water_temp: 11 });
  assert.equal(L.clean(row(), '20261225-09-07'), null, 'ほかのレースの行は使わない');
  for (const bad of [{ boats: [{ frame: 1, exhibit_time: '6.6' }] }, { boats: [{ frame: 1, exhibit_time: 6.6 }, { frame: 1, exhibit_time: 6.7 }] },
    { boats: [{ frame: 7, exhibit_time: 6.6 }] }, { boats: [{ frame: 1, exhibit_time: null }] }, { boats: [{ frame: 1, exhibit_time: 12 }] },
    { start_exhibition: [{ course: 1, frame: 1, st: 0.1, flag: '<b>' }] }, { start_exhibition: [{ course: 1, frame: 1, st: 5, flag: '' }] }]) {
    assert.equal(L.clean(row(bad), KEY), null, JSON.stringify(bad));
  }
  assert.deepEqual(j(L.clean(row({ weather: { weather: '<script>', wind_speed: 99, as_of: '13:38' } }), KEY).wx), { as_of: '13:38' }, 'おかしな気象の値は捨てる');
  assert.equal(L.clean(row({ start_exhibition: [] }), KEY).complete, false);
  assert.deepEqual(j(L.ranks(d.boats)), { 1: 3, 2: 1, 3: 1, 4: 6, 5: 4, 6: 5 }, '同じタイムは同じ順位');
  assert.deepEqual([L.stLabel(0.08, ''), L.stLabel(-0.02, 'F'), L.stLabel(0.05, 'F'), L.stLabel(null, 'L'), L.stLabel(null, ''), L.stLabel(1.05, '')],
    ['.08', 'F.02', 'F.05', 'L', '-', '1.05']);
  const svg = L.slitSvg(d.se, { 1: 6.62, 2: 6.6 }, '../../img/');
  assert.equal((svg.match(/<image href="\.\.\/\.\.\/img\/slit-boat-\d\.svg"/g) || []).length, 6);
  assert.ok(svg.includes('>F.02<') && svg.includes('>L<') && svg.includes('展示 6.6<') && !/NaN|undefined/.test(svg));

  // 2) ページへの足し方：静的の表を埋める・待ちの文を隠す・図と気象・タブ・要約帯
  const doc = page();
  L.apply(doc, d); L.apply(doc, d);
  assert.equal(doc.status.hidden, false);
  assert.equal(doc.status.textContent, '展示は先に表示しています（AI予想への反映は次の更新）。');
  assert.deepEqual(doc.rows.map((r) => [r.value.textContent, r.rank.textContent, r.td.className]),
    [['6.62', ' 3位', 'r num'], ['6.60', ' 1位', 'r num best'], ['6.60', ' 1位', 'r num best'], ['6.71', ' 6位', 'r num sub'], ['6.65', ' 4位', 'r num'], ['6.68', ' 5位', 'r num sub']]);
  assert.deepEqual(doc.tilts.map((r) => r.td.textContent), ['-0.5', '+0.0', '+0.0', '+0.0', '+0.0', '+0.0'], 'チルトも埋める');
  assert.equal(doc.wait.hidden, true);
  assert.equal(doc.slot.hidden, false);
  assert.ok(doc.slot.innerHTML.startsWith('<section class="panel slit"><h2>スタート展示') && doc.slot.innerHTML.includes('href="/race/20261225/tsu-6-st"'));
  assert.deepEqual(Object.fromEntries(Object.entries(doc.wx).map(([k, v]) => [k, v.textContent])),
    { as_of: '13:38', wind_speed: '4.0m', wave_cm: '3.0cm', weather: '曇り', air_temp: '12.5℃', water_temp: '11.0℃' });
  assert.equal(doc.small.removed, true, 'タブの「前」を外す');
  assert.equal(doc.facts.children.length, 1, '要約帯の「展示 速報あり」は1つだけ');
  const five = page();
  L.apply(five, L.clean(row({ start_exhibition: row().start_exhibition.slice(0, 5) }), KEY));
  assert.equal(five.slot.hidden, true, 'スタート展示が6艇そろわないうちは図を出さない（静的と同じ）');
  assert.equal(five.rows[1].value.textContent, '6.60');

  // 3) つなぎ方：締切25分前〜。Postgres Changes だけを聞き、入れたら1回読む。届いたら切る
  const a = load();
  assert.equal(a.sockets.length, 1);
  const ws = a.sockets[0];
  assert.equal(ws.url, 'wss://abcdefgh.supabase.co/realtime/v1/websocket?apikey=sb_publishable_test&vsn=1.0.0');
  ws.onopen();
  const join = ws.sent[0];
  assert.equal(join.event, 'phx_join'); assert.equal(join.topic, 'realtime:live-ex-' + KEY);
  assert.deepEqual(join.payload.config.postgres_changes.map((x) => [x.event, x.schema, x.table, x.filter]),
    [['INSERT', 'public', 'live_exhibition', 'race_key=eq.' + KEY], ['UPDATE', 'public', 'live_exhibition', 'race_key=eq.' + KEY]]);
  assert.equal(join.payload.config.private, false);
  assert.equal(a.intervals[0].ms, 25000, 'ハートビート');
  ws.msg({ event: 'phx_reply', ref: join.ref, payload: { status: 'ok', response: {} } });
  await flush();
  assert.equal(a.requests.length, 1);
  assert.equal(a.requests[0].url, 'https://abcdefgh.supabase.co/rest/v1/live_exhibition?race_key=eq.' + KEY + '&select=race_key,boats,start_exhibition,weather');
  assert.equal(a.requests[0].opt.headers.apikey, 'sb_publishable_test');
  ws.msg({ event: 'broadcast', payload: { event: 'x', payload: row() } });            // だれでも送れる Broadcast は無視する
  assert.equal(a.doc.status.hidden, true);
  ws.msg({ event: 'postgres_changes', payload: { data: { type: 'UPDATE', record: row({ race_key: '20261225-09-07' }) } } });
  assert.equal(a.doc.status.hidden, true, 'ほかのレースの変更は無視');
  ws.msg({ event: 'postgres_changes', payload: { data: { type: 'UPDATE', record: row({ start_exhibition: [] }) } } });
  assert.equal(a.doc.status.hidden, false); assert.equal(ws.closed, false, 'まだそろっていないので聞き続ける');
  ws.msg({ event: 'postgres_changes', payload: { data: { type: 'UPDATE', record: row() } } });
  assert.equal(ws.closed, true, 'そろったら切る'); assert.equal(a.doc.slot.hidden, false);

  // 4) 展示が出たあとに開いた人：最初の1回の読みですぐ出る
  const b = load({ respond: () => ({ ok: true, status: 200, json: async () => [row()] }) });
  b.sockets[0].onopen(); b.sockets[0].msg({ event: 'phx_reply', ref: b.sockets[0].sent[0].ref, payload: { status: 'ok' } });
  await flush(); await flush();
  assert.equal(b.doc.status.hidden, false); assert.equal(b.sockets[0].closed, true);

  // 5) 購読できない（表がまだ無い・Realtime の設定前）→ 読むだけに切り替え。表が無ければ、それ以上何もしない
  const c = load({ respond: () => ({ ok: false, status: 404, json: async () => ({}) }) });
  c.sockets[0].onopen();
  c.sockets[0].msg({ event: 'system', payload: { status: 'error', message: 'Unable to subscribe' } });
  assert.equal(c.sockets[0].closed, true);
  await flush(); await flush();
  assert.equal(c.requests.length, 1);
  const pollTimers = c.timers.filter((t) => t.ms === 30000).length;
  assert.ok(pollTimers <= 1);
  assert.equal(c.doc.status.hidden, true, '静的の表示のまま');
  // つながらない → 3回まで間をあけてやり直し、そのあとは30秒おきに読むだけ
  const f = load();
  for (let i = 0; i < 4; i++) {
    const s = f.sockets[f.sockets.length - 1];
    s.onclose();
    const next = f.timers[f.timers.length - 1];
    if (i < 3) { assert.equal(next.ms, 5000 * 2 ** i); next.f(); } else assert.equal(next.ms, 30000);
  }
  assert.equal(f.sockets.length, 4);

  // 6) 窓の外・隠れている・目印なし のときはつながない
  const early = load({ now: T0 - 10 * 60000 });                                         // 締切30分前
  assert.equal(early.sockets.length, 0); assert.equal(early.timers[0].ms, 5 * 60000, '締切25分前に始める');
  const late = load({ now: Date.parse('2026-12-25T14:04:00+09:00') });
  assert.equal(late.sockets.length, 0);
  const hiddenDoc = page(); hiddenDoc.hidden = true;
  const h = load({ doc: hiddenDoc });
  assert.equal(h.sockets.length, 0);
  hiddenDoc.hidden = false; hiddenDoc.handlers.visibilitychange();
  assert.equal(h.sockets.length, 1, '見えたらつなぐ');
  hiddenDoc.hidden = true; hiddenDoc.handlers.visibilitychange();
  assert.equal(h.sockets[0].closed, true, '隠れたら切る');
  const off = load({ race: { date: '20261225', jcd: '09', rno: 6, deadline: '14:00' } });
  assert.equal(off.sockets.length, 0, 'sitegen が live_ex を立てていなければ何もしない');
  console.log('live exhibition page ok');
})().catch((e) => { console.error(e); process.exit(1); });
