// page_dwell の権限：anon は insert だけ（読めない・直せない・消せない）。pass PGLITE_MODULE.
const assert=require('node:assert/strict'),fs=require('fs');
const {PGlite}=require(process.env.PGLITE_MODULE||'@electric-sql/pglite');
(async()=>{const db=new PGlite();try{
await db.exec('create role anon;create role authenticated;create role service_role bypassrls;');
await db.exec(fs.readFileSync('supabase/migrations/20261210090000_page_dwell.sql','utf8'));
const cols=(await db.query("select column_name from information_schema.columns where table_schema='public' and table_name='page_dwell' order by ordinal_position")).rows.map(r=>r.column_name);
assert.deepEqual(cols,['page','stayed_10s','scrolled_50pct','clicked_race','created_at'],'only the agreed fields');
await db.exec('set role anon');
await db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race) values('/',true,false,true)");
await assert.rejects(db.query('select * from public.page_dwell'),/permission denied/);
await assert.rejects(db.query('update public.page_dwell set stayed_10s=false'),/permission denied/);
await assert.rejects(db.query('delete from public.page_dwell'),/permission denied/);
await assert.rejects(db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race,created_at) values('/',true,true,true,'2020-01-01')"),/permission denied/);
await assert.rejects(db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race) values('/race/x',true,true,true)"),/row-level security|check constraint/);
await assert.rejects(db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race) values('/',null,true,true)"),/null value/);
await db.exec('reset role;set role authenticated');
await assert.rejects(db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race) values('/',true,true,true)"),/permission denied/);
await assert.rejects(db.query('select * from public.page_dwell'),/permission denied/);
await db.exec('reset role');
// 集計 SQL（report.md と同じ）
const sql=fs.readFileSync('supabase/queries/page_dwell_report.sql','utf8');
const r=(await db.query(sql)).rows;
assert.equal(r.length,2,'one day + total');assert.equal(r[1].jst_date,null);assert.equal(Number(r[0].visits),1);assert.equal(Number(r[0].stayed_10s_pct),100);assert.equal(Number(r[0].scrolled_50pct_pct),0);assert.equal(Number(r[0].clicked_race_pct),100);
// 入口の種類 tap（20261214090000_page_dwell_tap.sql）：決まった名前か null だけ。anon は insert だけのまま
await db.exec(fs.readFileSync('supabase/migrations/20261214090000_page_dwell_tap.sql','utf8'));
const cols2=(await db.query("select column_name from information_schema.columns where table_schema='public' and table_name='page_dwell' order by ordinal_position")).rows.map(r=>r.column_name);
assert.deepEqual(cols2,['page','stayed_10s','scrolled_50pct','clicked_race','created_at','tap']);
await db.exec('set role anon');
await db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race,tap) values('/',true,true,true,'venue'),('/',false,false,false,'venue'),('/',true,false,false,'buff'),('/',false,false,false,null)");
await db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race) values('/',false,false,false)");
await assert.rejects(db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race,tap) values('/',true,true,true,'race/20261214/toda-1')"),/check constraint/);
await assert.rejects(db.query('select tap from public.page_dwell'),/permission denied/);
await assert.rejects(db.query("update public.page_dwell set tap='buff'"),/permission denied/);
await db.exec('reset role');
// 入口別の集計 SQL：期間の開始を 12/10 にして、上の行で数える（表示は 1＋5＝6）
const tsql=fs.readFileSync('supabase/queries/top_tap_report.sql','utf8').replace("date '2026-12-15'","date '2026-12-10'");
const tr=(await db.query(tsql)).rows;
assert.deepEqual(tr.map(x=>[x.tap,Number(x.visits),Number(x.taps)]),[['venue',6,2],['buff',6,1],[null,6,3]]);
assert.equal(Number(tr[0].share_of_visits),33.3);assert.equal(Number(tr[0].share_of_taps),66.7);assert.equal(tr[2].share_of_taps,null);
// 12/19：トップのボタン odds・results・motor を足す（名前の制約だけ入れ替え。前の行・権限はそのまま）
await db.exec(fs.readFileSync('supabase/migrations/20261219090000_page_dwell_tap_buttons.sql','utf8'));
const checks=(await db.query("select conname from pg_constraint where conrelid='public.page_dwell'::regclass and contype='c' and pg_get_constraintdef(oid) like '%tap%'")).rows;
assert.deepEqual(checks.map(x=>x.conname),['page_dwell_tap_check'],'the old tap check was replaced, not doubled');
await db.exec('set role anon');
await db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race,tap) values('/',true,false,false,'odds'),('/',true,false,false,'results'),('/',true,false,false,'motor'),('/',true,false,false,'venue')");
await assert.rejects(db.query("insert into public.page_dwell(page,stayed_10s,scrolled_50pct,clicked_race,tap) values('/',true,true,true,'odds/kiryu')"),/check constraint/);
await assert.rejects(db.query('select tap from public.page_dwell'),/permission denied/);
await db.exec('reset role');
assert.equal(Number((await db.query('select count(*) as n from public.page_dwell')).rows[0].n),10);
console.log('page_dwell database ok');
}finally{await db.close();}})().catch(e=>{console.error(e);process.exit(1);});
