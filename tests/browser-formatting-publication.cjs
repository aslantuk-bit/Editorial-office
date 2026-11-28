const fs=require('node:fs'),assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const server=spawn('python3',['-u','tests/ui_fixture_server.py'],{stdio:['ignore','pipe','pipe']});
 let browser;
 try{
  const fixture=await new Promise((resolve,reject)=>{let data='';server.stdout.on('data',b=>{data+=b;if(data.includes('\n')){try{resolve(JSON.parse(data.split('\n')[0]))}catch(e){reject(e)}}});server.stderr.on('data',b=>process.stderr.write(b));server.on('exit',c=>reject(new Error('fixture exited '+c)));setTimeout(()=>reject(new Error('fixture startup timeout')),15000).unref();});
  const base='http://127.0.0.1:'+fixture.port;
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
  const context=await browser.newContext({viewport:{width:1512,height:982},extraHTTPHeaders:{'X-Editorial-Session':fixture.token},acceptDownloads:true});
  const page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
  async function api(path,method='GET',data){const r=await context.request.fetch(base+path,{method,...(data?{data}:{})});const v=await r.json();if(!r.ok())throw new Error(path+' '+JSON.stringify(v));return v;}
  await page.goto(base+'/#access='+fixture.token);
  await page.getByRole('button',{name:'Сегодня в редакции',exact:true}).click();await page.getByRole('heading',{name:'Сегодня в редакции'}).waitFor();
  assert.equal(await page.locator('.work-summary strong').first().textContent(),'0');
  const m=await api('/api/demo','POST',{});
  const job=await api('/api/materials/'+m.id+'/jobs','POST',{revision:m.revision,task:'human_check'});
  let done;for(let i=0;i<100;i++){done=await api('/api/jobs/'+job.id);if(done.status==='done'||done.status==='failed')break;await new Promise(r=>setTimeout(r,20));}assert.equal(done.status,'done');
  const current=await api('/api/materials/'+m.id);await api('/api/materials/'+m.id+'/review','POST',{revision:current.revision,action:'approve',note:'Только учебный UI-тест'});
  await page.getByRole('button',{name:'Публикации',exact:true}).click();
  await page.locator('#variant-material').selectOption(m.id);
  await page.locator('#variant-create select[name=language]').selectOption('ru');
  await page.locator('#variant-create select[name=platform]').selectOption('telegram');
  await page.getByRole('button',{name:'Создать версию',exact:true}).click();
  await page.locator('#variant-preview').waitFor({timeout:5000});
  await page.locator('#variant-content').fill('**Новый** & <script>window.__previewInjected=true</script>');
  assert.equal(await page.locator('#variant-preview').isVisible(),false);
  await page.locator('#variant-save').click();
  await page.waitForFunction(()=>document.querySelector('#variant-preview b')?.textContent==='Новый');
  assert.equal(await page.locator('#variant-preview script').count(),0);
  assert.ok((await page.locator('#variant-preview').textContent()).includes('<script>'));
  assert.equal(await page.evaluate(()=>window.__previewInjected),undefined);
  let release,started;const gate=new Promise(r=>release=r),seen=new Promise(r=>started=r);
  const hold=async route=>{if(route.request().method()!=='PATCH')return route.continue();const response=await route.fetch();started();await gate;await route.fulfill({response});};
  await page.route('**/api/variants/*',hold);
  await page.locator('#variant-content').fill('**Снимок**');await page.locator('#variant-save').click();await seen;
  await page.locator('#variant-content').fill('**Поздний**');release();
  await page.waitForFunction(()=>!document.querySelector('#variant-save').disabled);
  assert.equal(await page.locator('#variant-preview').isVisible(),false);
  assert.equal(await page.locator('#variant-content').inputValue(),'**Поздний**');
  await page.unroute('**/api/variants/*',hold);await page.locator('#variant-save').click();
  await page.waitForFunction(()=>document.querySelector('#variant-preview b')?.textContent==='Поздний');
  assert.equal((await api('/api/variants'))[0].format,'markdown');
  assert.deepEqual(await api('/api/deliveries'),[]);assert.deepEqual(errors,[]);
  console.log('PASS Telegram saved preview, HTML escaping and typing during save');
 }finally{if(browser)await browser.close();server.kill('SIGTERM');}
})().catch(e=>{console.error(e);process.exit(1)});
