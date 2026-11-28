const assert=require('node:assert/strict');
const fs=require('node:fs');
const{startFixture}=require('./fixture_launch.cjs');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const fx=await startFixture();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 const failures=[];
 for(const name of ['evidence-links','typing-during-save','selection-during-save']){
  const context=await browser.newContext({extraHTTPHeaders:{'X-Editorial-Session':fx.token},viewport:{width:1512,height:982}});
  const page=await context.newPage();page.on('dialog',d=>d.accept());
  try{
   await page.goto(fx.base+'/#access='+fx.token);await page.locator('#new-button').waitFor();
   const create=async title=>(await context.request.post(fx.base+'/api/materials',{data:{title,category:'life',body:'Исходный текст для проверки сохранности.'}})).json();
   const a=await create('QA '+name+' A'),b=await create('QA '+name+' B');
   if(name==='evidence-links'){
    await context.request.patch(fx.base+'/api/materials/'+a.id,{data:{revision:1,changes:{sources:[{id:'s',title:'Учебный','text':'Первый фрагмент. Второй фрагмент. Третий фрагмент.','read_status':'supplied','provenance':'user','authority':'primary'}],claims:[{id:'c',text:'Учебное утверждение',kind:'fact',central:true,evidence:['Первый фрагмент','Второй фрагмент','Третий фрагмент'].map(quote=>({source_id:'s',quote,role:'support'}))}]}}});
   }
   await page.reload();await page.locator('[data-open="'+a.id+'"]').click();await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,a.title);
   if(name==='evidence-links'){
    await page.locator('#evidence-button').click();await page.locator('[data-edit-claim="0"]').click();
    assert.equal(await page.locator('textarea[name^="quote_"]').count(),3);
    await page.locator('#submit-modal').click();
    const saved=await (await context.request.get(fx.base+'/api/materials/'+a.id)).json();
    assert.equal(saved.claims[0].evidence.length,3);
   }else{
    let release,started;const gate=new Promise(r=>release=r),start=new Promise(r=>started=r);
    await page.route('**/api/materials/'+a.id,async route=>{
      if(route.request().method()==='PATCH'){const response=await route.fetch();started();await gate;await route.fulfill({response});}else await route.continue();
    });
    await page.locator('#body-input').fill('Отправляемая правка');
    await page.locator('#save-button').click();await start;
    if(name==='typing-during-save')await page.locator('#body-input').fill('Новая несохранённая правка');
    else{await page.locator('[data-open="'+b.id+'"]').click();await page.waitForFunction(t=>document.querySelector('#title-input')?.value===t,b.title);}
    release();await page.waitForTimeout(250);
    if(name==='typing-during-save')assert.equal((await page.locator('#body-input').innerText()).trim(),'Новая несохранённая правка');
    else assert.equal(await page.locator('#title-input').inputValue(),b.title);
   }
   console.log('PASS',name);
  }catch(e){console.log('FAIL',name,e.message);failures.push(name);}finally{await context.close();}
 }
 await browser.close();fx.stop();assert.deepEqual(failures,[]);
})().catch(e=>{console.error(e.message);process.exit(1)});

