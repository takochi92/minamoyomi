// 関数 live-exhibition：合言葉が合うときだけ、検査した値を live_exhibition に書く。名前は受け取らない。
const assert = require('node:assert/strict');
(async function () {
  const key = 'b'.repeat(64);
  const config = { SUPABASE_URL: 'https://db.example', SUPABASE_SERVICE_ROLE_KEY: 'service', TEILOG_LIVE_WRITE_KEY: key };
  let handler, writes = [], deletes = [], down = false;
  globalThis.Deno = { env: { get: (k) => config[k] }, serve: (fn) => { handler = fn; } };
  globalThis.fetch = async function (url, options) {
    const u = new URL(url);
    assert.equal(u.hostname, 'db.example');
    assert.equal(options.headers.get('Authorization'), 'Bearer service');
    if (down) return new Response(null, { status: 500 });
    if (options.method === 'POST') {
      assert.equal(u.pathname, '/rest/v1/live_exhibition'); assert.equal(u.searchParams.get('on_conflict'), 'race_key');
      assert.match(options.headers.get('Prefer'), /resolution=merge-duplicates/);
      writes.push(JSON.parse(options.body)); return new Response(null, { status: 201 });
    }
    if (options.method === 'DELETE') { deletes.push(u.searchParams.get('race_date')); return new Response(null, { status: 204 }); }
    throw Error('unexpected ' + options.method);
  };
  await import('../supabase/functions/live-exhibition/index.ts');
  const { liveRow, oldestKept } = await import('../supabase/functions/live-exhibition/logic.mjs');
  const now = Date.now();
  const today = new Date(now + 9 * 3600000).toISOString().slice(0, 10).replaceAll('-', '');
  const good = () => ({ race_key: today + '-09-06',
    boats: [1, 2, 3, 4, 5, 6].map((f) => ({ frame: f, exhibit_time: 6.6 + f / 100, tilt: f === 1 ? -0.5 : 0, name: '選手' + f })),
    start_exhibition: [1, 2, 3, 4, 5, 6].map((c) => ({ course: c, frame: c, st: c === 1 ? -0.02 : 0.1 + c / 100, flag: c === 1 ? 'F' : '' })),
    weather: { as_of: '14:55', weather: '曇り', wind_speed: 4, wave_cm: 3, air_temp: 12, water_temp: 11, wind_dir: 10 },
    official_seen_at: new Date(now).toISOString() });
  const call = (body, k = key, method = 'POST') => handler(new Request('https://fn.example/live-exhibition', {
    method, headers: k ? { 'x-teilog-live-key': k, 'content-type': 'application/json' } : {}, body: method === 'POST' ? JSON.stringify(body) : undefined }));

  assert.equal((await call(null, key, 'GET')).status, 405);
  assert.equal((await call(good(), null)).status, 401);                       // 合言葉なし
  assert.equal((await call(good(), 'c'.repeat(64))).status, 401);             // ちがう合言葉
  assert.equal((await call(good(), 'short')).status, 401);
  assert.equal(writes.length, 0);
  const r = await call(good());
  assert.equal(r.status, 204);
  assert.equal(writes.length, 1);
  const row = writes[0];
  assert.deepEqual(Object.keys(row).sort(), ['boats', 'jcd', 'official_seen_at', 'race_date', 'race_key', 'rno', 'start_exhibition', 'weather', 'written_at']);
  assert.equal(row.race_date, today.slice(0, 4) + '-' + today.slice(4, 6) + '-' + today.slice(6));
  assert.equal(row.jcd, '09'); assert.equal(row.rno, 6);
  assert.ok(!JSON.stringify(row).includes('選手'), '名前は書かない');
  assert.deepEqual(row.boats[0], { frame: 1, exhibit_time: 6.61, tilt: -0.5 });
  assert.deepEqual(row.start_exhibition[0], { course: 1, frame: 1, st: -0.02, flag: 'F' });
  assert.deepEqual(row.weather, { as_of: '14:55', weather: '曇り', wind_speed: 4, wave_cm: 3, air_temp: 12, water_temp: 11 });
  assert.deepEqual(deletes, ['lt.' + oldestKept(now)]);                        // 2日より前の行を片づける
  // こわれた値・ほかの日の値は書かない
  const bad = [
    (b) => { b.race_key = today + '-25-01'; }, (b) => { b.race_key = '20200101-09-06'; }, (b) => { b.race_key = today + '-09-13'; },
    (b) => { b.boats[1].frame = 1; }, (b) => { b.boats[0].exhibit_time = 9.9; }, (b) => { b.boats[0].exhibit_time = '6.6'; },
    (b) => { b.boats.forEach((x) => { x.exhibit_time = null; }); }, (b) => { b.boats[0].tilt = 5; },
    (b) => { b.start_exhibition[1].course = 1; }, (b) => { b.start_exhibition[0].flag = '<b>'; }, (b) => { b.start_exhibition[0].st = 3; },
    (b) => { b.weather.weather = '<script>'; }, (b) => { b.weather.wind_speed = 99; }, (b) => { b.weather.as_of = '1455'; },
    (b) => { b.official_seen_at = '2020-01-01T00:00:00Z'; }, (b) => { b.boats = []; }, (b) => { b.boats.push({ frame: 7, exhibit_time: 6.7 }); },
  ];
  for (const change of bad) { const b = good(); change(b); assert.equal(liveRow(b, now), null, change.toString()); assert.equal((await call(b)).status, 400); }
  assert.equal(writes.length, 1);
  const partial = good(); partial.boats[5].exhibit_time = null; partial.start_exhibition = []; delete partial.weather;
  assert.deepEqual(liveRow(partial, now).start_exhibition, []); assert.equal(liveRow(partial, now).weather, null);
  assert.equal((await handler(new Request('https://fn.example', { method: 'POST', headers: { 'x-teilog-live-key': key }, body: '{' }))).status, 400);
  assert.equal((await handler(new Request('https://fn.example', { method: 'POST', headers: { 'x-teilog-live-key': key }, body: 'x'.repeat(9000) }))).status, 413);
  down = true;
  assert.equal((await call(good())).status, 503);                              // 保存できなければ 503（常駐は次の読みで送り直す）
  config.TEILOG_LIVE_WRITE_KEY = '';
  down = false;
  assert.equal((await call(good(), '')).status, 401);                          // 合言葉が未設定なら、だれも書けない
  assert.equal((await call(good())).status, 401);
  console.log('live-exhibition function ok');
})().catch((e) => { console.error(e); process.exit(1); });
