import { json, premiumData, unlocked } from '../../_premium.js';

// レースのモーター評価。Cookie が無い・期限切れ・パスワードが変わったあとは 401（数字は返さない）
export async function onRequestGet({ request, env }) {
  if (!(await unlocked(request, env))) return json({ error: 'locked' }, 401);
  const q = new URL(request.url).searchParams;
  const date = q.get('date') || '', venue = q.get('venue') || '', race = Number(q.get('race'));
  if (!/^20\d{6}$/.test(date) || !/^(0[1-9]|1[0-9]|2[0-4])$/.test(venue) || !Number.isInteger(race) || race < 1 || race > 12) {
    return json({ error: 'invalid request' }, 400);
  }
  return premiumData(env, { action: 'race', date, venue, race });
}
