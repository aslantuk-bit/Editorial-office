// Read-only inspection of the recorded real local-model result; no generation or approval.
const fs=require('node:fs'),assert=require('node:assert/strict');
const{installLiveReadOnlyGuard}=require('./live_guard.cjs');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const report=JSON.parse(fs.readFileSync('artifacts/live-draft-verification.json','utf8'));
 const token=fs.readFileSync('data/session.key','utf8').trim();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 try{
  const context=await browser.newContext({viewport:{width:1512,height:982}}),guard=installLiveReadOnlyGuard(context),page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto('http://127.0.0.1:6420/#access='+token);
  await page.locator('[data-open="'+report.material_id+'"]').click();
  await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,report.title);
  for(const [lang,field] of [['ru','body'],['kk','kk_body'],['en','en_body']]){
   await page.locator('[data-lang="'+lang+'"]').click();
   assert.equal((await page.locator('#body-input').innerText()).trim().length,report.characters[field]);
  }
  await page.locator('[data-lang="ru"]').click();
  assert.equal(await page.locator('[data-review="approve"]').isDisabled(),true);
  await page.locator('#evidence-button').click();
  assert.ok((await page.locator('.finding').count())>0);
  await page.screenshot({path:'artifacts/live-draft-desktop.png',fullPage:true});
  assert.deepEqual(errors,[]);guard.assertNoWrites();
  fs.writeFileSync('artifacts/live-draft-browser.json',JSON.stringify({material_id:report.material_id,languages:['ru','kk','en'],approval_blocked:true,findings_visible:true,errors},null,2));
  console.log('PASS real draft: three saved languages, visible findings, approval blocked, no JS errors');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
