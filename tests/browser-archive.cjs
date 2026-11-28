const assert=require('node:assert/strict');
const{startFixture}=require('./fixture_launch.cjs');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const fx=await startFixture();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 const context=await browser.newContext({extraHTTPHeaders:{'X-Editorial-Session':fx.token},viewport:{width:1512,height:982}});
 const page=await context.newPage();
 const dialogs=[];page.on('dialog',d=>{dialogs.push(d.message());d.accept();});
 try{
  await page.goto(fx.base+'/#access='+fx.token);await page.locator('#new-button').waitFor();
  const create=async title=>(await context.request.post(fx.base+'/api/materials',{data:{title,category:'life',body:'Текст для архива.'}})).json();
  const a=await create('Архив А'),b=await create('Архив Б');
  await page.reload();await page.locator('#new-button').waitFor();
  assert.equal(await page.locator('#archive-toggle').isHidden(),true,'toggle hidden with no archive');
  await page.locator('[data-open="'+a.id+'"]').click();
  await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,a.title);
  const before=await (await context.request.get(fx.base+'/api/materials/'+a.id)).json();
  // unsaved edit blocks archiving
  await page.locator('#body-input').fill('Несохранённая правка');
  await page.locator('#archive-button').click();
  await page.locator('#toast').filter({hasText:'Сохраните правки перед переносом в архив'}).waitFor();
  assert.equal(dialogs.length,0,'no confirm for unsaved edits');
  assert.equal((await (await context.request.get(fx.base+'/api/materials/'+a.id)).json()).archived_at,null);
  await page.locator('#discard-draft').click();
  await page.waitForFunction(()=>document.querySelector('#discard-draft')?.hidden);
  assert.ok(await page.locator('#body-input [contenteditable="true"], #body-input[contenteditable="true"]').count()>0,'editable before archive');
  // archive
  await page.locator('#archive-button').click();
  await page.locator('#archive-banner').waitFor({state:'visible'});
  assert.deepEqual(dialogs.slice(-1),['Убрать материал из библиотеки? Он перейдёт в архив, его можно вернуть.']);
  assert.equal(await page.locator('#archive-banner span').innerText(),'Материал в архиве. Правка и публикация отключены.');
  assert.equal(await page.locator('#body-input [contenteditable="true"], #body-input[contenteditable="true"]').count(),0,'editor read-only');
  assert.equal(await page.locator('#title-input').isDisabled(),true);
  assert.equal(await page.locator('[data-open="'+a.id+'"]').count(),0,'gone from library');
  assert.equal(await page.locator('[data-open="'+b.id+'"]').count(),1);
  assert.equal(await page.locator('#archive-toggle').innerText(),'Архив (1)');
  // archive view and reopen
  await page.locator('#archive-toggle').click();
  assert.equal(await page.locator('#archive-toggle').innerText(),'Библиотека');
  assert.equal(await page.locator('[data-open="'+b.id+'"]').count(),0);
  await page.reload();await page.locator('#archive-toggle').waitFor();
  await page.locator('#archive-toggle').click();
  await page.locator('[data-open="'+a.id+'"]').click();
  await page.locator('#archive-banner').waitFor({state:'visible'});
  assert.equal(await page.locator('#title-input').isDisabled(),true);
  assert.equal(await page.locator('#archive-button').isHidden(),true);
  // history is readable while archived, every restore action is disabled
  assert.equal(await page.locator('#history-button').isDisabled(),false,'history openable in archive');
  await page.locator('#history-button').click();
  await page.locator('#history-restore-all').waitFor();
  assert.equal(await page.locator('#history-restore-all').isDisabled(),true,'restore-all disabled in archive');
  assert.equal(await page.locator('[data-history-restore-hunk]:not([disabled])').count(),0,'hunk restores disabled in archive');
  await page.locator('#history-close').click();
  for(const sel of ['[data-review="revise"]','[data-review="defer"]','[data-review="reject"]','#material-variants'])assert.equal(await page.locator(sel).isDisabled(),true,sel+' disabled in archive');
  // restore
  await page.locator('#restore-button').click();
  await page.locator('#archive-banner').waitFor({state:'hidden'});
  assert.equal(await page.locator('#archive-toggle').isHidden(),true,'toggle hidden again at zero');
  await page.waitForFunction(id=>document.querySelector('[data-open="'+id+'"]'),a.id);
  for(const sel of ['[data-review="revise"]','[data-review="defer"]','[data-review="reject"]','#material-variants'])assert.equal(await page.locator(sel).isDisabled(),false,sel+' enabled again after restore');
  const after=await (await context.request.get(fx.base+'/api/materials/'+a.id)).json();
  for(const k of ['title','angle','category','body','kk_body','en_body','status','sources','claims','notes','report','approved_revision','review_base'])assert.deepEqual(after[k],before[k],k);
  assert.equal(after.archived_at,null);assert.equal(after.revision,before.revision+2);
  const history=await (await context.request.get(fx.base+'/api/materials/'+a.id+'/history')).json();
  assert.deepEqual(history.slice(-2).map(h=>h.action),['archived','restored']);
  await page.locator('#history-button').click();
  const text=await page.locator('.history-versions').innerText();
  assert.match(text,/В архив/);assert.match(text,/Возвращён из архива/);
  // restore must not replace a draft shown in the window
  const c=await create('Архив В');
  const csaved='Текст для архива.';
  await page.reload();await page.locator('#new-button').waitFor();
  await page.locator('[data-open="'+c.id+'"]').click();
  await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,c.title);
  await page.locator('#archive-button').click();
  await page.locator('#archive-banner').waitFor({state:'visible'});
  const archivedC=await (await context.request.get(fx.base+'/api/materials/'+c.id)).json();
  const draftText='Чужой черновик из другого окна';
  const put=await context.request.put(fx.base+'/api/materials/'+c.id+'/draft',{data:{client_id:'archcli000000001',base_revision:archivedC.revision,data:{body:draftText,kk_body:'',en_body:'',title:c.title,angle:'',category:'life'}}});
  assert.equal(put.ok(),true);
  await page.reload();await page.locator('#archive-toggle').waitFor();
  await page.locator('#archive-toggle').click();
  await page.locator('[data-open="'+c.id+'"]').click();
  await page.locator('#archive-banner').waitFor({state:'visible'});
  await page.waitForFunction(t=>document.querySelector('#body-input')?.innerText.includes(t),draftText);
  await page.locator('#restore-button').click();
  await page.locator('#archive-banner').waitFor({state:'hidden'});
  assert.equal((await page.locator('#body-input').innerText()).trim().includes(draftText),true,'draft text kept after restore');
  assert.equal((await page.locator('#body-input').innerText()).includes(csaved),false,'saved text did not replace the draft');
  const restoredC=await (await context.request.get(fx.base+'/api/materials/'+c.id)).json();
  assert.equal(restoredC.body,csaved,'saved copy untouched');
  const start=Date.now();let sd;
  for(;;){
   sd=await (await context.request.get(fx.base+'/api/materials/'+c.id+'/draft')).json();
   if(sd&&sd.base_revision===restoredC.revision)break;
   if(Date.now()-start>8000)break;
   await new Promise(r=>setTimeout(r,200));
  }
  assert.equal(sd.data.body,draftText,'server draft still holds the draft text');
  assert.equal(sd.base_revision,restoredC.revision,'draft rebased onto the restored revision');
  // keep the saved version when the choice came from the emergency copy: the server draft is dropped, no false notice
  const e0=await create('Архив Г');
  const e=await (await context.request.patch(fx.base+'/api/materials/'+e0.id,{data:{revision:e0.revision,changes:{angle:'Новый угол'}}})).json();
  assert.ok(e.revision>=2);
  const sp=await context.request.put(fx.base+'/api/materials/'+e.id+'/draft',{data:{client_id:'archcli000000002',base_revision:e.revision,data:{body:'Серверный черновик',kk_body:'',en_body:'',title:e.title,angle:'',category:'life'}}});
  assert.equal(sp.ok(),true);
  await page.evaluate(([id,rev])=>{const cid='archlocal0000001';localStorage.setItem('editorial.draft.emergency.'+id+'.'+cid,JSON.stringify({materialId:id,client_id:cid,base_revision:rev-1,updated_at:new Date(Date.now()+60000).toISOString(),data:{title:'Локальный',angle:'',category:'life',body:'Аварийная копия',kk_body:'',en_body:'',review_base:null}}));},[e.id,e.revision]);
  const keys=await page.evaluate(()=>Object.keys(localStorage));
  await page.reload();await page.locator('#new-button').waitFor();
  await page.locator('[data-open="'+e.id+'"]').click();
  const keep=page.locator('#keep-saved-draft');
  if(await keep.count()||await keep.waitFor({timeout:4000}).then(()=>true,()=>false)){
   await keep.click();
   await page.locator('#modal').waitFor({state:'hidden'});
   assert.equal(await page.locator('body').innerText().then(t=>t.includes('изменён в другом окне')),false,'no false other-window notice');
   const gone=await context.request.get(fx.base+'/api/materials/'+e.id+'/draft');
   assert.equal(gone.ok()?await gone.json():null,null,'server draft handled');
  }else{
   assert.fail('emergency copy did not open the choice dialog; keys '+JSON.stringify(keys));
  }
  console.log('PASS archive');
 }catch(e){console.log('FAIL archive',e.message);process.exitCode=1;}
 finally{await context.close();await browser.close();fx.stop();}
})().catch(e=>{console.error(e.message);process.exit(1)});
