export function calendarDay(value) {
  if (typeof value !== "string" || !/^20\d{6}$/.test(value)) return null;
  const iso = value.replace(/^(....)(..)(..)$/, "$1-$2-$3");
  const stamp = Date.parse(iso);
  return Number.isFinite(stamp) && new Date(stamp).toISOString().startsWith(iso + "T") ? stamp : null;
}

export function paidSubscription(list, priceIds, now = Date.now() / 1000) {
  return list.some(sub =>
    sub.status === "active" &&
    sub.items?.data?.some(item =>
      priceIds.includes(item.price?.id) && item.current_period_end > now &&
      (!sub.cancel_at || sub.cancel_at > now)));
}

export function validSnapshot(snapshot, today) {
  const cutoff = calendarDay(snapshot?.through);
  const yesterday = calendarDay(today) - 86400000;
  if (snapshot?.version !== 1 || cutoff === null || cutoff > yesterday || cutoff < yesterday - 2 * 86400000) return false;
  const entries = Object.entries(snapshot.venues || {});
  return entries.length > 0 && entries.every(([venue, field]) => {
    const period = calendarDay(field?.period);
    if (!/^(0[1-9]|1[0-9]|2[0-4])$/.test(venue) || period === null || period > cutoff) return false;
    function validScore(m, minimumRuns) {
      const observed = calendarDay(m?.through);
      return observed !== null && observed >= period && observed <= cutoff &&
        Number.isFinite(m.venue_delta) && Number.isFinite(m.delta) &&
        Number.isInteger(m.runs) && m.runs >= minimumRuns &&
        Number.isInteger(m.field) && m.field >= 12;
    }
    const motors = Object.entries(field.motors || {});
    const baseValid = motors.every(([motor, data]) =>
      /^[1-9]\d{0,2}$/.test(motor) && Object.keys(data || {}).length > 0 &&
      Object.entries(data).every(([key, m]) =>
        ["exhibition", "straight", "adjusted"].includes(key) && /^[SABCD]$/.test(m?.grade) &&
        validScore(m, 6) && Number.isInteger(m.meetings) && m.meetings >= 1 &&
        // The rider-adjusted rating reads every finished meeting in the 45-day window.
        (key === "adjusted" ? m.meetings <= 15 && Number.isInteger(m.riders) && m.riders >= 2 : m.meetings <= 3)));
    const pairings = Object.entries(field.pairings || {});
    const pairsValid = pairings.every(([motor, riders]) =>
      /^[1-9]\d{0,2}$/.test(motor) && Object.entries(riders || {}).every(([rider, scores]) =>
        /^\d{4}$/.test(rider) && Object.entries(scores || {}).every(([key, m]) => {
          const start = calendarDay(m?.start);
          // 前節から引き継いだ値（carried）は、今節の走数が1走からでも出す
          const from = m?.carried === undefined ? null : calendarDay(m.carried?.start);
          const carried = m?.carried === undefined ? false : from !== null && start !== null && from >= period && from < start &&
            Number.isFinite(m.carried.delta) && typeof m.carried.title === "string" && m.carried.title.length <= 200;
          if (m?.carried !== undefined && !carried) return false;
          return (key === "turn" ||
            ((key === "overall" || (key === "acceleration" && ["02", "04", "05", "07", "08", "09", "10", "14", "15", "16", "17", "19", "20", "21", "22", "23", "24"].includes(venue))) && Number.isInteger(m?.index))) &&
            /^[ABCD]$/.test(m?.grade) && validScore(m, carried ? 1 : 3) && m.meetings === 1 &&
            start !== null && start >= period && start <= calendarDay(m.through) &&
            typeof m.title === "string" && m.title.length > 0 && m.title.length <= 200;
        })));
    return (motors.length > 0 || pairings.length > 0) && baseValid && pairsValid;
  });
}

export function matchesMotorPeriod(snapshot, ledger, date, venue) {
  const raceDay = calendarDay(date);
  const ledgerDay = calendarDay(ledger?.date);
  const pending = calendarDay(ledger?.pending?.[venue]);
  const start = calendarDay(ledger?.venues?.[venue]?.date);
  return raceDay !== null && ledgerDay !== null && ledgerDay >= raceDay &&
    (pending === null || pending > raceDay) && start !== null && start < raceDay &&
    snapshot?.venues?.[venue]?.period === ledger.venues[venue].date;
}

