// 展示の速報を表に書く前の検査（homesv から来た値をそのまま信じない）。数字の範囲は「壊れた値をはじく」ための広めの幅。
// 名前・登録番号は受け取らない。返すのは表の1行（live_exhibition）か null。
const num = (v, lo, hi) => typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi;
const orNull = (v, lo, hi) => v === null || v === undefined ? null : (num(v, lo, hi) ? Math.round(v * 100) / 100 : undefined);
const DAY = 86400000;
const jst = (ms) => new Date(ms + 9 * 3600000).toISOString().slice(0, 10);

export function liveRow(body, nowMs = Date.now()) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return null;
  const m = typeof body.race_key === 'string' && /^(\d{4})(\d{2})(\d{2})-(\d{2})-(\d{2})$/.exec(body.race_key);
  if (!m) return null;
  const date = `${m[1]}-${m[2]}-${m[3]}`, jcd = m[4], rno = Number(m[5]);
  if (Number(jcd) < 1 || Number(jcd) > 24 || rno < 1 || rno > 12) return null;
  if (![jst(nowMs - DAY), jst(nowMs), jst(nowMs + DAY)].includes(date)) return null;   // 今日の前後1日だけ
  if (!Array.isArray(body.boats) || body.boats.length < 1 || body.boats.length > 6) return null;
  const frames = new Set(), boats = [];
  for (const b of body.boats) {
    if (!b || !Number.isInteger(b.frame) || b.frame < 1 || b.frame > 6 || frames.has(b.frame)) return null;
    const t = orNull(b.exhibit_time, 5.5, 8.5), tilt = orNull(b.tilt, -1, 3.5);
    if (t === undefined || tilt === undefined) return null;
    frames.add(b.frame); boats.push({ frame: b.frame, exhibit_time: t, tilt });
  }
  if (!boats.some((b) => b.exhibit_time !== null)) return null;                        // 展示タイムが1つも無ければ書かない
  const se = body.start_exhibition ?? [];
  if (!Array.isArray(se) || se.length > 6) return null;
  const courses = new Set(), seFrames = new Set(), start = [];
  for (const x of se) {
    if (!x || !Number.isInteger(x.course) || x.course < 1 || x.course > 6 || courses.has(x.course)) return null;
    if (!Number.isInteger(x.frame) || x.frame < 1 || x.frame > 6 || seFrames.has(x.frame)) return null;
    const st = orNull(x.st, -1, 1.5), flag = x.flag ?? '';
    if (st === undefined || !['', 'F', 'L'].includes(flag)) return null;
    courses.add(x.course); seFrames.add(x.frame); start.push({ course: x.course, frame: x.frame, st, flag });
  }
  let weather = null;
  if (body.weather !== undefined && body.weather !== null) {
    const w = body.weather;
    if (typeof w !== 'object' || Array.isArray(w)) return null;
    weather = {};
    if (w.as_of !== undefined && w.as_of !== null && w.as_of !== '') {
      if (typeof w.as_of !== 'string' || !/^\d{1,2}:\d{2}$/.test(w.as_of)) return null;
      weather.as_of = w.as_of;
    }
    if (w.weather !== undefined && w.weather !== null && w.weather !== '') {
      if (typeof w.weather !== 'string' || !/^[぀-ヿ一-鿿]{1,6}$/.test(w.weather)) return null;
      weather.weather = w.weather;
    }
    for (const [k, lo, hi] of [['wind_speed', 0, 40], ['wave_cm', 0, 200], ['air_temp', -20, 45], ['water_temp', -5, 40]]) {
      const v = orNull(w[k], lo, hi);
      if (v === undefined) return null;
      if (v !== null) weather[k] = v;
    }
  }
  const seen = typeof body.official_seen_at === 'string' ? Date.parse(body.official_seen_at) : NaN;
  if (!Number.isFinite(seen) || Math.abs(seen - nowMs) > DAY) return null;
  return { race_key: body.race_key, race_date: date, jcd, rno, boats, start_exhibition: start, weather,
           official_seen_at: new Date(seen).toISOString(), written_at: new Date(nowMs).toISOString() };
}

export const oldestKept = (nowMs = Date.now()) => jst(nowMs - 2 * DAY);   // これより前の日付の行は消す
