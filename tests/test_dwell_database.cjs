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
console.log('page_dwell database ok');
}finally{await db.close();}})().catch(e=>{console.error(e);process.exit(1);});
