// «План»: ролик отдельной строкой со значком 🎬 в колонке дня; посты работают как раньше.
const assert=require('node:assert/strict');
const{startFixture}=require('./fixture_launch.cjs');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const fx=await startFixture();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 try{
  const context=await browser.newContext({extraHTTPHeaders:{'X-Editorial-Session':fx.token},viewport:{width:1512,height:982}});
  await context.route('**/api/plan',async route=>{
   const res=await route.fetch(),d=await res.json();
   const day=d.days.find(x=>x.date===d.today)||d.days[0];
   day.items.push({kind:'reel',owner_kind:'pick',id:'pk9',title:'Штраф за газон',state:'planned',at:day.date+'T09:30',conflict:true});
   day.items.push({kind:'reel',owner_kind:'personal',id:'ps9',title:'Личный',state:'waiting_date',at:day.date+'T18:30'});
   await route.fulfill({response:res,json:d});
  });
  let published=false;
  await context.route('**/api/picks/*/plan',async route=>{
   if(route.request().method()!=='POST')return route.continue();
   route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({id:'x',reel_same_day:published?{at:'2026-12-20T09:30',published:true}:{at:'2026-12-20T09:30',suggest:'2026-12-19T09:30'}})});
  });
  const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(String(e)));
  await page.goto(fx.base+'/#access='+fx.token);await page.locator('#new-button').waitFor();
  await page.locator('[data-view="publishing"]').click();
  const planned=page.locator('[data-plan-reel="pick:pk9"]');await planned.waitFor();
  assert.match(await planned.innerText(),/🎬[\s\S]*Штраф за газон/);
  assert.match(await planned.innerText(),/Запланирован/);
  assert.match(await planned.innerText(),/Тот же день, что пост/);
  assert.equal(await planned.getAttribute('draggable'),null);
  assert.match(await page.locator('[data-plan-reel="personal:ps9"]').innerText(),/Ждёт новой даты/);
  await page.evaluate(()=>planMove('x','2026-12-20T18:00'));
  await page.locator('#toast',{hasText:'В этот день уже стоит ролик по этому посту — перенесите ролик'}).waitFor({timeout:9000});
  published=true;
  await page.evaluate(()=>planMove('x','2026-12-20T18:00'));
  await page.locator('#toast',{hasText:'В этот день по этому посту уже вышел ролик в Instagram — пост лучше перенести'}).waitFor({timeout:9000});
  assert.deepEqual(errors,[]);
  console.log('browser-plan-reels: OK');
 }finally{await browser.close();await fx.stop();}
})().catch(e=>{console.error(e);process.exitCode=1;});
