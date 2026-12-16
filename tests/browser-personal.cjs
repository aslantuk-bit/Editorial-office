// «Личное»: новый пост в редакторе «Библиотеки» (смайлы из его палитры, казахская вкладка) →
// «В личный Facebook» (копирование и открытие facebook.com) → ссылка → опубликовано;
// после этого «Библиотека» снова открывает свой материал в том же редакторе.
const assert=require('node:assert/strict');
const{startFixture}=require('./fixture_launch.cjs');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const ED='#personal-word-editor #body-input';
(async()=>{
 const fx=await startFixture();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 try{
  const context=await browser.newContext({extraHTTPHeaders:{'X-Editorial-Session':fx.token},viewport:{width:1512,height:982},permissions:['clipboard-read','clipboard-write']});
  await context.route('https://www.facebook.com/**',r=>r.fulfill({status:200,contentType:'text/html',body:'<title>fb</title>'}));
  const page=await context.newPage();page.on('dialog',d=>d.accept());
  const material=await (await context.request.post(fx.base+'/api/materials',{data:{title:'Материал библиотеки',category:'life',body:'Текст библиотеки'}})).json();
  await page.goto(fx.base+'/#access='+fx.token);await page.locator('#new-button').waitFor();
  await page.locator('[data-view="personal"]').click();
  await page.locator('#personal-new').click();
  await page.locator(ED).waitFor();
  await page.locator('#personal-edit-title').fill('Заголовок');
  await page.locator(ED).click();await page.keyboard.type('Личный пост');
  await page.getByRole('button',{name:'Смайлы',exact:true}).click();
  await page.getByRole('dialog',{name:'Смайлы'}).getByRole('group',{name:'Жесты и люди'}).getByRole('button',{name:'👍',exact:true}).click();
  assert.equal((await page.evaluate(()=>window.WordEditor.getTexts())).body,'Личный пост👍');
  await page.locator('[data-personal-edit-lang="kk"]').click();
  await page.locator('#personal-edit-title').fill('Тақырып');
  await page.locator(ED).click();await page.keyboard.type('Жеке пост');
  await page.locator('[data-personal-edit-lang="ru"]').click();
  assert.equal(await page.locator('#personal-edit-title').inputValue(),'Заголовок');
  if(process.env.SHOT)await page.screenshot({path:process.env.SHOT+'-editor.png'});
  await page.locator('[data-personal-save="new"]').click();
  const card=page.locator('[data-personal-card]').first();await card.locator('[data-personal-fb]').waitFor();
  const saved=(await (await context.request.get(fx.base+'/api/personal')).json()).drafts[0];
  assert.deepEqual([saved.title,saved.body,saved.kk_title,saved.kk_body,saved.langs],['Заголовок','Личный пост👍','Тақырып','Жеке пост',['ru','kk']]);
  assert.match(await card.innerText(),/не опубликовано/);
  // Обложка по заголовку видна сразу; «Пересобрать обложку» даёт девять вариантов, выбранный становится обложкой, текст не меняется.
  const pic=card.locator('.pick-cover img');await pic.waitFor({timeout:30000});
  const first=await pic.getAttribute('src');
  if(process.env.SHOT)await page.screenshot({path:process.env.SHOT+'-cover.png'});
  await card.locator('[data-cover-open]').click();
  const dialog=page.locator('#cover-dialog'),cell=dialog.locator('[data-cover-pick="4"]:not([disabled])');await cell.waitFor({timeout:60000});
  const sheet=()=>cell.evaluate(c=>c.style.backgroundImage),was=await sheet();
  await dialog.locator('[data-cover-text="hero"]').fill('600 тыс.');
  await page.waitForFunction(old=>{const c=document.querySelector('[data-cover-pick="4"]');return !c.disabled&&c.style.backgroundImage!==old;},was,{timeout:60000});
  if(process.env.SHOT)await page.screenshot({path:process.env.SHOT+'-dialog.png'});
  await dialog.locator('[data-cover-more]').click();
  await page.waitForFunction(()=>document.querySelector('.cover-grid.loading'));await cell.waitFor({timeout:60000});
  await cell.click();await dialog.waitFor({state:'hidden',timeout:60000});
  await page.waitForFunction(was=>{const i=document.querySelector('[data-personal-card] .pick-cover img');return i&&i.getAttribute('src')!==was;},first,{timeout:30000});
  assert.equal((await (await context.request.get(fx.base+'/api/personal')).json()).drafts[0].body,saved.body);
  await card.locator('[data-personal-send]').click();
  assert.match(await page.locator('[data-personal-card] .personal-panel').innerText(),/(Площадки не подключены|Отправить сейчас)/);
  const [popup]=await Promise.all([context.waitForEvent('page'),page.locator('[data-personal-card]').first().locator('[data-personal-fb]').click()]);
  await popup.waitForURL(/^https:\/\/www\.facebook\.com\//);
  assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),'Заголовок\n\nЛичный пост👍');
  await page.locator('.personal-link').fill('https://www.facebook.com/me/posts/42');
  await page.locator('[data-personal-done]').click();
  await page.locator('h3.picks-sub',{hasText:'Опубликовано в личном Facebook'}).waitFor();
  assert.equal(await page.locator('[data-personal-card]').first().locator('a[href="https://www.facebook.com/me/posts/42"]').count(),1);
  if(process.env.SHOT)await page.screenshot({path:process.env.SHOT+'-done.png'});
  await page.locator('[data-view="picks"]').click();await page.locator('#picks-view h1').waitFor();
  assert.doesNotMatch(await page.locator('#picks-view').innerText(),/Личный пост/);
  await page.locator('[data-view="library"]').click();
  await page.locator('[data-open="'+material.id+'"]').click();
  await page.waitForFunction(b=>window.WordEditor?.getTexts().body===b&&document.querySelector('#body-editor #body-input'),'Текст библиотеки');
  assert.equal(await page.locator('#personal-word-editor').count(),0);
  console.log('browser-personal: OK');
 }finally{await browser.close();fx.stop();}
})().catch(e=>{console.error(e);process.exit(1);});
