const fs=require('node:fs'),assert=require('node:assert/strict');
const{installLiveReadOnlyGuard}=require('./live_guard.cjs');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const token=fs.readFileSync('data/session.key','utf8').trim(),base='http://127.0.0.1:6420';
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1512,height:1000},extraHTTPHeaders:{'X-Editorial-Session':token}}),page=await context.newPage(),errors=[],guard=installLiveReadOnlyGuard(context);page.on('pageerror',e=>errors.push(e.message));
  const get=async p=>{const r=await context.request.get(base+p);assert.equal(r.status(),200);return r.json()};
  const daily=await get('/api/daily'),schedule=await get('/api/schedule'),connection=await get('/api/accounts');
  assert.equal(daily.status,'done');assert.equal(schedule.schedule.time,'08:00');assert.equal(schedule.schedule.enabled,true);assert.equal(schedule.running,true);assert.equal(connection.configured,false);
  const sources=await get('/api/sources'),research=await get('/api/research');
  assert.ok(sources.length>=70);assert.ok(research.candidates.length>100);assert.ok(sources.filter(s=>s.last_success_at).length>40);
  const m=await get('/api/materials/'+daily.material_id);
  await page.goto(base+'/#access='+token);await page.locator('[data-open="'+m.id+'"]').click();await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,m.title);
  for(const [lang,key] of [['ru','body'],['kk','kk_body'],['en','en_body']]){await page.locator('[data-lang="'+lang+'"]').click();assert.equal((await page.locator('#body-input').innerText()).trim(),m[key].trim());}
  assert.equal(await page.locator('[data-review="approve"]').isDisabled(),true);await page.locator('#evidence-button').click();await page.screenshot({path:'artifacts/live-release-review-desktop.png',fullPage:true});
  await page.locator('[data-view="research"]').click();await page.locator('#topic-filter').waitFor();assert.ok(await page.locator('.candidate').count()>0);await page.locator('#topic-filter').fill('данн');await page.screenshot({path:'artifacts/live-autonomous-search.png',fullPage:true});
  await page.locator('[data-view="settings"]').click();await page.locator('#open-operations').click();await page.locator('#schedule-time').waitFor();await page.locator('#native-form').waitFor();assert.equal(await page.locator('#native-token').getAttribute('type'),'password');assert.equal(await page.locator('#native-platform option').count(),10);assert.equal(await page.locator('[data-view=operations]').count(),1);assert.equal(await page.locator('#schedule-time').inputValue(),'08:00');assert.equal(await page.locator('#schedule-form input[name="enabled"]').isChecked(),true);
  await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);await page.screenshot({path:'artifacts/live-operations-mobile.png',fullPage:true});assert.deepEqual(errors,[]);guard.assertNoWrites();
  fs.writeFileSync('artifacts/live-installed-smoke.json',JSON.stringify({app:'editorial-studio',service:true,daily_status:daily.status,material:m.id,material_status:m.status,languages:['ru','kk','en'],schedule:schedule.schedule,worker_running:schedule.running,sources:sources.length,read:sources.filter(s=>s.status==='read').length,successful_ever:sources.filter(s=>s.last_success_at).length,connector_choices:10,candidates:research.candidates.length,native_accounts_configured:connection.configured,approval_blocked:true,mobile_overflow:false,errors},null,2));console.log('PASS installed app: real daily draft, three languages, approval gate, active 08:00 local schedule, autonomous source bank, native connections and mobile UI');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
