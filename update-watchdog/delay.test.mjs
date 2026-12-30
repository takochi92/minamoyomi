import assert from 'node:assert/strict';
import fs from 'node:fs';
import {step, observeDelays, delayMessage} from './src/delay.mjs';
import {monitorCheck, UpdateMonitor} from './src/monitor.mjs';

// 1) 通知の決まり：Python（tools/delay_monitor.step）と同じ場面で同じ結果
const {cases} = JSON.parse(fs.readFileSync(new URL('./delay-cases.json', import.meta.url), 'utf8'));
for (const c of cases) {
  let mem = null; const out = [];
  for (const e of c.events) {
    const r = step(mem, e.obs, e.t * 60_000, 'd1'); mem = r.mem;
    if (r.msg) out.push({t:e.t, kind:r.msg.kind, ids:r.msg.ids, ...(r.msg.suppressed ? {suppressed:true} : {})});
  }
  assert.deepEqual(out, c.expect, c.name);
}

// 2) 更新の見張りに組み込んだとき：毎分読む monitor.json の変化で、全体の判定が変わったときだけ ntfy へ
const env = {DISPATCH_TOKEN_EXPIRES_ON:'2027-01-25', ADMIN_ALERTS_ENABLED:'true', ADMIN_ALERT_TOPIC:'test-topic', UPDATE_DISPATCH_TOKEN:'test-secret', DELAY_MONITOR_ENABLED:'true'};
function storage(){let v;return {get:async()=>structuredClone(v),put:async(_k,x)=>{v=structuredClone(x)},value:()=>v};}
const healthy = async () => ({state:'fresh', updated_at:'2026-12-30T10:00', ageMinutes:2});
const t0 = Date.parse('2026-12-30T01:00:00Z');   // 日本時間 10:00
let monitor = null, sent = [], monitorReads = 0, curT = t0;
const mon = (states, extra = {}) => ({schema:1, generated_at:new Date(t0).toISOString(), racing:true,
  checks:Object.entries(states).map(([id, state]) => ({id, state, detail:id + ' の詳しい文 test-secret は入れない'})), ...extra});
