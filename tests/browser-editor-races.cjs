const assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const MOD=process.platform==='darwin'?'Meta':'Control',ED='#document .ProseMirror',T=10000;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function gate(){let release;const p=new Promise(r=>{release=r});return{p,release}}
async function poll(fn,msg,ms=T){const end=Date.now()+ms;let last;while(Date.now()<end){try{last=await fn();if(last)return last}catch(e){last=e}await sleep(50)}throw new Error('timeout: '+msg+' '+(last&&last.message||''))}
(async()=>{
const server=spawn('python3',['-u','tests/ui_fixture_server.py'],{stdio:['ignore','pipe','pipe']});
const gates=[];let browser;
const mkGate=()=>{const g=gate();gates.push(g);return g};
try{
const fixture=await new Promise((resolve,reject)=>{let d='';server.stdout.on('data',b=>{d+=b;if(d.includes('\n')){try{resolve(JSON.parse(d.split('\n')[0]))}catch(e){reject(e)}}});server.stderr.on('data',b=>process.stderr.write(b));server.on('exit',c=>reject(new Error('fixture exited '+c)));setTimeout(()=>reject(new Error('fixture startup timeout')),15000).unref()});
const base='http://127.0.0.1:'+fixture.port;
browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
const context=await browser.newContext({viewport:{width:1512,height:982},extraHTTPHeaders:{'X-Editorial-Session':fixture.token}});
const errors=[];
async function raw(path,method='GET',data){const r=await context.request.fetch(base+path,{method,...(data?{data}:{})});let v=null;try{v=await r.json()}catch{}return{status:r.status(),ok:r.ok(),body:v}}
async function api(path,method='GET',data){const r=await raw(path,method,data);if(!r.ok)throw new Error(path+' '+r.status+' '+JSON.stringify(r.body));return r.body}
async function mk(title,body){return api('/api/materials','POST',{title,category:'life',body})}
async function patch(m,changes){return api('/api/materials/'+m.id,'PATCH',{revision:m.revision,changes})}
async function newPage(){const p=await context.newPage();p.on('pageerror',e=>errors.push('pageerror '+e.message));p.on('console',m=>{if(m.text().includes('Content Security Policy'))errors.push('csp '+m.text())});p.on('dialog',d=>d.accept());await p.goto(base+'/#access='+fixture.token);await p.waitForFunction(()=>window.WordEditor&&typeof state!=='undefined'&&state.current&&document.querySelector('#document .ProseMirror'),null,{timeout:T});return p}
const texts=p=>p.evaluate(()=>window.WordEditor.getTexts());
async function openM(p,id,body){await p.locator(`[data-open='${id}']`).click({timeout:T});await bodyIs(p,body)}
async function bodyIs(p,b){await p.waitForFunction(b=>window.WordEditor&&window.WordEditor.getTexts().body===b,b,{timeout:T})}
async function typeEnd(p,t){await p.waitForFunction(()=>document.querySelector('#body-input')?.getAttribute('contenteditable')==='true',null,{timeout:T});await p.locator(ED).click({timeout:T});await p.keyboard.press('Control+End');await p.keyboard.press('Meta+ArrowDown');await p.keyboard.type(t)}
async function undoUntil(p,target){for(let i=0;i<30;i++){if((await texts(p)).body===target)return;await p.locator(ED).focus();await p.keyboard.press(MOD+'+z');await p.evaluate(()=>0)}assert.equal((await texts(p)).body,target)}
const draftStatus=id=>raw('/api/materials/'+id+'/draft').then(r=>r.status);
const draftHas=async(id,s)=>{const r=await context.request.fetch(base+'/api/materials/'+id+'/draft');return r.ok()&&(await r.text()).includes(s)};
const saveBtn=p=>p.getByRole('button',{name:'Сохранить',exact:true});
const patchRoute='**/api/materials/*';
async function holdPatch(p,gt,served){const h=async r=>{if(r.request().method()!=='PATCH'){await r.continue();return}const resp=await r.fetch();served.done=true;await gt.p;await r.fulfill({response:resp})};await p.route(patchRoute,h);return h}
try{
const A0='Исходный текст A.';
// 1 delayed PATCH keeps new edits
let m=await mk('Гонка 1',A0),p=await newPage();await openM(p,m.id,A0);
let g=mkGate(),served={};await holdPatch(p,g,served);
await typeEnd(p,' Снимок');await p.locator('#title-input').fill('Заголовок снимка');
const snap=A0+' Снимок';
await saveBtn(p).click();await poll(()=>served.done,'patch served');
assert.equal((await api('/api/materials/'+m.id)).body,snap);
await typeEnd(p,' Новая правка');await p.locator('#title-input').fill('Заголовок после');
const angle=p.locator('#angle-input'),cat=p.locator('#editor-category');
await angle.fill('Новый ракурс');await cat.selectOption('technology');
g.release();
const want=snap+' Новая правка';
await bodyIs(p,want);
assert.equal(await p.locator('#title-input').inputValue(),'Заголовок после');
assert.equal(await angle.inputValue(),'Новый ракурс');
assert.equal(await cat.inputValue(),'technology');
await poll(async()=>(await draftHas(m.id,'Новая правка')),'draft saved');
const srv=await api('/api/materials/'+m.id);assert.equal(srv.body,snap);
await p.reload();
if(!(await p.evaluate(b=>!!window.WordEditor&&window.WordEditor.getTexts().body===b,want).catch(()=>false)))await openM(p,m.id,want);
await bodyIs(p,want);
assert.equal(await p.locator('#title-input').inputValue(),'Заголовок после');
assert.equal(await p.locator('#angle-input').inputValue(),'Новый ракурс');
assert.equal(await p.locator('#editor-category').inputValue(),'technology');
const dj=await raw('/api/materials/'+m.id+'/draft');assert.equal(dj.status,200);
assert.equal(dj.body.base_revision,srv.revision,'draft base is new revision');
assert.equal(dj.body.data.body,want);
assert.equal(dj.body.data.title,'Заголовок после');
assert.equal(dj.body.data.angle,'Новый ракурс');
assert.equal(dj.body.data.category,'technology');
await p.close();console.log('PASS delayed patch keeps new edits');
// 2 navigate to B while A response held
const a=await mk('Гонка A',A0),b=await mk('Гонка B','Текст B');p=await newPage();await openM(p,a.id,A0);
g=mkGate();served={};await holdPatch(p,g,served);
await typeEnd(p,' Правка A');await saveBtn(p).click();await poll(()=>served.done,'A served');
await typeEnd(p,' Новая правка A во время сохранения');
await p.locator(`[data-open='${b.id}']`).click({timeout:T});await bodyIs(p,'Текст B');
const fin=p.waitForEvent('requestfinished',{predicate:q=>q.method()==='PATCH',timeout:T});
g.release();await fin;
assert.equal((await texts(p)).body,'Текст B');assert.equal((await api('/api/materials/'+b.id)).body,'Текст B');
await openM(p,a.id,A0+' Правка A Новая правка A во время сохранения');assert.equal((await api('/api/materials/'+a.id)).body,A0+' Правка A');
await poll(async()=>{const d=await raw('/api/materials/'+a.id+'/draft');return d.ok&&d.body.data.body===A0+' Правка A Новая правка A во время сохранения'&&d.body.base_revision===(await api('/api/materials/'+a.id)).revision},'inactive A latest draft');
await p.close();console.log('PASS navigate while response held');
// 4 stale draft base: server PATCH deletes drafts, so PUT draft after patch with old base
m=await mk('Черновик база',A0);
const m2=await patch(m,{body:A0+' серверная'});
assert.ok(m2.revision>m.revision);
await api('/api/materials/'+m.id+'/draft','PUT',{client_id:'racecli000000001',base_revision:m.revision,data:{body:A0+' из черновика',kk_body:'',en_body:'',title:'Черновик база',angle:'',category:'life'}});
assert.equal((await api('/api/materials/'+m.id+'/draft')).base_revision,m.revision);
p=await newPage();
if(!(await p.evaluate(id=>state.current?.id===id,m.id)))await p.locator(`[data-open='${m.id}']`).click({timeout:T});
await p.getByText('Есть несохранённый черновик').waitFor({timeout:T});
await p.getByRole('button',{name:'Открыть черновик'}).click();
await bodyIs(p,A0+' из черновика');
await poll(async()=>{const d=await raw('/api/materials/'+m.id+'/draft');return d.ok&&d.body.base_revision===m2.revision},'rebased draft');
await p.close();
const n=await mk('Черновик keep',A0);
const n2=await patch(n,{body:A0+' сохранено'});
await api('/api/materials/'+n.id+'/draft','PUT',{client_id:'racecli000000002',base_revision:n.revision,data:{body:'Чужой',kk_body:'',en_body:'',title:'Черновик keep',angle:'',category:'life'}});
assert.equal((await api('/api/materials/'+n.id+'/draft')).base_revision,n.revision);
p=await newPage();
if(!(await p.evaluate(id=>state.current?.id===id,n.id)))await p.locator(`[data-open='${n.id}']`).click({timeout:T});
await p.getByText('Есть несохранённый черновик').waitFor({timeout:T});
await p.getByRole('button',{name:'Оставить сохранённую версию'}).click();
await bodyIs(p,A0+' сохранено');
await poll(async()=>(await draftStatus(n.id))===404,'draft deleted');
assert.equal((await api('/api/materials/'+n.id)).revision,n2.revision);
await p.close();console.log('PASS stale draft choices');
// 5 undo to saved text clears draft
m=await mk('Откат',A0);p=await newPage();await openM(p,m.id,A0);
await typeEnd(p,' лишнее');await poll(()=>draftHas(m.id,'лишнее'),'draft written');
await undoUntil(p,A0);
await poll(async()=>(await draftStatus(m.id))===404,'draft 404 after undo');
await p.reload();
if(!(await p.evaluate(b=>!!window.WordEditor&&window.WordEditor.getTexts().body===b,A0).catch(()=>false)))await p.locator(`[data-open='${m.id}']`).click({timeout:T});
await bodyIs(p,A0);
assert.equal(await draftStatus(m.id),404);
await p.close();console.log('PASS undo to baseline drops draft');
// 6 history restore
m=await mk('История','Версия один');const v2=await patch(m,{body:'Версия два'});await patch(v2,{body:'Версия три'});
p=await newPage();await openM(p,m.id,'Версия три');
await p.getByRole('button',{name:'История',exact:true}).click();
await p.locator('[data-history-version="1"]').click();
await p.locator('#history-restore-all').click();
assert.equal((await api('/api/materials/'+m.id)).body,'Версия три');
await p.locator('#history-close').click();
await saveBtn(p).click();
await bodyIs(p,'Версия один');
await poll(async()=>(await api('/api/materials/'+m.id)).body==='Версия один','restored on server');
await undoUntil(p,'Версия три');
assert.equal((await texts(p)).body,'Версия три');
await poll(()=>p.evaluate(()=>window.WordEditor.isDirty()),'dirty after undo');
await p.close();console.log('PASS history restore undo');
// 7 in-flight PUT drain
m=await mk('Дренаж',A0);p=await newPage();await openM(p,m.id,A0);
const pg=mkGate();let putHeld=false,putDone=false,patchEarly=false;
await p.route('**/api/materials/*/draft',async r=>{if(r.request().method()!=='PUT'){await r.continue();return}const resp=await r.fetch();putHeld=true;await pg.p;await r.fulfill({response:resp});putDone=true});
await p.route(patchRoute,async r=>{if(r.request().method()==='PATCH'&&!putDone)patchEarly=true;await r.continue()});
await typeEnd(p,' Дренаж');await poll(()=>putHeld,'put held');
await saveBtn(p).click();
// Negative assertion needs a short observation window: no event exists for a PATCH that must NOT happen.
await sleep(300);assert.equal(patchEarly,false,'PATCH before PUT finished');
pg.release();
await poll(async()=>(await api('/api/materials/'+m.id)).body===A0+' Дренаж','patch landed');
await poll(async()=>(await draftStatus(m.id))===404,'draft removed');
assert.equal(patchEarly,false);
await p.reload();
if(!(await p.evaluate(b=>!!window.WordEditor&&window.WordEditor.getTexts().body===b,A0+' Дренаж').catch(()=>false)))await p.locator(`[data-open='${m.id}']`).click({timeout:T});
await bodyIs(p,A0+' Дренаж');
assert.equal(await draftStatus(m.id),404);
await p.close();console.log('PASS in-flight PUT drain');
// 8 closed emergency client must not resurrect stale text after another window saves
const bigA='я'.repeat(70000),titleA='Аварийный заголовок A';
m=await mk('Аварийный',A0);const pageA=await newPage();await openM(pageA,m.id,A0);
await pageA.route('**/api/materials/*/draft',r=>r.request().method()==='PUT'?r.abort():r.continue());
await pageA.locator('#title-input').fill(titleA);
await pageA.evaluate(t=>{window.__bigText=t},bigA);
await pageA.locator(ED).click({timeout:T});await pageA.keyboard.press(MOD+'+a');await pageA.keyboard.insertText(bigA);
await bodyIs(pageA,bigA);
assert.equal((await texts(pageA)).body,bigA);
await pageA.close({runBeforeUnload:false});
const pageB=await context.newPage();
pageB.on('pageerror',e=>errors.push('pageerror '+e.message));pageB.on('console',x=>{if(x.text().includes('Content Security Policy'))errors.push('csp '+x.text())});pageB.on('dialog',d=>d.accept());
await pageB.goto(base+'/#access='+fixture.token);await pageB.waitForSelector('#material-list',{timeout:T});
await pageB.locator(`[data-open='${m.id}']`).click({timeout:T});
await bodyIs(pageB,bigA);
assert.equal(await pageB.locator('#title-input').inputValue(),titleA);
const titleB='Заголовок B после аварии',bodyB=A0+' Сохранено в B';
await pageB.locator(ED).fill(bodyB);
await pageB.locator('#title-input').fill(titleB);
const revBefore=(await api('/api/materials/'+m.id)).revision;
await saveBtn(pageB).click();
await poll(async()=>{const s=await api('/api/materials/'+m.id);return s.body===bodyB&&s.title===titleB&&s.revision>revBefore},'B saved');
await pageB.close();
const pageC=await newPage();
await pageC.locator(`[data-open='${m.id}']`).click({timeout:T});
await bodyIs(pageC,bodyB);
assert.equal(await pageC.locator('#title-input').inputValue(),titleB);
assert.equal(await pageC.getByText('Есть несохранённый черновик').isVisible().catch(()=>false),false);
assert.equal(await pageC.locator('#modal').isVisible().catch(()=>false),false);
assert.equal(await draftStatus(m.id),404);
const fin8=await api('/api/materials/'+m.id);assert.equal(fin8.body,bodyB);assert.equal(fin8.title,titleB);
await pageC.close();console.log('PASS closed emergency client does not resurrect stale text');
// Existing drafts must be read before any author mutation becomes available.
const unseen=await mk('Медленная загрузка',A0);
await api('/api/materials/'+unseen.id+'/draft','PUT',{client_id:'slowget000000001',base_revision:unseen.revision,data:{body:'Ранее не показанный черновик',title:'Черновик до загрузки'}});
const filler=await mk('Начальная другая тема','Другая тема');p=await newPage();await openM(p,filler.id,'Другая тема');
const dg=mkGate();let draftGetHeld=false;
await p.route('**/api/materials/'+unseen.id+'/draft',async r=>{if(r.request().method()!=='GET')return r.continue();const response=await r.fetch();draftGetHeld=true;await dg.p;await r.fulfill({response});});
await p.locator(`[data-open='${unseen.id}']`).click();await poll(()=>draftGetHeld,'draft GET held');
assert.equal(await p.locator(ED).getAttribute('contenteditable'),'false');
for(const sel of ['#title-input','#angle-input','#editor-category','#save-button','#prepare-button','#human-check-button','#history-button'])assert.equal(await p.locator(sel).isDisabled(),true,sel+' while loading');
assert.equal(await p.evaluate(async()=>{try{await save();return false}catch{return true}}),true,'programmatic save is guarded');
assert.equal((await api('/api/materials/'+unseen.id)).body,A0);
dg.release();await bodyIs(p,'Ранее не показанный черновик');assert.equal(await p.locator(ED).getAttribute('contenteditable'),'true');
assert.equal((await api('/api/materials/'+unseen.id)).revision,unseen.revision);await p.close();console.log('PASS delayed draft GET locks edits and preserves unseen draft');
// A failed draft read stays locked and can be retried explicitly.
const failed=await mk('Повтор загрузки',A0);
await api('/api/materials/'+failed.id+'/draft','PUT',{client_id:'retryget00000001',base_revision:failed.revision,data:{body:'Текст после повторной загрузки'}});
const filler2=await mk('Другая начальная','Другой старт');p=await newPage();await openM(p,filler2.id,'Другой старт');
const failGet=r=>r.request().method()==='GET'?r.abort():r.continue();
await p.route('**/api/materials/'+failed.id+'/draft',failGet);await p.locator(`[data-open='${failed.id}']`).click();
await p.locator('#retry-draft').waitFor({state:'visible'});assert.equal(await p.locator(ED).getAttribute('contenteditable'),'false');
await p.unroute('**/api/materials/'+failed.id+'/draft',failGet);await p.locator('#retry-draft').click();await bodyIs(p,'Текст после повторной загрузки');assert.equal(await p.locator(ED).getAttribute('contenteditable'),'true');
assert.equal((await api('/api/materials/'+failed.id)).revision,failed.revision);await p.close();console.log('PASS failed draft GET remains locked until retry');
// Two windows: discarding or undoing in A must never delete B's newer draft.
for(const how of ['discard','undo']){
const tw=await mk('Два окна '+how,A0),pa=await newPage(),pb=await newPage();
await openM(pa,tw.id,A0);await openM(pb,tw.id,A0);
await typeEnd(pa,' Правка A');await poll(()=>draftHas(tw.id,'Правка A'),'A draft saved');
await pb.locator(ED).click({timeout:T});await pb.keyboard.press('Control+End');await pb.keyboard.press('Meta+ArrowDown');await pb.keyboard.type(' Правка B');
await poll(()=>draftHas(tw.id,'Правка B'),'B draft saved');
if(how==='discard')await pa.locator('#discard-draft').click();else await undoUntil(pa,A0);
await poll(async()=>(await pa.locator('#save-state').textContent()).includes('Черновик изменён в другом окне'),'A shows other-window notice');
assert.equal(await draftHas(tw.id,'Правка B'),true,'B draft kept on server ('+how+')');
await pa.locator('#load-other-draft').waitFor({state:'visible',timeout:T});
await pa.locator('#load-other-draft').click();await bodyIs(pa,A0+' Правка B');
await pa.close();await pb.close();}
{const fm=await mk('Сбой отбрасывания',A0),pf=await newPage();await openM(pf,fm.id,A0);await typeEnd(pf,' Моя правка');await poll(()=>draftHas(fm.id,'Моя правка'),'own draft saved');
let failed=0;const failDel=async r=>{if(r.request().method()==='DELETE'&&failed<1){failed++;await r.abort()}else await r.continue()};await pf.route('**/api/materials/*/draft',failDel);
await pf.locator('#discard-draft').click();await poll(()=>failed===1,'first DELETE failed');await pf.waitForTimeout(300);
await pf.locator('#discard-draft').click();await poll(async()=>(await draftStatus(fm.id))===404,'own draft deleted on retry');
await bodyIs(pf,A0);assert.equal((await pf.locator('#save-state').textContent()).includes('другом окне'),false,'no false other-window notice');await pf.close();}
console.log('PASS two windows never discard each other draft');
assert.deepEqual(errors,[]);console.log('PASS browser editor races');
}finally{gates.forEach(x=>x.release())}
}finally{if(browser)await browser.close();server.kill('SIGTERM')}
})().catch(e=>{console.error(e);process.exit(1)});
