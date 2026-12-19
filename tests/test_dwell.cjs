// トップページの直帰・滞在ビーコン：送る中身（3つの真偽値だけ）と、/api/dwell の受け口を確かめる。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.join(__dirname, '..');

(async function () {
  // 1) Functions：Supabase へは公開キーだけで1行入れる。IP・UA・Cookie は送らない。
  const pub = await import(path.join(root, 'functions', '_supabase_public.js'));
  const config = fs.readFileSync(path.join(root, 'site', 'config.js'), 'utf8');
  assert.ok(config.includes(`url: "${pub.SUPABASE_URL}"`), 'same project as site/config.js');
  assert.ok(config.includes(`publishableKey: "${pub.SUPABASE_PUBLISHABLE_KEY}"`), 'same public key as site/config.js');
  assert.match(pub.SUPABASE_PUBLISHABLE_KEY, /^sb_publishable_/, 'never a secret/service_role key');
  const dwell = await import(path.join(root, 'functions', 'api', 'dwell.js'));
  const sent = [];
  globalThis.fetch = async (url, options) => { sent.push({ url, options }); return new Response(null, { status: 201 }); };
  const body = { page: '/', stayed_10s: true, scrolled_50pct: false, clicked_race: true };
  const post = (b, headers = { Origin: 'https://teilog.com' }) => dwell.onRequestPost({ env: {}, request: new Request('https://teilog.com/api/dwell',
    { method: 'POST', headers: { 'Content-Type': 'text/plain;charset=UTF-8', 'User-Agent': 'UA-secret', 'CF-Connecting-IP': '203.0.113.9', Cookie: 'a=b', ...headers }, body: typeof b === 'string' ? b : JSON.stringify(b) }) });
  let r = await post(body);
  assert.equal(r.status, 204);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].url, pub.SUPABASE_URL + '/rest/v1/page_dwell');
  assert.deepEqual(JSON.parse(sent[0].options.body), body);
  assert.deepEqual(Object.keys(sent[0].options.headers).sort(), ['Content-Type', 'Prefer', 'apikey']);
  assert.equal(sent[0].options.headers.Prefer, 'return=minimal');
  assert.ok(!JSON.stringify(sent[0]).includes('203.0.113.9') && !JSON.stringify(sent[0]).includes('UA-secret'));
  // 不正な中身・別サイトからは入れない
  for (const bad of ['{', '[]', JSON.stringify({ ...body, page: '/race/x' }), JSON.stringify({ ...body, stayed_10s: 'yes' }),
                     JSON.stringify({ ...body, extra: 1 }), JSON.stringify({ page: '/' }), 'x'.repeat(201)]) {
    assert.equal((await post(bad)).status, 400, bad.slice(0, 40));
  }
  assert.equal((await post(body, { Origin: 'https://evil.example' })).status, 403);
  assert.equal((await post(body, {})).status, 403);
  assert.equal((await post(body, { Origin: 'https://abc123.teilog.pages.dev' })).status, 204);
  assert.equal(sent.length, 2);
  // 入口の種類 tap：決まった名前は入れる。null は列ごと送らない。知らない名前・長い文字は 400
  sent.length = 0;
  assert.equal((await post({ ...body, tap: 'venue' })).status, 204);
  assert.deepEqual(JSON.parse(sent[0].options.body), { ...body, tap: 'venue' });
  assert.equal((await post({ ...body, tap: null })).status, 204);
  assert.deepEqual(JSON.parse(sent[1].options.body), body);
  for (const bad of [{ ...body, tap: 'race/20261214/toda-1' }, { ...body, tap: 1 }, { ...body, tap: '' }, { ...body, tap: 'venue', x: 1 }]) {
    assert.equal((await post(bad)).status, 400, JSON.stringify(bad));
  }
  assert.equal(sent.length, 2);
  for (const k of dwell.TAPS) assert.equal((await post({ ...body, tap: k })).status, 204, k);
  // DB に tap の列がまだ無い（migration 前で 400）ときは、tap を外してもう1回入れる
  sent.length = 0;
  globalThis.fetch = async (url, options) => { sent.push({ url, options }); return new Response(null, { status: 'tap' in JSON.parse(options.body) ? 400 : 201 }); };
  assert.equal((await post({ ...body, tap: 'buff' })).status, 204);
  assert.deepEqual(sent.map(s => JSON.parse(s.options.body)), [{ ...body, tap: 'buff' }, body]);
  sent.length = 0;
  assert.equal((await post(body)).status, 204);
  assert.equal(sent.length, 1, 'no retry without tap');
  // 入口の名前は site/dwell.js と functions/api/dwell.js と migration で同じ
  const siteTaps = /var TAPS = (\[[^\]]+\])/.exec(fs.readFileSync(path.join(root, 'site', 'dwell.js'), 'utf8'))[1];
  assert.deepEqual(JSON.parse(siteTaps.replace(/'/g, '"')), dwell.TAPS);
  // migration は tap の名前を決めている一番新しいもの（12/19 にトップのボタン odds・results・motor を足した）
  const mig = fs.readFileSync(path.join(root, 'supabase', 'migrations', '20261219090000_page_dwell_tap_buttons.sql'), 'utf8');
  assert.deepEqual(JSON.parse('[' + /check \(tap in \(([^)]+)\)\)/.exec(mig)[1].replace(/'/g, '"') + ']'), dwell.TAPS);
  globalThis.fetch = async (url, options) => { sent.push({ url, options }); return new Response(null, { status: 201 }); };
  // Supabase が落ちていてもページ側には 204（失敗を表に出さない）
  globalThis.fetch = async () => { throw new Error('down'); };
  assert.equal((await post(body)).status, 204);

  // 2) site/dwell.js：1表示1回、3つの真偽値だけを sendBeacon で送る
  function run() {
    const listeners = {}, docListeners = {}, timers = [], beacons = [];
    const on = (t, n, f) => { (t[n] = t[n] || []).push(f); };
    const document = { visibilityState: 'visible', documentElement: { scrollHeight: 2000 }, body: { scrollHeight: 2000 },
      addEventListener: (n, f) => on(docListeners, n, f) };
    const window = { SITE_ROOT: '/', scrollY: 0, innerHeight: 600, addEventListener: (n, f) => on(listeners, n, f),
      removeEventListener: (n, f) => { listeners[n] = (listeners[n] || []).filter(x => x !== f); } };
    const navigator = { sendBeacon: (url, data) => { beacons.push({ url, data }); return true; } };
    const ctx = { window, document, navigator, location: { href: 'https://teilog.com/', origin: 'https://teilog.com' }, URL,
      setTimeout: f => timers.push(f), localStorage: undefined };
    vm.runInNewContext(fs.readFileSync(path.join(root, 'site', 'dwell.js'), 'utf8'), ctx);
    // a[href] の要素。tap は近くの data-tap、region は header・footer の中か
    const link = (href, tap = null, region = null) => {
      const a = { getAttribute: () => href, closest: sel => sel === 'a[href]' ? a
        : sel === '[data-tap]' ? (tap ? { getAttribute: () => tap } : null) : sel === region ? {} : null };
      return a;
    };
    return { window, document, listeners, docListeners, timers, beacons, link,
      fire: (map, n, ev = {}) => (map[n] || []).slice().forEach(f => f(ev)) };
  }
  // すぐ閉じた：全部 false
  let t = run();
  t.document.visibilityState = 'hidden'; t.fire(t.docListeners, 'visibilitychange'); t.fire(t.listeners, 'pagehide');
  assert.equal(t.beacons.length, 1);
  assert.equal(t.beacons[0].url, '/api/dwell');
  assert.deepEqual(JSON.parse(t.beacons[0].data), { page: '/', stayed_10s: false, scrolled_50pct: false, clicked_race: false, tap: null });
  // 10秒・半分スクロール・レースへのリンク
  t = run();
  t.timers.forEach(f => f());
  t.window.scrollY = 300; t.fire(t.listeners, 'scroll');
  t.fire(t.docListeners, 'click', { target: t.link('/venue/toda') });
  assert.deepEqual(JSON.parse((t.fire(t.listeners, 'pagehide'), t.beacons[0].data)).scrolled_50pct, false, '45% is not half');
  t = run();
  t.timers.forEach(f => f());
  t.window.scrollY = 400; t.fire(t.listeners, 'scroll');
  t.fire(t.docListeners, 'click', { target: t.link('https://other.example/race/1', 'guide') });
  t.fire(t.docListeners, 'click', { target: t.link('/race/20261210/toda-1', 'soon') });
  t.fire(t.listeners, 'pagehide'); t.fire(t.listeners, 'pagehide');
  assert.equal(t.beacons.length, 1, 'sent once per view');
  assert.deepEqual(JSON.parse(t.beacons[0].data), { page: '/', stayed_10s: true, scrolled_50pct: true, clicked_race: true, tap: 'guide' }, 'first tap only');
  // 入口の種類：data-tap → header・footer → other。知らない data-tap も other。リンクでないところは数えない
  for (const [args, want] of [[['/race/x', 'buff'], 'buff'], [['/stats', null, 'header'], 'header'], [['/about', null, 'footer'], 'footer'],
                              [['/x', null], 'other'], [['/x', 'race-20261214-toda-1'], 'other']]) {
    t = run();
    t.fire(t.docListeners, 'click', { target: { closest: () => null } });
    t.fire(t.docListeners, 'click', { target: t.link(...args) });
    t.fire(t.listeners, 'pagehide');
    assert.equal(JSON.parse(t.beacons[0].data).tap, want, JSON.stringify(args));
  }
  // Cookie・保存領域を使わない
  const src = fs.readFileSync(path.join(root, 'site', 'dwell.js'), 'utf8');
  assert.ok(!/document\.cookie|localStorage\.|sessionStorage\.|userAgent/.test(src));
  console.log('dwell ok');
})().catch(e => { console.error(e); process.exit(1); });
