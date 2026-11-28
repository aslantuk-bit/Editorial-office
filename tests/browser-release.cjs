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
  await page.getByRole('button',{name:'Публикации',exact:true}).click();await page.locator('#variant-material').selectOption(m.id);await page.locator('#variant-create select[name=language]').selectOption('kk');await page.locator('#variant-create select[name=platform]').selectOption('linkedin');await page.getByRole('button',{name:'Создать версию',exact:true}).click();
  await page.locator('#variant-content').waitFor();assert.ok((await page.locator('#variant-content').inputValue()).includes('қ'));
  await page.locator('#variant-content').fill('Оқу жарияланымы. Бұл нақты заң емес.');await page.locator('#variant-save').click();await page.waitForFunction(()=>document.querySelector('#variant-content')?.value==='Оқу жарияланымы. Бұл нақты заң емес.'&&!document.querySelector('#variant-approve')?.disabled);
  await page.locator('#variant-approve').click();await page.locator('#variant-export').waitFor({state:'visible'});await page.waitForFunction(()=>!document.querySelector('#variant-export')?.disabled);
  const downloadPromise=page.waitForEvent('download');await page.locator('#variant-export').click();const download=await downloadPromise;assert.ok(download.suggestedFilename().endsWith('.txt'));
  const day=new Date(Date.now()+86400000).toISOString().slice(0,10);await page.locator('#delivery-time').fill(day+'T09:00');await page.getByRole('button',{name:'Добавить в календарь',exact:true}).click();await page.getByText('Ручной план',{exact:true}).waitFor();
  await page.locator('#load-accounts').click();await page.locator('#delivery-target').selectOption('fixture-linkedin');await page.locator('#delivery-armed').check();await page.getByRole('button',{name:'Добавить в календарь',exact:true}).click();await page.getByText('Разрешена отправка',{exact:true}).waitFor();
  await page.getByRole('button',{name:'Добавить в календарь',exact:true}).click();await page.waitForTimeout(100);assert.equal((await api('/api/deliveries')).length,2);
  const receipts=await api('/api/fixture/dispatch','POST',{});assert.equal(receipts[0].status,'submitted');await page.locator('#refresh-calendar').click();await page.getByText('Принято площадкой',{exact:true}).waitFor();
  await page.locator('[data-confirm-delivery]').last().click();await page.locator('#published-url').fill('https://example.com/fixture-publication');await page.locator('#submit-modal').click();await page.locator('#delivery-list').getByText('Опубликовано',{exact:true}).waitFor();assert.ok((await api('/api/deliveries')).some(d=>d.status==='published'&&d.confirmation));
  await page.screenshot({path:'artifacts/publication-desktop.png',fullPage:true});
  const liveBase=await api('/api/materials/'+m.id);await api('/api/materials/'+m.id,'PATCH',{revision:liveBase.revision,changes:{body:'Изменённый учебный текст'}});await page.getByRole('button',{name:'Сегодня в редакции',exact:true}).click();await page.getByRole('button',{name:'Публикации',exact:true}).click();await page.getByText('Исходник изменился',{exact:true}).waitFor();assert.equal(await page.locator('#variant-approve').isDisabled(),true);
  await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);await page.screenshot({path:'artifacts/publication-mobile.png',fullPage:true});
  await page.getByRole('button',{name:'Настройки',exact:true}).click();await page.locator('#open-operations').click();await page.locator('#schedule-time').fill('08:30');await page.getByRole('button',{name:'Сохранить расписание',exact:true}).click();await page.getByText('Расписание сохранено',{exact:true}).waitFor();assert.equal((await api('/api/schedule')).schedule.time,'08:30');
  await page.locator('#editorial-instructions').fill('Указывать юрисдикцию.');await page.getByRole('button',{name:'Сохранить указания',exact:true}).click();await page.getByText('Редакционные указания сохранены',{exact:true}).waitFor();assert.equal((await api('/api/editorial')).instructions,'Указывать юрисдикцию.');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);await page.screenshot({path:'artifacts/operations-mobile.png',fullPage:true});assert.deepEqual(errors,[]);
  fs.writeFileSync('artifacts/publication-browser-report.json',JSON.stringify({fixture:true,public_posts:0,passed:['dashboard','synthetic author approval','KK LinkedIn variant','exact text editing','separate approval','download','manual calendar','armed fixture transport','duplicate scheduling','submitted vs published','stale origin blocks approval','schedule settings','editorial policy','mobile no overflow'],errors},null,2));console.log('PASS publication end-to-end with isolated fixture; no public posts');
 }finally{if(browser)await browser.close();server.kill('SIGTERM');}
})().catch(e=>{console.error(e);process.exit(1)});
