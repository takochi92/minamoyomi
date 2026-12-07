// プレミアムのパスワードゲート（Cloudflare Pages Functions）と、Supabase の関数 premium の読み出し口を確かめる。
// 正しいパスワードで開く／未入力・誤パスワードでは開かない（数字が出ない）／Cookie を持っていれば再入力不要。
const assert = require('node:assert/strict');
const path = require('node:path');
const fn = p => path.join(__dirname, '..', 'functions', p);

(async function () {
  const lib = await import(fn('_premium.js'));
  const status = await import(fn('api/premium/status.js'));
  const login = await import(fn('api/premium/login.js'));
  const logout = await import(fn('api/premium/logout.js'));
  const race = await import(fn('api/premium/race.js'));
  const motors = await import(fn('api/premium/motors.js'));
  const site = 'https://teilog.com';
  const env = { TEILOG_PREMIUM_PASSWORD: 'test-password-1', TEILOG_PREMIUM_GATE_KEY: 'c'.repeat(64),
                TEILOG_PREMIUM_FUNCTION_URL: 'https://fn.example/functions/v1/premium' };
  const sent = [];
  globalThis.fetch = async (url, options) => {
    sent.push({ url, options });
    assert.equal(options.headers['x-premium-gate-key'], env.TEILOG_PREMIUM_GATE_KEY);
    const body = JSON.parse(options.body);
    if (body.action === 'race') return Response.json({ evaluation: { through: '20261206', rows: [{ frame: 1, motor: 11, metrics: { exhibition: { grade: 'S' } } }] } });
    return Response.json({ table: { through: '20261206', venues: { '04': { period: '20261101', motors: { '11': { exhibition: 'A' } } } } } });
  };
  const req = (p, init = {}) => new Request(site + p, init);
  const post = (password, headers = {}) => login.onRequestPost({ env, request: req('/api/premium/login',
    { method: 'POST', headers: { 'Content-Type': 'application/json', Origin: site, ...headers }, body: JSON.stringify({ password }) }) });
  const withCookie = (p, c) => req(p, { headers: c ? { Cookie: 'other=1; ' + c } : {} });

  // 月末（日本時間）までの期限
  assert.equal(new Date(lib.monthEnd(Date.parse('2026-12-07T09:00:00Z'))).toISOString(), '2026-12-31T14:59:59.000Z');
  assert.equal(new Date(lib.monthEnd(Date.parse('2026-12-31T14:30:00Z'))).toISOString(), '2026-12-31T14:59:59.000Z');
  assert.equal(new Date(lib.monthEnd(Date.parse('2026-12-31T15:00:00Z'))).toISOString(), '2027-01-31T14:59:59.000Z');

  // 未入力・誤パスワード：開かない。Cookie も出ない。数字の API は 401 で、Supabase に問い合わせない
  assert.equal((await (await status.onRequestGet({ env, request: req('/api/premium/status') })).json()).unlocked, false);
  for (const wrong of ['', 'wrong-password', undefined, 'test-password-1 ', 'x'.repeat(500)]) {
    const r = await post(wrong);
    assert.equal(r.status, 401, String(wrong));
    assert.equal(r.headers.get('Set-Cookie'), null);
  }
  for (const api of [race.onRequestGet({ env, request: req('/api/premium/race?date=20261207&venue=04&race=1') }),
                     motors.onRequestGet({ env, request: req('/api/premium/motors') })]) {
    const r = await api;
    assert.equal(r.status, 401);
    assert.doesNotMatch(await r.text(), /grade|[SABCD]"/);
  }
  assert.equal(sent.length, 0, 'locked requests never reach the data');
  // ほかのサイトからのログインは受けない
  assert.equal((await post(env.TEILOG_PREMIUM_PASSWORD, { Origin: 'https://evil.example' })).status, 403);

  // 正しいパスワード：開く。HttpOnly の Cookie を月末まで
  const ok = await post(env.TEILOG_PREMIUM_PASSWORD);
  assert.equal(ok.status, 200);
  assert.match(ok.headers.get('Cache-Control'), /no-store/);
  const set = ok.headers.get('Set-Cookie');
  assert.match(set, /^teilog_premium=v1\.\d{10}\.[A-Za-z0-9_-]{43}; Path=\/; Expires=.+; HttpOnly; Secure; SameSite=Lax$/);
  assert.equal(new Date(set.match(/Expires=([^;]+)/)[1]).getTime(), lib.monthEnd());
  assert.ok(!set.includes(env.TEILOG_PREMIUM_PASSWORD), 'the cookie does not carry the password');
  const cookie = set.split(';')[0];

  // Cookie があれば再入力不要（ページを移っても開いたまま）
  assert.equal((await (await status.onRequestGet({ env, request: withCookie('/api/premium/status', cookie) })).json()).unlocked, true);
  const r1 = await race.onRequestGet({ env, request: withCookie('/api/premium/race?date=20261207&venue=04&race=1', cookie) });
  assert.equal(r1.status, 200);
  assert.equal((await r1.json()).evaluation.rows[0].metrics.exhibition.grade, 'S');
  assert.deepEqual(JSON.parse(sent[0].options.body), { action: 'race', date: '20261207', venue: '04', race: 1 });
  const m1 = await motors.onRequestGet({ env, request: withCookie('/api/premium/motors', cookie) });
  assert.equal((await m1.json()).table.venues['04'].motors['11'].exhibition, 'A');
  assert.equal((await race.onRequestGet({ env, request: withCookie('/api/premium/race?date=x&venue=04&race=1', cookie) })).status, 400);

  // 書きかえた Cookie・期限切れ・パスワードを変えたあとは開かない
  const forged = cookie.replace(/\.(\d{10})\./, (_, e) => '.' + (Number(e) + 86400 * 40) + '.');
  assert.equal(await lib.unlocked(withCookie('/', forged), env), false);
  assert.equal(await lib.unlocked(withCookie('/', cookie), env, lib.monthEnd() + 2000), false);
  assert.equal(await lib.unlocked(withCookie('/', cookie), { ...env, TEILOG_PREMIUM_PASSWORD: 'next-month-pass' }), false);
  // パスワードが未設定なら、だれも開けない
  assert.equal(await lib.unlocked(withCookie('/', cookie), { ...env, TEILOG_PREMIUM_PASSWORD: '' }), false);
  assert.equal((await login.onRequestPost({ env: {}, request: req('/api/premium/login', { method: 'POST', body: '{"password":""}' }) })).status, 503);
  // サーバー同士の鍵が未設定なら、数字は返さない
  assert.equal((await motors.onRequestGet({ env: { ...env, TEILOG_PREMIUM_GATE_KEY: '' }, request: withCookie('/api/premium/motors', cookie) })).status, 503);
  // 診断用：Supabase 側の失敗はエラーJSONに upstream を含める（鍵は含めない）
  const realFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response('{}', { status: 502 });
  const up = await motors.onRequestGet({ env, request: withCookie('/api/premium/motors', cookie) });
  assert.equal(up.status, 503);
  const upText = await up.text();
  assert.deepEqual(JSON.parse(upText), { error: 'temporarily unavailable', upstream: 502 });
  assert.ok(!upText.includes(env.TEILOG_PREMIUM_GATE_KEY.slice(0, 8)));
  globalThis.fetch = async () => new Response('{}', { status: 400 });
  const bad = await motors.onRequestGet({ env, request: withCookie('/api/premium/motors', cookie) });
  assert.equal(bad.status, 400);
  assert.deepEqual(await bad.json(), { error: 'invalid request', upstream: 400 });
  globalThis.fetch = async () => { throw new DOMException('timed out', 'TimeoutError'); };
  const thrown = await motors.onRequestGet({ env, request: withCookie('/api/premium/motors', cookie) });
  assert.equal(thrown.status, 503);
  assert.deepEqual(await thrown.json(), { error: 'temporarily unavailable', upstream: 'fetch_error', name: 'TimeoutError' });
  globalThis.fetch = realFetch;
  // 閉じる
  assert.match((await logout.onRequestPost({ request: req('/api/premium/logout', { method: 'POST', headers: { Origin: site } }) })).headers.get('Set-Cookie'), /teilog_premium=; .*1970/);

  // Supabase の関数 premium：ゲートの鍵があるときだけ評価を返す
  const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10).replaceAll('-', '');
  const cutoff = new Date(Date.now() + 9 * 3600000 - 86400000).toISOString().slice(0, 10).replaceAll('-', '');
  const snapshot = { version: 1, through: cutoff, venues: { '04': { period: '20260618', motors: { '20': {
    exhibition: { grade: 'B' }, straight: { grade: 'S', runs: 9, meetings: 2, field: 20, through: cutoff, delta: -.05, venue_delta: -.04 } } },
    pairings: { '20': { '4444': { turn: { grade: 'A', through: cutoff }, overall: { grade: 'C', through: cutoff } } } } },
    '05': { period: '20260618', motors: { '7': { exhibition: { grade: 'D' } } } } } };
  const config = { SUPABASE_URL: 'https://db.example', SUPABASE_SERVICE_ROLE_KEY: 'service', TEILOG_PREMIUM_GATE_KEY: 'd'.repeat(64) };
  let handler;
  globalThis.Deno = { env: { get: k => config[k] }, serve: f => { handler = f; } };
  globalThis.fetch = async url => {
    const { hostname, pathname } = new URL(url);
    if (hostname === 'db.example' && pathname.endsWith('/teilog_premium_daily')) return Response.json([{ data: snapshot }]);
    if (hostname === 'teilog.com' && pathname === '/data/motor-periods.json')
      return Response.json({ date: today, venues: { '04': { date: '20260618' }, '05': { date: '20260618' } }, pending: { '05': today } });
    if (hostname === 'teilog.com') return Response.json({ date: today, jcd: '04', rno: 1, racelist: { boats:
      Array.from({ length: 6 }, (_, i) => ({ frame: i + 1, motor_no: 20 + i, motor_2: 22 })) } });
    assert.fail('unexpected ' + url);
  };
  await import(path.join(__dirname, '..', 'supabase', 'functions', 'premium', 'index.ts'));
  const call = (body, key) => handler(new Request('https://fn.example/premium', { method: 'POST',
    headers: key === undefined ? {} : { 'x-premium-gate-key': key }, body: JSON.stringify(body) }));
  assert.equal((await call({ action: 'motors' }, 'e'.repeat(64))).status, 401);
  assert.equal((await call({ action: 'motors' }, 'short')).status, 401);
  assert.equal((await call({ action: 'race', date: today, venue: '04', race: 1 })).status, 401, 'no login and no gate key');
  const table = (await (await call({ action: 'motors' }, config.TEILOG_PREMIUM_GATE_KEY)).json()).table;
  assert.deepEqual(table.venues['04'].motors['20'], { exhibition: 'B', straight: 'S', turn: 'A', overall: 'C' });
  assert.equal(table.venues['05'], undefined, 'a venue whose motors are being replaced is held back');
  const ev = (await (await call({ action: 'race', date: today, venue: '04', race: 1 }, config.TEILOG_PREMIUM_GATE_KEY)).json()).evaluation;
  assert.equal(ev.rows[0].metrics.straight.grade, 'S');
  assert.equal((await call({ action: 'checkout' }, config.TEILOG_PREMIUM_GATE_KEY)).status, 400, 'the gate key opens reading only');
  config.TEILOG_PREMIUM_GATE_KEY = '';
  assert.equal((await call({ action: 'motors' }, 'd'.repeat(64))).status, 401, 'unset key opens nothing');
  console.log('premium gate: OK');
})().catch(error => { console.error(error); process.exit(1); });
