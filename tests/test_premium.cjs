const assert = require('node:assert/strict');
const {chartData} = require('../site/premium.js');

(async function () {
  const {paidSubscription,raceEvaluation,validSnapshot} = await import('../supabase/functions/premium/logic.mjs');
  const sub = {status:'active',items:{data:[{price:{id:'price_1'},current_period_end:101}]}};
  assert.equal(paidSubscription([sub],['price_1'],100),true);
  assert.equal(paidSubscription([sub],['price_other'],100),false);
  assert.equal(paidSubscription([sub],['price_1'],101),false);
  assert.equal(paidSubscription([{...sub,status:'past_due'}],['price_1'],100),false);
  assert.equal(paidSubscription([{...sub,cancel_at:100}],['price_1'],100),false);
  const field={through:'20261112',venues:{'04':{motors:{'20':{straight:{grade:'S'}}}}}};
  const lanes=[{frame:1,motor:20},{frame:2,motor:22}];
  assert.equal(raceEvaluation(field,'20261112','04',lanes),null);
  assert.equal(raceEvaluation(field,'20261116','04',lanes),null);
  assert.deepEqual(raceEvaluation(field,'20261113','04',lanes).rows[1].metrics,{});
  const score={grade:'A',delta:-.08,venue_delta:-.06,runs:3,field:30,meetings:1,through:'20261112',start:'20261111',title:'Test meet'};
  const snapshot={version:1,through:'20261112',venues:{'04':{
    period:'20260618',motors:{},pairings:{'20':{'1234':{turn:score,acceleration:{...score,index:3},overall:{...score,index:5}}}}
  }}};
  const pair=[{frame:1,motor:20,rider:'1234'},{frame:2,motor:20,rider:'4321'}];
  assert.equal(validSnapshot(snapshot,'20261113'),true);
  const matched=raceEvaluation(snapshot,'20261113','04',pair,'Test meet');
  assert.equal(matched.rows[0].metrics.acceleration.index,3);
  assert.equal(matched.rows[0].metrics.overall.index,5);
  // 号機の値は乗り手・節が変わっても使う（前節の最終値を引き継ぐ。選手の点数は差し引き済み）
  assert.equal(matched.rows[1].metrics.turn.grade,'A');
  assert.equal(raceEvaluation(snapshot,'20261113','04',pair,'Another meet').rows[0].metrics.overall.index,5);
  // 引き継ぎ（carried）のある値は今節1走から通る。carried が無ければ3走必要
  const carriedScore={...score,runs:1,start:'20261112',through:'20261112',carried:{start:'20261111',title:'Test meet',delta:-.07}};
  const withCarry=r=>({...snapshot,venues:{'04':{...snapshot.venues['04'],pairings:{'20':{'1234':{turn:r}}}}}});
  assert.equal(validSnapshot(withCarry(carriedScore),'20261113'),true);
  assert.equal(validSnapshot(withCarry({...carriedScore,carried:undefined}),'20261113'),false);
  assert.equal(validSnapshot(withCarry({...carriedScore,carried:{...carriedScore.carried,start:'20261112'}}),'20261113'),false,'carried must come from an earlier meeting');
  assert.equal(validSnapshot(withCarry({...carriedScore,carried:{...carriedScore.carried,start:'20260601'}}),'20261113'),false,'carried must stay in the motor period');
  assert.equal(validSnapshot(withCarry({...carriedScore,carried:{start:'20261111',title:'Test meet'}}),'20261113'),false);
  // 新しい節の値が古い節の値より優先
  const newer={...carriedScore,grade:'D'};
  const two={...snapshot,venues:{'04':{...snapshot.venues['04'],pairings:{'20':{'1234':{turn:score},'4321':{turn:newer}}}}}};
  assert.equal(raceEvaluation(two,'20261113','04',pair).rows[0].metrics.turn.grade,'D');
  assert.equal(validSnapshot({...snapshot,venues:{'03':snapshot.venues['04']}},'20261113'),false);
  const bets=[{date:'20261231',inv:300,ret:700},{date:'20270101',inv:700,ret:0},
              {date:'20270104',inv:200,ret:100},{date:'20270105',ret:900},
              {date:'20261301',ret:900}];
  const week = chartData(bets,'week','20270104',-1);
  assert.equal(week.start,'20261228');
  assert.deepEqual(week.rows.map(x=>x.net),[0,0,0,400,-700,0,0]);
  assert.equal(week.total,-300);
  assert.equal(week.count,2);
  const month = chartData(bets,'month','20270104',0);
  assert.equal(month.latest,3);
  assert.deepEqual(month.rows.slice(0,4).map(x=>x.total),[-700,-700,-700,-800]);
  assert.equal(month.inv,900);
  assert.equal(month.ret,100);
  assert.equal(chartData(bets,'month','20270104',-1).total,400);
  assert.equal(chartData(bets,'year','20270104',-1).rows[11].total,400);
  assert.equal(chartData(bets,'year','20270104',0).latest,0);
  assert.equal(chartData([], 'month', '20280201', 0).rows.length,29);
  // 児島 2026-12：新モーター2節目は0%の号機が多くても評価を止めない／評価のない場は「○節目のため集計中」
  const {meetingNo,resetLooking,motorTable}=await import('../supabase/functions/premium/logic.mjs');
  const kojima={date:'20261222',venues:{'16':{date:'20261210'},'04':{date:'20250618'}},pending:{},
    meetings:{'16':{fleet:'20261210',starts:['20261210','20261218']}}};
  assert.equal(meetingNo(kojima,'16','20261222'),2);
  assert.equal(meetingNo(kojima,'16','20261211'),1);
  assert.equal(meetingNo(kojima,'16','20261201'),null);
  assert.equal(meetingNo(kojima,'04','20261222'),null);
  const fiveZero=[0,0,0,0,0,20].map(r=>({motor_2:r}));
  assert.equal(resetLooking(fiveZero,kojima,'20261222','16'),false);
  assert.equal(resetLooking(fiveZero,kojima,'20261222','04'),true);
  assert.equal(resetLooking(fiveZero,null,'20261222','16'),true);
  assert.equal(resetLooking([0,0,0,0,10,20].map(r=>({motor_2:r})),kojima,'20261222','04'),false);
  assert.deepEqual(motorTable({through:'20261221',venues:{}},kojima,'20261222').collecting,{'16':2});
  console.log('Premium access, historical boundaries and chart totals OK.');
})().catch(error=>{console.error(error);process.exitCode=1;});
