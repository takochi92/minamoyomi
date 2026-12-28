// live_exhibition の権限：公開キー（anon）とログインした人（authenticated）は「読むだけ」。書く・直す・消すはできない。
// 読めるのは昨日以降の行だけ。列は展示の数字だけ。Realtime の配信対象に入る。pass PGLITE_MODULE.
const assert = require('node:assert/strict'), fs = require('fs');
const { PGlite } = require(process.env.PGLITE_MODULE || '@electric-sql/pglite');
(async () => { const db = new PGlite(); try {
  await db.exec('create role anon;create role authenticated;create role service_role bypassrls;create publication supabase_realtime;');
  const sql = fs.readFileSync('supabase/migrations/20261225150000_live_exhibition.sql', 'utf8');
  await db.exec(sql);
  await db.exec(sql);                                                    // 2回入れても同じ（やり直しても壊れない）
  const cols = (await db.query("select column_name from information_schema.columns where table_schema='public' and table_name='live_exhibition' order by ordinal_position")).rows.map((r) => r.column_name);
  assert.deepEqual(cols, ['race_key', 'race_date', 'jcd', 'rno', 'boats', 'start_exhibition', 'weather', 'official_seen_at', 'written_at'], 'only exhibition numbers');
  const pub = (await db.query("select schemaname, tablename from pg_publication_tables where pubname='supabase_realtime'")).rows;
  assert.deepEqual(pub, [{ schemaname: 'public', tablename: 'live_exhibition' }]);
  const today = (await db.query("select ((now() at time zone 'Asia/Tokyo')::date)::text as d")).rows[0].d.replaceAll('-', '');
  const old = (await db.query("select ((now() at time zone 'Asia/Tokyo')::date - 2)::text as d")).rows[0].d.replaceAll('-', '');
  const row = (key, d) => `('${key}', '${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}', '09', 6, '[{"frame":1,"exhibit_time":6.61,"tilt":0}]', '[]', null, now())`;
  await db.exec('set role service_role');                                 // 書くのは関数（service_role）だけ
  await db.query(`insert into public.live_exhibition(race_key,race_date,jcd,rno,boats,start_exhibition,weather,official_seen_at) values ${row(today + '-09-06', today)}, ${row(old + '-09-06', old)}`);
  await db.exec('reset role');
  for (const role of ['anon', 'authenticated']) {
    await db.exec('set role ' + role);
    const seen = (await db.query('select race_key from public.live_exhibition')).rows.map((r) => r.race_key);
    assert.deepEqual(seen, [today + '-09-06'], role + ' reads only recent rows');
    await assert.rejects(db.query(`insert into public.live_exhibition(race_key,race_date,jcd,rno,boats,official_seen_at) values ('${today}-09-07','${today.slice(0, 4)}-${today.slice(4, 6)}-${today.slice(6)}','09',7,'[]',now())`), /permission denied/);
    await assert.rejects(db.query("update public.live_exhibition set boats='[]'"), /permission denied/);
    await assert.rejects(db.query('delete from public.live_exhibition'), /permission denied/);
    await db.exec('reset role');
  }
  await assert.rejects(db.query(`insert into public.live_exhibition(race_key,race_date,jcd,rno,boats,official_seen_at) values ('x','2026-12-25','09',6,'[]',now())`), /check constraint/);
  await assert.rejects(db.query(`insert into public.live_exhibition(race_key,race_date,jcd,rno,boats,official_seen_at) values ('20261225-09-13','2026-12-25','09',13,'[]',now())`), /check constraint/);
  await assert.rejects(db.query(`insert into public.live_exhibition(race_key,race_date,jcd,rno,boats,official_seen_at) values ('20261225-09-06','2026-12-25','09',6,'{}',now())`), /check constraint/);
  console.log('live_exhibition database ok');
} finally { await db.close(); } })().catch((e) => { console.error(e); process.exit(1); });
