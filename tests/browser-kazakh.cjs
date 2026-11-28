const fs=require('node:fs'),assert=require('node:assert/strict');
const{startFixture}=require('./fixture_launch.cjs');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const fx=await startFixture(),token=fx.token,base=fx.base;
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 const context=await browser.newContext({viewport:{width:1512,height:982},extraHTTPHeaders:{'X-Editorial-Session':token},acceptDownloads:true});
 const page=await context.newPage();page.on('dialog',d=>d.accept());const errors=[];page.on('pageerror',e=>errors.push(e.message));let id;
 const kk='Қазақша оқу нұсқасы: Ә, Ғ, Қ, Ң, Ө, Ұ, Ү, Һ, І.';
 const texts={ru:'Русский учебный текст. Передача кода предусмотрена учебным договором.',kk,en:'English training text. The fictional agreement provides for code handover.'};
 try{
  await page.goto(base+'/#access='+token);
  await page.locator('#new-button').waitFor();
  const m=await(await context.request.post(base+'/api/materials',{data:{title:'QA Kazakh edition '+Date.now(),category:'technology',body:texts.ru}})).json();id=m.id;
  await context.request.patch(base+'/api/materials/'+id,{data:{revision:1,changes:{kk_body:kk,en_body:texts.en,notes:'Учебный материал для проверки языков.',sources:[{id:'s',title:'Вымышленный договор','text':'Учебный договор предусматривает передачу исходного кода.','read_status':'supplied','provenance':'user','authority':'primary'}],claims:[{id:'c',text:'В учебном договоре предусмотрена передача кода.',kind:'fact',central:true,evidence:[{source_id:'s',quote:'предусматривает передачу исходного кода',role:'support'}]}]}}});
  await page.reload();await page.locator('[data-open="'+id+'"]').click();await page.waitForFunction(id=>document.querySelector('.material-item.selected')?.dataset.open===id,id);
  await page.getByRole('button',{name:/^Казахский/}).click();
  assert.equal((await page.locator('#body-input').innerText()).trim(),kk);
  assert.equal(await page.locator('#body-input').getAttribute('lang'),'kk');
  const edited=kk+' Сақталған түзету.';
  await page.locator('#body-input').fill(edited);
  await page.getByRole('button',{name:/^Английский/}).click();await page.locator('#body-input').fill(texts.en+' Saved edit.');
  await page.getByRole('button',{name:/^Русский/}).click();await page.locator('#body-input').fill(texts.ru+' Сохранённая правка.');
  await page.getByRole('button',{name:/^Казахский/}).click();assert.equal((await page.locator('#body-input').innerText()).trim(),edited);
  await page.locator('#save-button').click();await page.waitForFunction(()=>document.querySelector('#save-state')?.textContent.startsWith('Сохранено'));
  await page.reload();await page.getByRole('button',{name:/^Казахский/}).click();assert.equal((await page.locator('#body-input').innerText()).trim(),edited);
  const downloadPromise=page.waitForEvent('download');await page.getByRole('button',{name:'Скачать Markdown',exact:true}).click();
  const download=await downloadPromise;await download.saveAs('artifacts/kazakh-export.md');
  const markdown=fs.readFileSync('artifacts/kazakh-export.md','utf8');
  for(const text of ['## Қазақша',edited,'Saved edit.','Сохранённая правка.'])assert.ok(markdown.includes(text));
  await page.getByRole('button',{name:'История',exact:true}).click();await page.locator('[data-history-version="2"]').click();await page.locator('#history-restore-all').click();await page.locator('#history-close').click();await page.locator('#save-button').click();await page.waitForFunction(()=>document.querySelector('#save-state')?.textContent.startsWith('Сохранено'));
  await page.getByRole('button',{name:/^Казахский/}).click();
  // After a restore the editor shows the removed words as tracked deletions, so compare the resulting text, not the rendered markup.
  assert.equal((await page.evaluate(()=>WordEditor.getTexts())).kk_body,kk);
  await page.locator('#body-input').fill('');await page.locator('#save-button').click();await page.waitForFunction(()=>document.querySelector('#save-state')?.textContent.startsWith('Сохранено'));
  await page.getByRole('button',{name:'Я проверил основания',exact:true}).click();await page.getByRole('dialog').getByRole('button',{name:'Я проверил',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.editor-toolbar .status')?.textContent==='Нужны основания');
  assert.equal(await page.getByRole('button',{name:'Одобрить текст',exact:true}).isDisabled(),true);
  assert.ok((await page.locator('#evidence-panel').innerText()).includes('Добавьте казахскую версию'));
  await page.locator('#body-input').fill(kk);await page.locator('#save-button').click();await page.waitForFunction(()=>document.querySelector('#save-state')?.textContent.startsWith('Сохранено'));
  await page.getByRole('button',{name:'Я проверил основания',exact:true}).click();await page.getByRole('dialog').getByRole('button',{name:'Я проверил',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.editor-toolbar .status')?.textContent==='На финальной проверке');
  await page.setViewportSize({width:390,height:844});if(await page.locator('#close-evidence').isVisible())await page.locator('#close-evidence').click();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  for(const label of [/^Русский/,/^Казахский/,/^Английский/])assert.equal(await page.getByRole('button',{name:label}).isVisible(),true);
  await page.screenshot({path:'artifacts/kazakh-mobile.png',fullPage:true});
  assert.deepEqual(errors,[]);
  console.log('PASS RU/KK/EN switching, Unicode persistence, export, history restore, required Kazakh gate and mobile tabs');
 }finally{
  fs.writeFileSync('artifacts/kazakh-browser-report.json',JSON.stringify({material_id:id,console_errors:errors},null,2));
  await browser.close();fx.stop();
 }
})().catch(e=>{console.error(e);process.exit(1)});

