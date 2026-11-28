const fs=require('node:fs'),assert=require('node:assert/strict');
const{startFixture}=require('./fixture_launch.cjs');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const fx=await startFixture(),token=fx.token,base=fx.base;
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 const context=await browser.newContext({viewport:{width:1512,height:982},extraHTTPHeaders:{'X-Editorial-Session':token}});
 const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
 let material,release=false,posts=0,polls=0;
 const id='qa-daily-ui-'+Date.now();
 const job=()=>({id,day:'2026-11-23',task:'daily',status:release?'done':'running',stage:release?'finished':'reading',message:release?'Учебный черновик готов':'Учебное чтение источников',outcome:release?'needs_review':null,material_id:release?material.id:null});
 try{
  material=await(await context.request.post(base+'/api/materials',{data:{title:'QA Daily browser '+Date.now(),category:'technology',body:'Учебный русский текст для проверки интерфейса.'}})).json();
  await context.request.patch(base+'/api/materials/'+material.id,{data:{revision:1,changes:{kk_body:'Интерфейсті тексеруге арналған оқу мәтіні.',en_body:'Training text for interface checks.'}}});
  await page.route('**/api/daily',async route=>{
    if(route.request().method()==='POST'){posts++;await route.fulfill({status:202,contentType:'application/json',body:JSON.stringify(job())});}
    else await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(posts?job():{day:'2026-11-23',status:'idle'})});
  });
  await page.route('**/api/jobs/'+id,async route=>{
    polls++;
    if(polls===1){await route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'Учебный разрыв связи'})});return;}
    await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(job())});
  });
  await page.goto(base+'/#access='+token);
  await page.getByRole('button',{name:'Поиск тем',exact:true}).click();
  await page.locator('#daily-start').waitFor();
  const submitted=page.waitForResponse(r=>r.url().endsWith('/api/daily')&&r.request().method()==='POST');
  await page.locator('#daily-start').click();
  await page.waitForFunction(()=>document.querySelector('#daily-start')?.disabled===true);
  await submitted;
  assert.equal(posts,1);
  await page.getByRole('button',{name:'Библиотека',exact:true}).click();
  await page.locator('[data-open="'+material.id+'"]').click();
  await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,material.title);
  await page.locator('#body-input').fill('Не терять правку во время фоновой подготовки.');
  release=true;
  await page.waitForFunction(()=>document.querySelector('#toast')?.textContent==='Учебный черновик готов',{},{timeout:15000});
  assert.equal((await page.locator('#body-input').innerText()).trim(),'Не терять правку во время фоновой подготовки.');
  await page.locator('#save-button').click();await page.waitForFunction(()=>document.querySelector('#save-state')?.textContent.startsWith('Сохранено'));
  await page.getByRole('button',{name:'Поиск тем',exact:true}).click();
  await page.locator('#daily-open').waitFor();await page.locator('#daily-open').click();
  await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,material.title);
  await page.getByRole('button',{name:'Поиск тем',exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.screenshot({path:'artifacts/daily-ui-fixture-mobile.png',fullPage:true});
  assert.deepEqual(errors,[]);
  fs.writeFileSync('artifacts/daily-browser-report.json',JSON.stringify({fixture:true,material_id:material.id,posts,polls,errors,passed:['daily button','no duplicate UI submission','transient polling recovery','unsaved edits preserved','open resulting draft','mobile no overflow']},null,2));
  console.log('PASS daily UI with explicit fixture: launch, polling recovery, preserved edits, result navigation and mobile');
 }finally{await browser.close();fx.stop();}
})().catch(e=>{console.error(e);process.exit(1)});

