// 流入の内訳：site/land.js（来た元とページの種類だけを1回送る）と /api/land の受け口と migration の名前をそろえる（2027-01-01）。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.join(__dirname, '..');

(async function () {
  // 1) Functions：Supabase へは公開キーで2つの名前だけ入れる。IP・UA・Cookie は送らない
  const pub = await import(path.join(root, 'functions', '_supabase_public.js'));
  const land = await import(path.join(root, 'functions', 'api', 'land.js'));
  const sent = [];
  globalThis.fetch = async (url, options) => { sent.push({ url, options }); return new Response(null, { status: 201 }); };
  const post = (b, headers = { Origin: 'https://teilog.com' }) => land.onRequestPost({ env: {}, request: new Request('https://teilog.com/api/land',
    { method: 'POST', headers: { 'Content-Type': 'text/plain;charset=UTF-8', 'User-Agent': 'UA-secret', 'CF-Connecting-IP': '203.0.113.9', Cookie: 'a=b', ...headers },
      body: typeof b === 'string' ? b : JSON.stringify(b) }) });
  assert.equal((await post({ src: 'search', kind: 'odds' })).status, 204);
  assert.equal(sent[0].url, pub.SUPABASE_URL + '/rest/v1/page_land');
  assert.deepEqual(JSON.parse(sent[0].options.body), { src: 'search', kind: 'odds' });
  assert.deepEqual(Object.keys(sent[0].options.headers).sort(), ['Content-Type', 'Prefer', 'apikey']);
  assert.ok(!JSON.stringify(sent[0]).includes('203.0.113.9') && !JSON.stringify(sent[0]).includes('UA-secret'));
  for (const bad of ['{', '[]', 'x'.repeat(101), JSON.stringify({ src: 'google', kind: 'odds' }), JSON.stringify({ src: 'x', kind: '/race/1' }),
                     JSON.stringify({ src: 'x' }), JSON.stringify({ src: 'x', kind: 'top', ref: 'https://t.co/a' })]) {
    assert.equal((await post(bad)).status, 400, bad.slice(0, 40));
  }
  assert.equal((await post({ src: 'x', kind: 'top' }, { Origin: 'https://evil.example' })).status, 403);
  assert.equal((await post({ src: 'x', kind: 'top' }, {})).status, 403);
  assert.equal(sent.length, 1);
  globalThis.fetch = async () => { throw new Error('down'); };
  assert.equal((await post({ src: 'x', kind: 'top' })).status, 204, 'Supabase が落ちていても 204');

  // 2) 名前は site/land.js・functions/api/land.js・migration で同じ
  const src = fs.readFileSync(path.join(root, 'site', 'land.js'), 'utf8');
  const arr = re => JSON.parse(re.exec(src)[1].replace(/'/g, '"'));
  assert.deepEqual(arr(/var SRCS = (\[[^\]]+\])/), land.SRCS);
  assert.deepEqual(arr(/var KINDS = (\[[^\]]+\])/), land.KINDS);
  const mig = fs.readFileSync(path.join(root, 'supabase', 'migrations', '20270101190000_page_land.sql'), 'utf8');
  const inList = col => JSON.parse('[' + new RegExp(`check \\(${col} in \\(([^)]+)\\)\\)`).exec(mig)[1].replace(/'/g, '"') + ']');
  assert.deepEqual(inList('src'), land.SRCS);
  assert.deepEqual(inList('kind'), land.KINDS);
  assert.match(mig, /grant insert \(src, kind\) on public\.page_land to anon;/);

  // 3) site/land.js：外から来た最初の1表示だけ、2つの名前を sendBeacon で送る
  function run({ referrer = '', href = 'https://teilog.com/odds', navType = 'navigate', webdriver = false, beacon = true } = {}) {
    const u = new URL(href), beacons = [];
    const win = { SITE_ROOT: '/' };
    const ctx = { window: win, document: { referrer }, location: { hostname: u.hostname, pathname: u.pathname, search: u.search },
      navigator: { webdriver, ...(beacon ? { sendBeacon: (url, body) => { beacons.push({ url, body: JSON.parse(body) }); return true; } } : {}) },
      performance: { getEntriesByType: () => [{ type: navType }] }, URL };
    vm.runInNewContext(src, ctx);
    return { beacons, api: win.__teilogLand };
  }
  assert.deepEqual(run({ referrer: 'https://www.google.com/' }).beacons, [{ url: '/api/land', body: { src: 'search', kind: 'odds' } }]);
  assert.deepEqual(run({ referrer: 'https://search.yahoo.co.jp/search?p=a', href: 'https://teilog.com/race/20270101/gamagori-10' }).beacons[0].body, { src: 'search', kind: 'race' });
  assert.deepEqual(run({ referrer: 'https://t.co/abc', href: 'https://teilog.com/' }).beacons[0].body, { src: 'x', kind: 'top' });
  assert.deepEqual(run({ referrer: 'https://note.com/teilog/n/x', href: 'https://teilog.com/results/20270101' }).beacons[0].body, { src: 'note', kind: 'results' });
  assert.deepEqual(run({ href: 'https://teilog.com/venue/tokoname' }).beacons[0].body, { src: 'direct', kind: 'venue' });
  assert.deepEqual(run({ href: 'https://teilog.com/?utm_source=x' }).beacons[0].body, { src: 'x', kind: 'top' });
  assert.deepEqual(run({ referrer: 'https://example.org/', href: 'https://teilog.com/racer/4910' }).beacons[0].body, { src: 'other', kind: 'racer' });
  // サイトの中の移動・再読み込み・戻る・自動操作のブラウザ・sendBeacon なしは送らない
  assert.equal(run({ referrer: 'https://teilog.com/odds', href: 'https://teilog.com/race/20270101/gamagori-10' }).beacons.length, 0);
  assert.equal(run({ referrer: 'https://www.google.com/', navType: 'reload' }).beacons.length, 0);
  assert.equal(run({ referrer: 'https://www.google.com/', navType: 'back_forward' }).beacons.length, 0);
  assert.equal(run({ referrer: 'https://www.google.com/', webdriver: true }).beacons.length, 0);
  assert.equal(run({ referrer: 'https://www.google.com/', beacon: false }).beacons.length, 0);
  // 送るのは2つの名前だけ（URL・リファラーは入れない）
  const b = run({ referrer: 'https://t.co/secret-path', href: 'https://teilog.com/odds?x=1' }).beacons[0];
  assert.deepEqual(Object.keys(b.body).sort(), ['kind', 'src']);
  assert.ok(!JSON.stringify(b).includes('secret-path'));
  const { api } = run();
  for (const [p, k] of [['/index.html', 'top'], ['/odds.html', 'odds'], ['/races/20261201', 'results'], ['/motor', 'motor'], ['/motors/kiryu', 'motor'], ['/targets', 'other']]) {
    assert.equal(api.kindOf(p), k, p);
  }
  console.log('test_land ok');
})().catch(e => { console.error(e); process.exit(1); });
