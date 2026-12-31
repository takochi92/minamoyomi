// 表示の遅れ・欠落の見張り（2026-12-30）。update-races が公開する monitor.json（tools/delay_monitor.py の判定）を毎分読み、
// 全体の判定（正常／異常）が変わったときだけ ntfy で知らせる。決まりは tools/delay_monitor.py の step() と同じ
// （両方を delay-cases.json の同じ場面で試す）。monitor.json には公開してよい数字と文だけが入っている（鍵・利用者の情報なし）。
export const CONFIRM_NG_MS = 60_000;        // ng が1分以上続いたら（2回続けて見たら）その項目は「異常」
export const CONFIRM_OK_MS = 30 * 60_000;   // ng でない状態が30分続いたら「戻った」
export const ADD_EVERY_MS = 30 * 60_000;    // 異常の間に増えた項目は、前の通知から30分以上あけて「追加」
export const ADD_DAILY_CAP = 4;             // 「追加」は1日4通まで。「異常」「戻り」は上限なし
export const PUBLISH_NG_MINUTES = 20;       // 締切まわりのレースがあるのに、最後の公開から20分 → 公開の間隔が異常
export const LABELS = {
  exhibition:'展示', result:'結果', odds:'オッズ', delay_cancel:'遅延・中止', summary_strip:'要約帯', absent:'欠場',
  publish_interval:'公開の間隔', run_duration:'1回の更新の長さ', fetch_errors:'取得失敗', file_count:'送るファイル数',
  checkout:'checkout', premium:'プレミアムの鮮度', jobs:'定期の仕事', result_table:'結果の表（着順・ST）', live_feed:'展示速報の送り手（homesv）', monitor:'見張りの記録（monitor.json）',
};
const STATES = new Set(['ok','warn','ng','skip']);

export function step(mem, observed, nowMs, day) {
  mem = structuredClone(mem || {});
  const checks = mem.checks || (mem.checks = {});
  for (const id of [...new Set([...Object.keys(checks), ...Object.keys(observed)])].sort()) {
    const obs = observed[id] || 'ok';
    const c = checks[id] || (checks[id] = {c:'ok', p:null});
    if (obs === c.c) { c.p = null; continue; }
    c.p = c.p ?? nowMs;
    if (nowMs - c.p >= (obs === 'ng' ? CONFIRM_NG_MS : CONFIRM_OK_MS)) { c.c = obs; c.p = null; }
  }
  const ng = Object.keys(checks).filter(id => checks[id].c === 'ng').sort();
  const was = mem.overall || 'ok';
  let msg = null;
  if (was === 'ok' && ng.length) { msg = {kind:'ng', ids:ng}; mem.reported = ng; mem.since = nowMs; }
  else if (was === 'ng' && !ng.length) {
    msg = {kind:'ok', ids:mem.reported || [], minutes:Math.round((nowMs - (mem.since || nowMs)) / 60_000)};
    mem.reported = []; mem.since = null;
  } else if (was === 'ng') {
    const fresh = ng.filter(id => !(mem.reported || []).includes(id));
    if (fresh.length && nowMs - (mem.last || 0) >= ADD_EVERY_MS) {
      msg = {kind:'add', ids:fresh}; mem.reported = [...new Set([...(mem.reported || []), ...fresh])].sort();
    }
  }
  mem.overall = ng.length ? 'ng' : 'ok';
  if (msg) {
    const sent = mem.sent && mem.sent.day === day ? mem.sent : (mem.sent = {day, n:0, add:0, suppressed:0});
    if (msg.kind === 'add' && sent.add >= ADD_DAILY_CAP) { sent.suppressed++; msg.suppressed = true; }
    else { sent.n++; if (msg.kind === 'add') sent.add++; mem.last = nowMs; }
  }
  return {mem, msg};
}

// monitor.json を読んで、項目ごとの ok/ng と文を返す。読めない・形がおかしいときは例外（呼ぶ側は判定を変えない）
export async function observeDelays(now, request, freshnessAgeMinutes) {
  const response = await request('https://teilog.com/monitor.json?watchdog=' + now.getTime(), {cache:'no-store', signal:AbortSignal.timeout(10_000)});
  if (!response.ok) throw new Error('monitor-status-' + response.status);
  const rep = await response.json();
  if (rep?.schema !== 1 || !Array.isArray(rep.checks) || typeof rep.generated_at !== 'string') throw new Error('invalid-monitor');
  const generated = Date.parse(rep.generated_at);
  if (!Number.isFinite(generated)) throw new Error('invalid-monitor-time');
  const observed = {}, details = {};
  for (const c of rep.checks.slice(0, 40)) {
    if (!c || !Object.hasOwn(LABELS, c.id) || !STATES.has(c.state)) continue;
    if (c.state !== 'skip') observed[c.id] = c.state === 'ng' ? 'ng' : 'ok';
    details[c.id] = String(c.detail || '').replace(/[\r\n]+/g, ' ').slice(0, 160);
  }
  // 公開の間隔は外からしか見えない：締切まわりのレースがあった最後の判定から、公開も判定も20分来ていなければ異常
  const age = Math.max(Math.floor((now.getTime() - generated) / 60_000), Number.isFinite(freshnessAgeMinutes) ? freshnessAgeMinutes : 0);
  if (rep.racing === true) {
    observed.publish_interval = age >= PUBLISH_NG_MINUTES ? 'ng' : 'ok';
    details.publish_interval = '最後の公開から ' + age + '分';
  }
  return {observed, details, generatedAt:rep.generated_at, ageMinutes:age};
}

export function delayMessage(msg, details) {
  const names = msg.ids.map(id => LABELS[id] || id).join('・');
  if (msg.kind === 'ok') return {title:'艇ろぐ：表示の遅れが戻りました', message:'正常に戻りました（' + names + '。約' + msg.minutes + '分）', tags:['white_check_mark']};
  return {title:msg.kind === 'ng' ? '艇ろぐ：表示の遅れ（異常）' : '艇ろぐ：表示の遅れ（項目が増えました）',
    message:msg.ids.map(id => '・' + (LABELS[id] || id) + '：' + (details?.[id] || '')).join('\n').slice(0, 1500), tags:['warning']};
}
