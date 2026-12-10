// トップページの直帰・滞在ビーコン（site/dwell.js の navigator.sendBeacon）を受け、
// Supabase の page_dwell に1行だけ入れる。IP・UA・Cookie は読まない・送らない。
// 返事は常に 204（中身を返さない）。premium の /api/premium/* とは別のパス。
import { SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY } from '../_supabase_public.js';

const ORIGINS = /^https:\/\/(?:teilog\.com|www\.teilog\.com|(?:[a-z0-9-]+\.)?teilog\.pages\.dev)$/;
const FIELDS = ['stayed_10s', 'scrolled_50pct', 'clicked_race'];
const done = (status = 204) => new Response(null, { status, headers: { 'Cache-Control': 'no-store' } });

export function parse(text) {
  if (typeof text !== 'string' || text.length > 200) return null;
  let v;
  try { v = JSON.parse(text); } catch (_) { return null; }
  if (!v || typeof v !== 'object' || Array.isArray(v) || v.page !== '/') return null;
  const keys = Object.keys(v).sort().join(',');
  if (keys !== ['page', ...FIELDS].sort().join(',')) return null;
  if (!FIELDS.every(k => typeof v[k] === 'boolean')) return null;
  return { page: '/', stayed_10s: v.stayed_10s, scrolled_50pct: v.scrolled_50pct, clicked_race: v.clicked_race };
}

export async function onRequestPost({ request, env, waitUntil }) {
  if (!ORIGINS.test(request.headers.get('Origin') || '')) return done(403);
  const row = parse(await request.text());
  if (!row) return done(400);
  const url = (env && env.TEILOG_DWELL_SUPABASE_URL) || SUPABASE_URL;
  const insert = fetch(url + '/rest/v1/page_dwell', {
    method: 'POST',
    headers: { apikey: SUPABASE_PUBLISHABLE_KEY, 'Content-Type': 'application/json', Prefer: 'return=minimal' },
    body: JSON.stringify(row),
  }).catch(() => null);
  if (typeof waitUntil === 'function') waitUntil(insert); else await insert;
  return done();
}
