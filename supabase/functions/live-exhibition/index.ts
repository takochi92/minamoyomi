// 展示の速報を live_exhibition に書く（homesv の常駐 tools/live_exhibition_poller.py から来る）。
// 合言葉 x-teilog-live-key（Secrets の TEILOG_LIVE_WRITE_KEY、64桁の16進）が合うときだけ書く。ブラウザからは来ない（CORS なし）。
import { timingSafeEqual } from 'node:crypto';
import { Buffer } from 'node:buffer';
import { liveRow, oldestKept } from './logic.mjs';

const env = (key: string) => Deno.env.get(key) || '';
const base = env('SUPABASE_URL');
const service = env('SUPABASE_SERVICE_ROLE_KEY');
const reply = (status: number) => new Response(null, { status, headers: { 'Cache-Control': 'no-store' } });

function validKey(supplied: string | null) {
  const stored = env('TEILOG_LIVE_WRITE_KEY');
  return supplied !== null && /^[a-f0-9]{64}$/.test(stored) && /^[a-f0-9]{64}$/.test(supplied) &&
    timingSafeEqual(Buffer.from(stored), Buffer.from(supplied));
}

async function rest(path: string, method: string, body?: unknown, prefer?: string) {
  const headers = new Headers({ apikey: service, Authorization: 'Bearer ' + service, 'Content-Type': 'application/json' });
  if (prefer) headers.set('Prefer', prefer);
  return fetch(base + '/rest/v1/' + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(8000), redirect: 'error',
  });
}

Deno.serve(async (req: Request) => {
  if (req.method !== 'POST') return reply(405);
  if (!validKey(req.headers.get('x-teilog-live-key'))) return reply(401);
  const text = await req.text();
  if (text.length > 8000) return reply(413);
  let body: unknown;
  try { body = JSON.parse(text); } catch (_) { return reply(400); }
  const row = liveRow(body);
  if (!row) return reply(400);
  const put = await rest('live_exhibition?on_conflict=race_key', 'POST', row, 'resolution=merge-duplicates,return=minimal').catch(() => null);
  if (!put || !put.ok) return reply(503);
  // 古い行を片づける（失敗しても書き込みは成功として返す）
  await rest('live_exhibition?race_date=lt.' + oldestKept(), 'DELETE', undefined, 'return=minimal').catch(() => null);
  return reply(204);
});