const request = async (url, options) => {
  if (url.startsWith('https://teilog.com/monitor.json')) {
    monitorReads++; assert.equal(options.headers, undefined, 'monitor.json は鍵なしで読む');
    if (monitor === 404) return new Response('', {status:404});
    return Response.json(monitor.fixedAt ? monitor : {...monitor, generated_at:new Date(curT - 60_000).toISOString()});   // ふだんは毎回の更新で新しくなる
  }
  assert.equal(url, 'https://ntfy.sh/'); sent.push(JSON.parse(options.body)); return new Response('', {status:200});
};
let store = storage();
const at = (m) => { curT = t0 + m * 60_000; return new Date(curT); };
// 入れたばかりで monitor.json がまだ無い：何もしない
monitor = 404;
await monitorCheck(store, env, at(0), request, healthy); await monitorCheck(store, env, at(1), request, healthy);
assert.equal(sent.length, 0, 'まだ一度も見ていない monitor.json の 404 では知らせない');
// ふだん（全部 ok・warn）
monitor = mon({exhibition:'warn', result:'ok', odds:'skip'});
for (let m = 2; m < 6; m++) await monitorCheck(store, env, at(m), request, healthy);
assert.equal(sent.length, 0);
// 展示が異常：1分目は待つ、2回続いたら1通
monitor = mon({exhibition:'ng', result:'ok'});
await monitorCheck(store, env, at(6), request, healthy); assert.equal(sent.length, 0, '1回だけでは知らせない');
await monitorCheck(store, env, at(7), request, healthy); assert.equal(sent.length, 1);
assert.match(sent[0].title, /表示の遅れ（異常）/); assert.match(sent[0].message, /展示/); assert.equal(sent[0].topic, 'test-topic');
for (let m = 8; m < 20; m++) await monitorCheck(store, env, at(m), request, healthy);
assert.equal(sent.length, 1, '同じ異常が続く間は送らない');
// monitor.json が読めなくなった（見たことがある）→ 判定はそのまま、「見張りの記録」は異常になるが、30分たたないと「追加」は送らない
monitor = 404;
await monitorCheck(store, env, at(20), request, healthy); await monitorCheck(store, env, at(21), request, healthy);
assert.equal(sent.length, 1);
assert.deepEqual(store.value().delay.checks.monitor.c, 'ng');
assert.equal(store.value().delay.checks.exhibition.c, 'ng', '読めない間に「戻った」ことにしない');
await monitorCheck(store, env, at(37), request, healthy);
assert.equal(sent.length, 2); assert.match(sent[1].title, /項目が増えました/); assert.match(sent[1].message, /monitor\.json を読めません（monitor-status-404）/);
// 戻る：30分 ok が続いてから1通
monitor = mon({exhibition:'ok', result:'ok'});
for (let m = 38; m < 68; m++) await monitorCheck(store, env, at(m), request, healthy);
assert.equal(sent.length, 2, '30分たつまで戻りを送らない');
await monitorCheck(store, env, at(68), request, healthy);
assert.equal(sent.length, 3); assert.match(sent[2].title, /戻りました/); assert.match(sent[2].message, /展示・見張りの記録/);
// 公開の間隔：締切まわりのレースがあるのに、最後の判定から20分（＝更新が止まった）→ 異常
monitor = {...mon({exhibition:'ok'}), generated_at:new Date(t0 + 60 * 60_000).toISOString(), fixedAt:true};
await monitorCheck(store, env, at(80), request, healthy); await monitorCheck(store, env, at(81), request, healthy);
assert.equal(sent.length, 4); assert.match(sent[3].message, /公開の間隔：最後の公開から 21分/);
// 鍵・トピックを状態にも通知にも残さない（monitor.json の文は 160字で切って入れるだけ）
assert.ok(!JSON.stringify(store.value()).includes('test-topic'));
for (const p of sent) assert.ok(!p.title.includes('test-secret'));
// 通知を切っているときは送らないが、判定は記録する
let quiet = storage(); sent = [];
monitor = mon({result:'ng'});
for (let m = 0; m < 3; m++) await monitorCheck(quiet, {...env, ADMIN_ALERTS_ENABLED:'false'}, at(m), request, healthy);
assert.equal(sent.length, 0); assert.equal(quiet.value().delay.overall, 'ng');
// DELAY_MONITOR_ENABLED が無ければ monitor.json を読まない（今の見張りの動きは変えない）
monitorReads = 0;
await monitorCheck(storage(), {...env, DELAY_MONITOR_ENABLED:undefined}, at(0), request, healthy);
assert.equal(monitorReads, 0);
// 時間外（2:00〜7:00）は読まない
monitorReads = 0;
await monitorCheck(storage(), env, at(0), request, async () => ({state:'outside-hours'}));
assert.equal(monitorReads, 0);
// /status に要約が出る（鍵・トピックなし）
const statusText = await (await new UpdateMonitor({storage:store}, env).fetch(new Request('https://internal/status'))).text();
const status = JSON.parse(statusText);
assert.equal(status.delay.overall, 'ng'); assert.deepEqual(status.delay.ng, ['publish_interval']);
assert.ok(!statusText.includes('test-topic') && !statusText.includes('test-secret'));
// monitor.json の形がおかしい・知らない項目は無視
await assert.rejects(observeDelays(at(0), async () => Response.json({schema:2})), /invalid-monitor/);
const o = await observeDelays(at(0), async () => Response.json(mon({exhibition:'ng', bogus:'ng', odds:'weird'})), 2);
assert.deepEqual(Object.keys(o.observed).sort(), ['exhibition', 'publish_interval']);
assert.equal(delayMessage({kind:'ok', ids:['result'], minutes:31}).title, '艇ろぐ：表示の遅れが戻りました');
console.log('delay monitor: shared notification cases, change-only alerts, unreadable monitor, stopped updates, quiet mode, status summary passed');