export function raceEvaluation(snapshot, date, venue, frames, title = "") {
  const raceDay = calendarDay(date);
  const cutoff = calendarDay(snapshot?.through);
  if (raceDay === null || cutoff === null || raceDay <= cutoff || raceDay - cutoff > 3 * 86400000) return null;
  const field = snapshot.venues?.[venue];
  if (!field?.motors) return null;
  return { through: snapshot.through, rows: frames.map(({ frame, motor }) => {
    // まわり足・総合は号機ごとの最新の値（今節の走りで更新したもの。今節まだ走っていなければ前節の最終値）
    const metrics = { ...field.motors[String(motor)], ...latestPairing(field.pairings?.[motor]) };
    return { frame, motor, metrics };
  }) };
}

// 号機の まわり足・立ち上がり・総合 を、いちばん新しい節の値で1つにまとめる（選手の点数は差し引き済み）
function latestPairing(riders) {
  const out = {};
  for (const scores of Object.values(riders || {})) {
    for (const [key, score] of Object.entries(scores || {})) {
      if (calendarDay(score?.through) === null) continue;
      const seen = out[key];
      if (!seen || seen.start < score.start || (seen.start === score.start && seen.through < score.through)) out[key] = score;
    }
  }
  return out;
}

// プレミアム版モーター相場：場ごとに、モーターの展示・直線（モーター単位）と、
// まわり足・総合（前節の値を引き継ぎ、今節の走りで更新した最新の値）を S〜D の評価だけで返す。
// モーターの入れ替え中・入れ替え直後の場は出さない（古いモーターの評価を引きつがない）。
export function motorTable(snapshot, ledger, today) {
  const day = calendarDay(today);
  const cutoff = calendarDay(snapshot?.through);
  if (day === null || cutoff === null || cutoff >= day || day - cutoff > 3 * 86400000) return null;
  const venues = {};
  for (const [venue, field] of Object.entries(snapshot.venues || {})) {
    const start = calendarDay(ledger?.venues?.[venue]?.date);
    const pending = calendarDay(ledger?.pending?.[venue]);
    if (start === null || start >= day || (pending !== null && pending <= day) || field?.period !== ledger.venues[venue].date) continue;
    const motors = {};
    for (const [motor, scores] of Object.entries(field.motors || {})) {
      for (const key of ["exhibition", "straight"]) {
        if (/^[SABCD]$/.test(scores?.[key]?.grade || "")) (motors[motor] ||= {})[key] = scores[key].grade;
      }
    }
    for (const [motor, riders] of Object.entries(field.pairings || {})) {
      const latest = latestPairing(riders);
      for (const key of ["turn", "overall"]) {
        if (/^[ABCD]$/.test(latest[key]?.grade || "")) (motors[motor] ||= {})[key] = latest[key].grade;
      }
    }
    if (Object.keys(motors).length) venues[venue] = { period: field.period, motors };
  }
  // 新モーターで評価がまだない場は、黙って消さずに「○節目のため集計中」と出せるよう節の数を返す
  const collecting = {};
  for (const venue of Object.keys(ledger?.meetings || {})) {
    const n = meetingNo(ledger, venue, today);
    if (n && !venues[venue]) collecting[venue] = n;
  }
  return { through: snapshot.through, venues, collecting };
}

// その日が新モーター切り替え後の何節目か（台帳 motor-periods.json の meetings から。わからなければ null）
export function meetingNo(ledger, venue, date) {
  const row = ledger?.meetings?.[venue];
  if (!row || typeof row.fleet !== "string" || !Array.isArray(row.starts) || typeof date !== "string" || date < row.fleet) return null;
  return row.starts.filter(s => typeof s === "string" && s <= date).length || null;
}

// 入れ替えの形の番組表（2連率0%が5艇以上）か。新モーターの最初の半年は0%がふつうにあるので見ない。
export function resetLooking(boats, ledger, date, venue) {
  if ((boats || []).filter(b => b?.motor_2 === 0).length < 5) return false;
  const start = calendarDay(ledger?.venues?.[venue]?.date);
  const day = calendarDay(date);
  return start === null || day === null || day < start || day - start >= 180 * 86400000;
}
