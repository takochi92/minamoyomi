import { json, premiumData, unlocked } from '../../_premium.js';

// プレミアム版モーター相場（全場）。Cookie が無ければ 401（数字は返さない）
export async function onRequestGet({ request, env }) {
  if (!(await unlocked(request, env))) return json({ error: 'locked' }, 401);
  return premiumData(env, { action: 'motors' });
}
