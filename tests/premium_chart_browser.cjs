// マイノートの収支グラフ：パスワード（Cookie）でも開く／開いていなければ見本のまま／Stripe 会員の道は今までどおり。
// ログイン・パスワード・Supabase は使わない（アカウントと /api/premium/status は画面の中で差し替える）。
// 実行：PLAYWRIGHT_MODULE=… [CHROME_PATH=/usr/bin/google-chrome] node tests/premium_chart_browser.cjs
const fs = require('fs'), assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const css = fs.readFileSync('site/style.css', 'utf8'), js = fs.readFileSync('site/premium.js', 'utf8');
const html = `<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/style.css"><main class="wrap">
<section class="panel premium-panel" id="premium-chart" data-premium-chart><h2>収支グラフ</h2><div class="premium-content"><p>見本</p><a class="premium-link" href="/premium">プレミアムを見る</a></div></section></main>
<script>window.__calls=[];window.TeiNoteAccount={identity:()=>window.__id||null,state:()=>({ready:true,mode:'guest'}),
data:()=>({bets:[{date:new Intl.DateTimeFormat('ja-JP',{timeZone:'Asia/Tokyo',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date()).replace(/[^\\d]/g,''),inv:1000,ret:2500}]}),
subscribe:f=>{window.__sub=f},premiumCall:a=>{window.__calls.push(a);return Promise.resolve(window.__member||{member:false})},premiumOffer:()=>Promise.resolve({open:false})};</script>
<script src="/premium.js"></script>`;

async function open(browser, {unlocked, status = 200, id = null, member = null}) {
  const page = await browser.newPage({viewport: {width: 390, height: 900}}), errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('https://teilog.com/**', r => {
    const u = new URL(r.request().url());
    if (u.pathname === '/mynote') return r.fulfill({contentType: 'text/html; charset=utf-8', body: html});
    if (u.pathname === '/style.css') return r.fulfill({contentType: 'text/css', body: css});
    if (u.pathname === '/premium.js') return r.fulfill({contentType: 'text/javascript', body: js});
    if (u.pathname === '/api/premium/status') return r.fulfill({status, contentType: 'application/json', body: JSON.stringify({unlocked})});
    return r.fulfill({status: 404, body: ''});
  });
  await page.addInitScript(([id, member]) => { window.__id = id; window.__member = member; }, [id, member]);
  await page.goto('https://teilog.com/mynote');
  await page.waitForTimeout(400);
  return {page, errors};
}

(async () => {
  const browser = await chromium.launch(process.env.CHROME_PATH ? {executablePath: process.env.CHROME_PATH, headless: true} : {channel: 'msedge', headless: true});
  try {
    // 1) パスワードで開いている・ログインなし → 端末の記録でグラフ。契約・解約のリンクは出さない。Stripe に聞かない
    let {page, errors} = await open(browser, {unlocked: true});
    assert.equal(await page.locator('#premium-chart canvas.premium-chart-plot').count(), 1);
    assert.match(await page.locator('.premium-chart-total').innerText(), /1,500/);
    assert.equal(await page.locator('.premium-member-link').count(), 0);
    assert.deepEqual(await page.evaluate(() => window.__calls), []);
    await page.locator('[data-period="week"]').click();
    assert.equal(await page.locator('[data-period="week"]').getAttribute('aria-pressed'), 'true');
    // ログイン状態が変わっても、パスワードが有効ならグラフのまま
    await page.evaluate(() => { window.__id = 'u1'; window.__sub('identity'); });
    await page.waitForTimeout(300);
    assert.equal(await page.locator('#premium-chart canvas').count(), 1);
    assert.deepEqual(errors, []);
    await page.close();

    // 2) 開いていない・ログインなし → 見本のまま
    ({page, errors} = await open(browser, {unlocked: false}));
    assert.equal(await page.locator('#premium-chart canvas').count(), 0);
    assert.match(await page.locator('#premium-chart').innerText(), /見本/);
    assert.deepEqual(errors, []);
    await page.close();

    // 3) 確認できない（500）→ 見本のまま（開けたことにしない）
    ({page, errors} = await open(browser, {unlocked: true, status: 500}));
    assert.equal(await page.locator('#premium-chart canvas').count(), 0);
    await page.close();

    // 4) パスワードなし・ログインした Stripe 会員 → 今までどおり開く（契約・解約のリンクつき）
    ({page, errors} = await open(browser, {unlocked: false, id: 'u1', member: {member: true}}));
    assert.equal(await page.locator('#premium-chart canvas').count(), 1);
    assert.equal(await page.locator('.premium-member-link').count(), 1);
    assert.deepEqual(await page.evaluate(() => window.__calls), ['status']);
    assert.deepEqual(errors, []);
    await page.close();
    console.log('premium chart browser: OK');
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exit(1); });
