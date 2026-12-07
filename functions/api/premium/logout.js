import { clearCookie, json, sameOrigin } from '../../_premium.js';

export async function onRequestPost({ request }) {
  if (!sameOrigin(request)) return json({ ok: false }, 403);
  return json({ ok: true }, 200, { 'Set-Cookie': clearCookie() });
}
