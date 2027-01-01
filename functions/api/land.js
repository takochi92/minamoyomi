// 流入の内訳（site/land.js の navigator.sendBeacon）を受け、Supabase の page_land に1行だけ入れる（2027-01-01）。
// 入れるのは来た元の種類 src とページの種類 kind の2つだけ。IP・UA・Cookie・URL は読まない・送らない。
// page_land がまだ無い（migration 前）ときも、ページ側には 204（表示を止めない）。/api/dwell とは別のパス・別の表。
import { SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY } from '../_supabase_public.js';

const ORIGINS = /^https:\/\/(?:teilog\.com|www\.teilog\.com|(?:[a-z0-9-]+\.)?teilog\.pages\.dev)$/;
export const SRCS = ['search', 'x', 'note', 'direct', 'other'];
export const KINDS = ['top', 'odds', 'race', 'results', 'venue', 'racer', 'motor', 'other'];
const done = (status = 204) => new Response(null, { status, headers: { 'Cache-Control': 'no-store' } });

export function parse(text) {
  if (typeof text !== 'string' || text.length > 100) return null;
  let v;
  try { v = JSON.parse(text); } catch (_) { return null; }
  if (!v || typeof v !== 'object' || Array.isArray(v) || Object.keys(v).sort().join(',') !== 'kind,src') return null;
  if (!SRCS.includes(v.src) || !KINDS.includes(v.kind)) return null;
  return { src: v.src, kind: v.kind };
}

export async function onRequestPost({ request, env, waitUntil }) {
  if (!ORIGINS.test(request.headers.get('Origin') || '')) return done(403);
  const row = parse(await request.text());
  if (!row) return done(400);
  const url = (env && env.TEILOG_DWELL_SUPABASE_URL) || SUPABASE_URL;
  const insert = fetch(url + '/rest/v1/page_land', {
    method: 'POST',
    headers: { apikey: SUPABASE_PUBLISHABLE_KEY, 'Content-Type': 'application/json', Prefer: 'return=minimal' },
    body: JSON.stringify(row),
  }).catch(() => null);
  if (typeof waitUntil === 'function') waitUntil(insert); else await insert;
  return done();
}
