// 艇ろぐプレミアムのパスワードゲート（Cloudflare Pages Functions。サイトと同じドメインで動く）。
// 設定（Cloudflare Pages → Settings → Variables and Secrets。コードには書かない）
//   TEILOG_PREMIUM_PASSWORD     今月のパスワード。毎月ここを書きかえるだけで差し替わる
//   TEILOG_PREMIUM_GATE_KEY     Supabase の関数 premium と同じ値（64桁の16進数）。サーバー同士の鍵
//   TEILOG_PREMIUM_FUNCTION_URL Supabase の関数 premium の URL（空なら下の既定値）
// 合っていれば、その月の末日（日本時間）まで有効な Cookie（HttpOnly）を出す。
// Cookie はパスワードで署名するので、パスワードを変えると前の Cookie は使えなくなる。
const COOKIE = 'teilog_premium';
const DEFAULT_FUNCTION = 'https://xkibgkdniwlfocwpmuzy.supabase.co/functions/v1/premium';
const JST = 9 * 3600 * 1000;
const enc = new TextEncoder();

export const headers = { 'Cache-Control': 'private, no-store', 'Content-Type': 'application/json; charset=utf-8' };
export const json = (data, status = 200, extra = {}) =>
  new Response(JSON.stringify(data), { status, headers: { ...headers, ...extra } });

const password = env => {
  const p = env?.TEILOG_PREMIUM_PASSWORD;
  return typeof p === 'string' && p.length >= 8 ? p : '';
};

// 日本時間でその月の末日 23:59:59 の時刻（ミリ秒）
export function monthEnd(now = Date.now()) {
  const jst = new Date(now + JST);
  return Date.UTC(jst.getUTCFullYear(), jst.getUTCMonth() + 1, 1) - JST - 1000;
}

async function sign(key, message) {
  const k = await crypto.subtle.importKey('raw', enc.encode(key), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const sig = new Uint8Array(await crypto.subtle.sign('HMAC', k, enc.encode(message)));
  return btoa(String.fromCharCode(...sig)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function same(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

// 長さや中身で時間が変わらないよう、両方を同じ鍵で署名してから比べる
export async function passwordMatches(env, supplied) {
  const p = password(env);
  if (!p || typeof supplied !== 'string' || supplied.length > 200) return false;
  return same(await sign('teilog-premium-compare', supplied), await sign('teilog-premium-compare', p));
}

export async function issue(env, now = Date.now()) {
  const exp = Math.floor(monthEnd(now) / 1000);
  const value = `v1.${exp}.${await sign(password(env), 'teilog-premium/v1/' + exp)}`;
  return { value, expires: exp * 1000 };
}

export function cookie(value, expires) {
  return `${COOKIE}=${value}; Path=/; Expires=${new Date(expires).toUTCString()}; HttpOnly; Secure; SameSite=Lax`;
}

export const clearCookie = () => `${COOKIE}=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT; HttpOnly; Secure; SameSite=Lax`;

export async function unlocked(request, env, now = Date.now()) {
  const p = password(env);
  if (!p) return false;
  const raw = (request.headers.get('Cookie') || '').split(/;\s*/).find(x => x.startsWith(COOKIE + '='));
  const m = /^v1\.(\d{10})\.([A-Za-z0-9_-]{43})$/.exec(raw ? raw.slice(COOKIE.length + 1) : '');
  if (!m || Number(m[1]) * 1000 <= now) return false;
  return same(m[2], await sign(p, 'teilog-premium/v1/' + m[1]));
}

export function sameOrigin(request) {
  const from = request.headers.get('Origin');
  return !from || from === new URL(request.url).origin;
}

// 認証を確かめたあとで、Supabase の関数 premium から評価を読む
export async function premiumData(env, body) {
  const key = env?.TEILOG_PREMIUM_GATE_KEY;
  if (!/^[a-f0-9]{64}$/.test(key || '')) return json({ error: 'not configured' }, 503);
  let r;
  try {
    r = await fetch(env.TEILOG_PREMIUM_FUNCTION_URL || DEFAULT_FUNCTION, {
      method: 'POST', redirect: 'follow', signal: AbortSignal.timeout(15000),
      headers: { 'Content-Type': 'application/json', 'x-premium-gate-key': key },
      body: JSON.stringify(body),
    });
  } catch (e) {
    // 診断用：例外の名前だけを返す（TimeoutError／TypeError など）。鍵やメッセージは含めない
    return json({ error: 'temporarily unavailable', upstream: 'fetch_error', name: String(e?.name || 'Error').slice(0, 40) }, 503);
  }
  if (!r.ok) return json({ error: r.status === 400 ? 'invalid request' : 'temporarily unavailable', upstream: r.status }, r.status === 400 ? 400 : 503);
  return json(await r.json());
}
