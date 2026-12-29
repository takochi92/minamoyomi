// 表示の遅れの見張りを、Cloudflare の実行エンジン（workerd・miniflare）で試す（外への通信はテストの応答）。
// 時計は1回の見張りごとに61秒進める（1分の確定・30分の戻り待ちを実際の順番で通す）。
const assert=require('node:assert/strict'),path=require('node:path');
const {Miniflare,Response}=require(process.env.MINIFLARE_MODULE || 'miniflare');
const {buildSync}=require(process.env.ESBUILD_MODULE || 'esbuild');
const built=buildSync({entryPoints:[path.resolve(__dirname,'src/index.mjs')],bundle:true,format:'esm',write:false}).outputFiles[0].text;
const BASE=Date.parse('2026-12-30T01:00:00Z');   // 日本時間 10:00（見張りの時間内）
const script=`const RealDate=Date;let k=0;const base=${BASE};globalThis.Date=class extends RealDate{constructor(...a){super(...(a.length?a:[base+(k++)*61000]));}static now(){return base+k*61000;}};\n`+built;
(async()=>{
let mode='ok';const notes=[];
const jst=ms=>new Date(ms+9*3600_000).toISOString().slice(0,16);
const mf=new Miniflare({modules:true,script,compatibilityDate:'2026-04-12',
 bindings:{UPDATE_DISPATCH_TOKEN:'test-secret',ADMIN_ALERTS_ENABLED:'true',ADMIN_ALERT_TOPIC:'test-topic',DISPATCH_TOKEN_EXPIRES_ON:'2027-01-25',DELAY_MONITOR_ENABLED:'true'},
 durableObjects:{UPDATE_MONITOR:{className:'UpdateMonitor',useSQLite:true}},
 outboundService:async request=>{
  const url=new URL(request.url);
  if(url.hostname==='teilog.com') {
   assert.equal(request.headers.get('Authorization'),null);
   const at=Number(url.searchParams.get('watchdog'));
   if(url.pathname==='/freshness.json')return Response.json({updated_at:jst(at-60_000)});
   assert.equal(url.pathname,'/monitor.json');
   if(mode==='missing')return new Response('',{status:404});
   return Response.json({schema:1,generated_at:new Date(at-60_000).toISOString(),racing:true,checks:[
     {id:'exhibition',state:mode==='ng'?'ng':'warn',detail:'静的に展示が出ていない：三国7R（公式から9分）'},
     {id:'result',state:'ok',detail:''},{id:'odds',state:'skip',detail:''}]});
  }
  if(url.hostname==='api.github.com') {assert.equal(request.method,'GET');return Response.json({workflow_runs:[]});}
  assert.equal(url.hostname,'ntfy.sh');assert.equal(request.headers.get('Authorization'),null);
  const body=await request.json();assert.equal(body.topic,'test-topic');assert.ok(!JSON.stringify(body).includes('test-secret'));
  notes.push(body);return Response.json({id:'test-only'});
 },
});
try{
 const ns=await mf.getDurableObjectNamespace('UPDATE_MONITOR');const stub=ns.get(ns.idFromName('race-updates'));
 const check=async(n=1)=>{for(let i=0;i<n;i++){const r=await stub.fetch('https://internal/check',{method:'POST'});assert.equal(r.status,200);await r.text();}};
 mode='missing';await check(3);assert.equal(notes.length,0,'まだ無い monitor.json では知らせない');
 mode='ok';await check(3);assert.equal(notes.length,0,'warn・ok・skip では知らせない');
 mode='ng';await check(1);assert.equal(notes.length,0,'1回だけの異常では知らせない');
 await check(1);assert.equal(notes.length,1);assert.match(notes[0].title,/表示の遅れ（異常）/);assert.match(notes[0].message,/展示：静的に展示が出ていない：三国7R/);
 await check(5);assert.equal(notes.length,1,'同じ異常が続く間は送らない');
 mode='ok';await check(30);assert.equal(notes.length,1,'戻りは30分落ち着いてから');
 await check(1);assert.equal(notes.length,2);assert.match(notes[1].title,/戻りました/);
 await check(3);assert.equal(notes.length,2);
 const st=await (await stub.fetch('https://internal/status')).json();
 assert.equal(st.delay.overall,'ok');assert.equal(st.delay.sentToday,2);assert.equal(st.delay.delivery,'sent');
 const text=JSON.stringify(st);assert.ok(!text.includes('test-secret')&&!text.includes('test-topic'));
 console.log('workerd runtime (delay): no alert before first monitor.json, one alert on confirmed ng, silence while unchanged, one recovery after 30 min passed');
}finally{await mf.dispose();}
})().catch(error=>{console.error(error);process.exitCode=1});
