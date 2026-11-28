const assert=require('node:assert/strict');
const{startFixture}=require('./fixture_launch.cjs');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const fx=await startFixture();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 try{
  const context=await browser.newContext({extraHTTPHeaders:{'X-Editorial-Session':fx.token},viewport:{width:1512,height:982}});
  const page=await context.newPage();page.on('dialog',d=>d.accept());
  const seeded=await (await context.request.post(fx.base+'/api/fixture/decision-material',{data:{}})).json();
  assert.equal(seeded.decision_items.filter(i=>i.blocking).length,4);
  await page.goto(fx.base+'/#access='+fx.token);await page.locator('#new-button').waitFor();
  await page.locator('[data-open="'+seeded.id+'"]').click();
  await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,seeded.title);
  assert.equal((await page.locator('#prepare-button').textContent()).trim(),'Подготовить и проверить');
  await page.locator('#job-stage').waitFor({state:'attached'});
  await page.locator('#decisions').waitFor();
  assert.match(await page.locator('#decisions').textContent(),/Что решить/);
  assert.match(await page.locator('#decisions').textContent(),/Осталось решить: 4/);
  assert.equal(await page.locator('[data-review="approve"]').isDisabled(),true);
  const before=(await (await context.request.get(fx.base+'/api/materials/'+seeded.id)).json()).body;
  await page.getByRole('button',{name:'Всё это моё мнение'}).click();
  await page.waitForFunction(()=>/Осталось решить: 1/.test(document.querySelector('#decisions')?.textContent||''));
  assert.equal(await page.locator('[data-review="approve"]').isDisabled(),true);
  await page.getByRole('button',{name:'Принять казахский и английский перевод'}).click();
  await page.waitForFunction(()=>!document.querySelector('[data-review="approve"]').disabled);
  const after=await (await context.request.get(fx.base+'/api/materials/'+seeded.id)).json();
  assert.equal(after.body,before);assert.equal(after.status,'ready_for_review');
  assert.equal(await page.locator('#decisions .decision-item').count(),0);
  // «Искать источник ещё раз» sends a research job with the prepare profile's consent (request intercepted: no model runs).
  const research=await (await context.request.post(fx.base+'/api/fixture/research-material',{data:{}})).json();
  const posted=[];
  await page.route('**/api/materials/*/jobs',async route=>{
   if(route.request().method()!=='POST')return route.continue();
   posted.push(route.request().postDataJSON());
   await route.fulfill({status:202,contentType:'application/json',body:JSON.stringify({id:'fixture-job',material_id:research.id,task:'research',status:'done'})});
  });
  await page.route('**/api/jobs/fixture-job',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({id:'fixture-job',material_id:research.id,status:'done'})}));
  await page.reload();await page.locator('#new-button').waitFor();
  await page.locator('[data-open="'+research.id+'"]').click();
  await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,research.title);
  await page.waitForFunction(()=>document.querySelector('#decisions .decision-item'));
  await page.getByRole('button',{name:'Искать источник ещё раз'}).click();
  await page.waitForFunction(()=>true);
  for(let i=0;i<50&&!posted.length;i++)await page.waitForTimeout(100);
  assert.equal(posted.length,1);
  assert.equal(posted[0].task,'research');assert.equal(posted[0].item,'claim:c1');assert.equal(posted[0].allow_external,true);
  assert.deepEqual(Object.keys(posted[0].cloud_consent).sort(),[research.prepare_profile,research.review_profile].sort());
  await page.waitForFunction(()=>!document.querySelector('#decisions button')?.disabled);
  // Responsibility modal: confirm and see the item resolve.
  await page.getByRole('button',{name:'Моё утверждение, под мою ответственность'}).click();
  await page.getByRole('button',{name:'Подтвердить'}).click();
  await page.waitForFunction(()=>!document.querySelector('#decisions .decision-item'));
  const saved=await (await context.request.get(fx.base+'/api/materials/'+research.id)).json();
  assert.equal(saved.claims[0].verdict,'human_confirmed');assert.equal(saved.claims[0].kind,'opinion');
  console.log('browser-decisions: ok');
 }finally{await browser.close();fx.stop();}
})().catch(e=>{console.error(e);process.exit(1);});
