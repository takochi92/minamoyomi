import { cookie, issue, json, passwordMatches, sameOrigin } from '../../_premium.js';

export async function onRequestPost({ request, env }) {
  if (!sameOrigin(request)) return json({ ok: false }, 403);
  if (!env?.TEILOG_PREMIUM_PASSWORD) return json({ ok: false, error: 'not configured' }, 503);
  const raw = await request.text();
  let body = null;
  try { body = raw.length <= 1000 ? JSON.parse(raw) : null; } catch (_) { body = null; }
  if (!(await passwordMatches(env, body?.password))) {
    await new Promise(r => setTimeout(r, 400));   // 総当たりを遅くする
    return json({ ok: false }, 401);
  }
  const { value, expires } = await issue(env);
  const until = new Date(expires + 9 * 3600000).toISOString().slice(0, 10);
  return json({ ok: true, until }, 200, { 'Set-Cookie': cookie(value, expires) });
}
