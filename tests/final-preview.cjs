const fs=require('node:fs');
const{startFixture}=require('./fixture_launch.cjs');
const assert=require('node:assert/strict');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const fx=await startFixture();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 const ctx=await browser.newContext({viewport:{width:1512,height:982}});
 const page=await ctx.newPage();
 try{
  const unauth=await ctx.request.get(fx.base+'/api/materials');assert.equal(unauth.status(),401);
  await page.goto(fx.base+'/#access='+fx.token);
  await page.getByRole('button',{name:'Открыть учебный пример',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('#title-input')?.value.startsWith('Учебный пример'));
  await page.locator('#evidence-button').click();
  await page.waitForTimeout(200);
  await page.screenshot({path:'artifacts/ready-desktop.png',fullPage:true});
  await page.getByRole('button',{name:'Настройки',exact:true}).click();
  await page.locator('#prepare-provider').waitFor();
  // The fixture has no saved model profiles, so the list shows its empty hint instead of the live profile name.
  assert.match(await page.locator('.provider-list').innerText(),/Добавьте локальную модель или облачный API/);
  await page.locator('#feeds').fill('https://example.com/unsaved-feed');
  await page.locator('#add-provider').click();
  await page.locator('#provider-name').fill('QA draft preservation');
  await page.locator('#provider-kind').selectOption('local');
  await page.locator('#submit-modal').click();
  await page.waitForFunction(()=>document.querySelector('#toast')?.textContent==='Подключение сохранено');
  assert.equal(await page.locator('#feeds').inputValue(),'https://example.com/unsaved-feed');
  const response=await page.evaluate(async()=>{const h={'X-Editorial-Session':sessionStorage.getItem('editorial_session')};const p=await fetch('/api/providers',{headers:h}).then(r=>r.json());const qa=p.find(p=>p.name==='QA draft preservation');if(qa)await fetch('/api/providers/'+qa.id,{method:'DELETE',headers:{...h,'Content-Type':'application/json'},body:'{}'});return fetch('/api/config',{headers:h}).then(r=>r.json());});
  await page.locator('#feeds').fill(response.feeds.join('\n'));
  await page.getByRole('button',{name:'Настройки',exact:true}).click();
  await page.waitForFunction(()=>!document.querySelector('.provider-list')?.textContent.includes('QA draft preservation'));
  await page.screenshot({path:'artifacts/ready-settings.png',fullPage:true});
  await page.getByRole('button',{name:'Библиотека',exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  if(await page.locator('#close-evidence').isVisible())await page.locator('#close-evidence').click();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.screenshot({path:'artifacts/ready-mobile.png',fullPage:true});
  const title=await page.locator('#title-input').evaluate(el=>({scroll:el.scrollHeight,visible:el.clientHeight}));assert.ok(title.scroll<=title.visible+2);
  fs.writeFileSync('artifacts/final-ui-report.json',JSON.stringify({auth:true,settings_draft_preserved:true,mobile_title_visible:true},null,2));
  console.log('PASS final preview; owner session; provider settings; unsaved settings preserved; mobile title fully visible');
 }finally{await browser.close();fx.stop();}
})().catch(e=>{console.error(e);process.exit(1)});

