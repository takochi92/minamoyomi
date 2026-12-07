import { json, unlocked } from '../../_premium.js';

// 開いているかどうかだけ返す（中身の数字は返さない）
export async function onRequestGet({ request, env }) {
  return json({ unlocked: await unlocked(request, env) });
}
