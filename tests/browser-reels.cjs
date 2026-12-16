// Ролик Reels в карточках «Подборки» и «Личного»: состояния рамки, плеер, редактор сценария,
// опрос, ширина 340 px. API ролика и списки подставные (route), сервер — учебный экземпляр.
const assert=require('node:assert/strict');
const{startFixture}=require('./fixture_launch.cjs');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const PNG=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==','base64');
const COVER='data:image/png;base64,'+PNG.toString('base64');
const SCRIPT=()=>({scenes:[
 {type:'hook',screen:'Штраф за газон?',voice:'Штраф за газон?',params:{}},
 {type:'number',screen:'10 МРП',voice:'Штраф до десяти МРП за вытоптанный газон.',params:{value:'10 МРП',label:'максимальный штраф'}},
 {type:'quote',screen:'Норма',voice:'Так сказано в кодексе.',params:{text:'Повреждение газонов влечёт штраф.',highlight:['штраф'],ref:'ст. 100'}},
 {type:'calc',screen:'Расчёт',voice:'Считаем.',params:{rows:[{label:'Штраф',a:'10',op:'×',b:'3932',result:'39320'}]}},
 {type:'outro',screen:'Вывод',voice:'Подробный разбор — в посте.',params:{}}],
 caption:'Штраф за газон.\nПодробно — в посте в профиле'});
function makeReels(){
 const reels={};
 const get=(kind,id)=>reels[kind+':'+id]||(reels[kind+':'+id]={kind,owner_id:id,status:'empty',revision:0,script:null,built:null,error:null,check:[],stale:false,busy:null,video_url:null,poster_url:null});
 const stamps={n:0};
 const built=(r)=>{r.status='draft';r.busy=null;r.built={at:'t'+(++stamps.n),script_revision:r.revision,voice:'draft',video:'v.mp4',poster:'p.jpg',duration:32.4,durations:[2,5,8,10,7.4]};r.video_url=`/api/reels/${r.kind}/${r.owner_id}/video?v=${r.revision}`;r.poster_url=`/api/reels/${r.kind}/${r.owner_id}/poster?v=${r.revision}`;r.stale=false;};
 return {reels,get,built,list:(kind,id)=>{const r={...get(kind,id)};r.check_count=r.check.length;r.has_script=!!r.script;delete r.check;delete r.script;return r;}};
}
(async()=>{
 const fx=await startFixture();
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 try{
  const R=makeReels(),posts=[];
  const context=await browser.newContext({extraHTTPHeaders:{'X-Editorial-Session':fx.token},viewport:{width:1512,height:982}});
  const json=(route,data,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(data)});
  const picked=[{id:'pk1',revision:3,title:'Штраф за газон',body:'Текст поста про газон.',kk_body:'',en_body:'',origin_url:'https://example.org/a',category:'life',status:'pending',cover_style:'a',pick:{langs:['ru']}}];
  const personal=[{id:'ps1',revision:2,title:'Личный пост',text:'Текст личного поста',kk_text:'',kk_body:'',status:'draft',cover:false,deliveries:{}}];
  await context.route('**/api/picks',r=>r.request().method()==='GET'?json(r,{waiting:picked.map(m=>({...m,reel:R.list('pick',m.id)})),chosen:[],series:[],run:null,schedule:{time:'08:00'},targets:[{platform:'instagram',name:'ig'},{platform:'facebook',name:'fb'},{platform:'telegram',name:'tg'}],covers:{a:'Тест'},ai_note:{},publish_langs:['ru'],manners:{}}):r.continue());
  await context.route('**/api/picks/*/cover',r=>json(r,{image:COVER,title:picked[0].title,style:'a'}));
  await context.route('**/api/personal',r=>r.request().method()==='GET'?json(r,{drafts:personal.map(p=>({...p,reel:R.list('personal',p.id)})),published:[],series:[],targets:[]}):r.continue());
  const calls=[];
  const SIL=['aidar','baya','eugene','kseniya','xenia'];
  const V={state:{engine:'silero',key_present:false,speed:1,voice:{engine:'silero',voice_id:'aidar',name:'aidar'},voices:[],silero:{ok:false,voices:SIL},apple:{voices:[]}},calls:[],fetched:[]};
  await context.route('**/api/jobs/jv',r=>json(r,{id:'jv',status:'done'}));
  await context.route('**/api/reels/**',async route=>{
   const req=route.request(),url=new URL(req.url()),[,,,kind,id,action]=url.pathname.split('/');
   if(kind==='voice'){
    const sub=[id,action].filter(Boolean).join('/');
    if(req.method()==='GET'&&!sub)return V.fail?json(route,{error:'сбой'},500):json(route,V.state);
    if(req.method()==='GET'&&id==='sample'){assert.ok(req.headers()['x-editorial-session'],'нет заголовка сессии у образца');V.fetched.push(action);return route.fulfill({status:200,contentType:'audio/mpeg',body:Buffer.from('mp3')});}
    const vb=req.postDataJSON?.()||{};V.calls.push('POST '+sub+' '+JSON.stringify(vb));
    if(sub==='key'){V.state.key_present=true;return json(route,{key_present:true});}
    if(sub==='samples'){V.state.voices=[1,2,3,4].map(n=>({id:'v'+n,name:'Голос '+n}));return json(route,{id:'jv'},202);}
    if(sub==='speed'){V.state.speed=vb.speed;return json(route,V.state);}
    if(sub==='choose'){if(vb.engine==='apple'){V.state.engine='apple';V.state.voice={engine:'apple',voice_id:vb.voice_id,name:'Yuri (Enhanced)'};return json(route,V.state);}if(vb.engine==='silero'){V.state.engine='silero';V.state.voice={engine:'silero',voice_id:vb.voice_id,name:vb.voice_id};}else{V.state.engine='elevenlabs';V.state.voice={engine:'elevenlabs',voice_id:vb.voice_id,name:'Голос '+vb.voice_id.slice(1)};}return json(route,V.state);}
    return json(route,{error:'нет'},404);
   }
   const r=R.get(kind,id);
   if(req.method()==='GET'&&(action==='poster'||action==='video')){
    assert.ok(req.headers()['x-editorial-session'],'нет заголовка сессии у '+action);
    calls.push('GET '+action);
    return route.fulfill({status:200,contentType:action==='poster'?'image/png':'video/mp4',body:action==='poster'?PNG:Buffer.from('video')});
   }
   if(req.method()==='GET')return json(route,{...r,check:r.check});
   const body=req.postDataJSON?.()||{};calls.push('POST '+action+' '+JSON.stringify(body).slice(0,action==='plan'?120:40));
   if(action==='make'){r.status='scripting';r.busy='reel_script';r.revision=1;r.script=SCRIPT();return json(route,{id:'j1'},202);}
   if(action==='resolve'){r.resolved=body;r.deliveries={...r.deliveries,[body.platform]:body.outcome==='published'?{status:'published',url:body.url||null,resolved:'author'}:{status:'failed',error:'Автор проверил: ролика на площадке нет'}};return json(route,{...r});}
   if(action==='deliver'&&r.failDeliver)return json(route,{error:'Площадка недоступна'},500);
   if(action==='deliver'){r.deliveries={instagram:{status:'published',post_id:'1',comment:{status:'failed',error:'Нет доступа'}},facebook:{status:'failed',error:'Площадка не ответила'}};return json(route,{id:'j3'},202);}
   if(action==='plan'){
    if(body.at===null){r.plan_at=null;r.status='final';return json(route,{...r});}
    if(r.sameDay&&!body.confirm)return json(route,{conflict:true,suggest:'2026-12-20T09:30'});
    r.plan_at=body.at;r.status='planned';r.suggest_at=null;r.platforms=body.platforms||null;r.same_day=!!r.sameDay;return json(route,{...r});
   }
   if(action==='retry'){r.retried=body;return json(route,{id:'j4'},202);}
   if(action==='render'){r.status='rendering';r.busy='reel_render';return json(route,{id:'j2'},202);}
   if(action==='look'){r.look=body.look;r.stale=!!r.built;return json(route,{...r});}
   if(action==='script'){
    if(body.revision!==r.revision)return json(route,{error:'Ролик изменён'},409);
    r.script=body.script;r.revision+=1;r.stale=!!r.built;r.last=body;return json(route,{...r});
   }
   return json(route,{error:'нет'},404);
  });
  const page=await context.newPage();const dialogs=[];page.on('dialog',d=>{dialogs.push(d.message());d.accept();});
  const errors=[];page.on('pageerror',e=>errors.push(String(e)));
  await page.goto(fx.base+'/#access='+fx.token);await page.locator('#new-button').waitFor();
  await page.evaluate(()=>{window.__revoked=[];const o=URL.revokeObjectURL.bind(URL);URL.revokeObjectURL=u=>{window.__revoked.push(u);return o(u);};});
  await page.locator('[data-view="picks"]').click();
  const card=page.locator('[data-pick-card="pk1"]');await card.waitFor();
  // пустая рамка
  await card.locator('.reel-frame.empty').waitFor();
  assert.match(await card.locator('.reel-frame').innerText(),/Сделать Reels/);
  await page.waitForTimeout(400);
  assert.equal(await card.locator('.reel-frame').evaluate(e=>getComputedStyle(e).borderTopStyle),'dashed');
  // обложка и рамка в одном ряду
  await card.locator('.pick-cover img').waitFor();
  const box=async s=>{for(let i=0;i<30;i++){const b=await card.locator(s).first().boundingBox().catch(()=>null);if(b)return b;await page.waitForTimeout(100);}return null;};
  let c=await box('.pick-cover img'),f=await box('.reel-frame');
  assert.ok(Math.abs(c.y-f.y)<2&&f.x>c.x+c.width&&Math.abs(f.height-c.height)<3,'рамка не в одном ряду с обложкой '+JSON.stringify([c,f]));
  assert.ok(Math.abs(f.width/f.height-9/16)<0.02);
  // «Сделать Reels» → «Пишу сценарий…»
  await card.locator('[data-reel-make]').click();
  await card.locator('.reel-frame.busy',{hasText:'Пишу сценарий…'}).waitFor();
  assert.ok(calls.some(x=>x.startsWith('POST make')));
  // готово: опрос раз в 4 с подхватывает черновик с превью и ▶
  R.built(R.get('pick','pk1'));
  await card.locator('.reel-frame.ready .reel-play').waitFor({timeout:9000});
  await card.locator('.reel-frame.ready img').waitFor();
  assert.match(await card.locator('.reel-caption').innerText(),/Reels · 32 с · черновой голос/);
  assert.ok(calls.includes('GET poster'));
  // «Озвучить чисто»: без голоса недоступна, с подсказкой
  {const neuralBtn=card.locator('[data-reel-neural]');
   await neuralBtn.waitFor();
   assert.equal(await neuralBtn.isDisabled(),true);
   assert.match(await card.locator('.reel-hint').innerText(),/Служба голоса Silero не отвечает/);
   // «Настройки»: Silero по умолчанию (xenia), затем ElevenLabs: ключ, образцы, выбор
   await page.locator('[data-view="settings"]').click();
   await page.locator('#reel-voice').waitFor();
   assert.equal(await page.locator('#reel-engine-silero').isChecked(),true);
   assert.match(await page.locator('#reel-silero-status').innerText(),/Служба голоса Silero не отвечает/);
   assert.equal(await page.locator('#reel-silero-list [data-voice-choose]').count(),5);
   assert.match(await page.locator('#reel-silero-list .reel-voice-item',{hasText:'Айдар (муж.)'}).innerText(),/выбран/);
   assert.match(await page.locator('#reel-silero-list').innerText(),/Ксения-2 \/ xenia \(жен\.\)/);
   await page.locator('#reel-engine-eleven').check();
   await page.locator('#reel-voice-key').waitFor({state:'visible'});
   assert.match(await page.locator('#reel-voice-status').innerText(),/Ключа нет/);
   assert.equal(await page.locator('#reel-voice-key').getAttribute('type'),'password');
   assert.equal(await page.locator('#reel-voice-samples').isDisabled(),true);
   await page.locator('#reel-voice-key').fill('sk-fake-key');
   await page.locator('#reel-voice-save').click();
   await page.locator('#reel-voice-status',{hasText:'Ключ сохранён'}).waitFor();
   assert.equal(await page.locator('#reel-voice-key').inputValue(),'');
   await page.locator('#reel-voice-samples').click();
   await page.locator('#reel-voice-list [data-voice-play]').first().waitFor({timeout:9000});
   assert.equal(await page.locator('#reel-voice-list [data-voice-play]').count(),4);
   assert.equal(V.fetched.length,0,'образцы не должны грузиться заранее');
   assert.equal(await page.locator('#reel-voice-list audio').count(),0);
   await page.locator('[data-voice-play="v3"]').click();
   await page.locator('#reel-voice-list audio').waitFor({timeout:9000});
   assert.deepEqual(V.fetched,['v3']);
   assert.match(await page.locator('#reel-voice-list audio').getAttribute('src'),/^blob:/);
   assert.match(await page.locator('#reel-voice-current').innerText(),/Голос не выбран/);
   await page.locator('[data-voice-choose="v2"]').click();
   await page.locator('#reel-voice-current',{hasText:'Выбран голос: Голос 2'}).waitFor();
   assert.ok(V.calls.some(x=>x.startsWith('POST choose')&&x.includes('v2')&&x.includes('elevenlabs')));
   assert.ok(!JSON.stringify(V.calls).includes('sk-fake-key')||V.calls.some(x=>x.startsWith('POST key')),'ключ ушёл не туда');
   await page.locator('[data-view="picks"]').click();
   const again=page.locator('[data-pick-card="pk1"]');await again.locator('.reel-frame.ready').waitFor();
   await again.locator('[data-reel-neural]:not([disabled])').waitFor({timeout:9000});
   assert.equal(await again.locator('.reel-hint').count(),0);
   await again.locator('[data-reel-neural]').click();
   await again.locator('.reel-frame.busy',{hasText:'Собираю ролик…'}).waitFor();
   assert.ok(calls.some(x=>x.startsWith('POST render {"voice":"neural"}')),'не ушла чистовая сборка: '+calls.join('|'));
   const nr=R.get('pick','pk1');R.built(nr);nr.built.voice='neural';nr.status='final';
   await again.locator('.reel-frame.ready img').waitFor({timeout:9000});
   assert.match(await again.locator('.reel-caption').innerText(),/Reels · 32 с · чистовой голос/);
   assert.equal(await again.locator('[data-reel-neural]').count(),0);
   // «Пересобрать» чистовым голосом: подтверждение в окне страницы, «Отмена» ничего не запускает
   const nb=calls.length;
   await again.locator('[data-reel-render]').click();
   await page.locator('#modal[open]',{hasText:'Озвучка расходует кредиты ElevenLabs. Продолжить?'}).waitFor();
   await page.locator('#cancel-modal',{hasText:'Отмена'}).click();
   await page.waitForTimeout(300);
   assert.ok(!calls.slice(nb).some(x=>x.startsWith('POST render')),'пересборка без подтверждения');
   await again.locator('[data-reel-render]').click();
   await page.locator('#submit-modal',{hasText:'Продолжить'}).click();
   for(let i=0;i<30&&!calls.slice(nb).some(x=>x.startsWith('POST render'));i++)await page.waitForTimeout(100);
   assert.ok(calls.slice(nb).some(x=>x.startsWith('POST render {"voice":"neural"}')),'после подтверждения нет сборки: '+calls.slice(nb).join('|'));
   R.built(nr);nr.built.voice='neural';nr.status='final';
   await again.locator('.reel-frame.ready img').waitFor({timeout:9000});
   // Apple: без установленных голосов — подсказка про Yuri; со списком — выбор, кнопка «Озвучить чисто» готова
   await page.locator('[data-view="settings"]').click();
   await page.locator('#reel-engine-apple').check();
   assert.match(await page.locator('#reel-apple-hint').innerText(),/Голос Yuri бесплатный: Системные настройки/);
   V.state.apple.voices=[{id:'yuri_enhanced',name:'Yuri (Enhanced)'}];
   await page.locator('[data-view="picks"]').click();await page.locator('[data-view="settings"]').click();
   await page.locator('#reel-engine-apple').check();
   await page.locator('#reel-apple-list [data-voice-choose="yuri_enhanced"]').click();
   await page.locator('#reel-apple-list .reel-voice-item',{hasText:'выбран'}).waitFor();
   assert.ok(V.calls.some(x=>x.startsWith('POST choose')&&x.includes('"engine":"apple"')));
   // скорость: ползунок отправляет значение, подпись «0,9×»
   await page.locator('#reel-speed').evaluate(e=>{e.value='0.9';e.dispatchEvent(new Event('input'));e.dispatchEvent(new Event('change'));});
   await page.locator('#reel-speed-label',{hasText:'0,9×'}).waitFor();
   for(let i=0;i<30&&V.state.speed!==0.9;i++)await page.waitForTimeout(100);
   assert.equal(V.state.speed,0.9);
   await page.locator('#reel-speed-preview').click();
   await page.locator('#reel-speed-audio audio').waitFor({timeout:9000});
   assert.deepEqual(V.fetched.slice(-1),['preview-90']);
   // Silero: служба отвечает, выбран голос baya; вопроса о кредитах нет
   V.state.silero.ok=true;
   await page.locator('[data-view="settings"]').click();
   await page.locator('#reel-engine-silero').check();
   await page.locator('#reel-silero-list [data-voice-play="silero-baya"]').waitFor();
   assert.match(await page.locator('#reel-silero-status').innerText(),/Служба голоса работает/);
   await page.locator('[data-voice-play="silero-baya"]').click();
   await page.locator('#reel-silero-list audio').waitFor({timeout:9000});
   assert.deepEqual(V.fetched.slice(-1),['silero-baya']);
   await page.locator('[data-voice-choose="baya"]').click();
   await page.locator('#reel-silero-list .reel-voice-item',{hasText:'Бая'}).filter({hasText:'выбран'}).waitFor();
   assert.ok(V.calls.some(x=>x.startsWith('POST choose')&&x.includes('"engine":"silero"')&&x.includes('baya')));
   await page.locator('[data-view="picks"]').click();
   const sil=page.locator('[data-pick-card="pk1"]');await sil.locator('.reel-frame.ready').waitFor();
   const sb=calls.length;
   await sil.locator('[data-reel-render]').click();
   for(let i=0;i<30&&!calls.slice(sb).some(x=>x.startsWith('POST render'));i++)await page.waitForTimeout(100);
   assert.equal(await page.locator('#modal[open]').count(),0,'вопрос о кредитах у бесплатного Silero');
   assert.ok(calls.slice(sb).some(x=>x.startsWith('POST render {"voice":"neural"}')),'пересборка Silero не ушла: '+calls.slice(sb).join('|'));
   R.built(nr);nr.built.voice='neural';nr.status='final';
   await sil.locator('.reel-frame.ready img').waitFor({timeout:9000});
   // голос не загрузился: платную сборку без подтверждения не запускаем
   V.fail=true;await page.evaluate(()=>reelVoiceLoad());
   const fb=calls.length;
   await sil.locator('[data-reel-render]').click();
   await page.locator('#modal[open]',{hasText:'Озвучка расходует кредиты'}).waitFor({timeout:9000});
   await page.locator('#cancel-modal',{hasText:'Отмена'}).click();
   await page.waitForTimeout(300);
   assert.ok(!calls.slice(fb).some(x=>x.startsWith('POST render')),'сборка без подтверждения после сбоя загрузки голоса');
   V.fail=false;await page.evaluate(()=>reelVoiceLoad());
   V.state.engine='elevenlabs';V.state.voice={engine:'elevenlabs',voice_id:'v2',name:'Голос 2'};V.state.silero.ok=false;}
  // «Опубликовать Reels…»: Instagram и Facebook отмечены, Telegram нет; статусы и повтор
  {const pr=R.get('pick','pk1');pr.can_publish=true;
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   const pcard=page.locator('[data-pick-card="pk1"]');
   await pcard.locator('[data-reel-pub]',{hasText:'Опубликовать Reels…'}).click({timeout:9000});
   assert.equal(await pcard.locator('[data-reel-target="instagram"]').isChecked(),true);
   assert.equal(await pcard.locator('[data-reel-target="facebook"]').isChecked(),true);
   assert.equal(await pcard.locator('[data-reel-target="telegram"]').isChecked(),false);
   await pcard.locator('[data-reel-target="facebook"]').uncheck();
   await pcard.locator('[data-reel-target="facebook"]').check();
   await pcard.locator('[data-reel-deliver]').click();
   await pcard.locator('.pick-delivery.published',{hasText:'Instagram'}).waitFor({timeout:9000});
   assert.ok(calls.some(x=>x.startsWith('POST deliver {"platforms":["instagram","facebook"]}')),'тело отправки: '+calls.join('|'));
   assert.match(await pcard.locator('.pick-deliveries').innerText(),/✓ Instagram[\s\S]*✕ KK комментарий[\s\S]*✕ Страница Facebook/);
   assert.equal(await pcard.locator('[data-reel-retry]').count(),2);
   await pcard.locator('[data-reel-retry][data-platform="facebook"]').click();
   for(let i=0;i<30&&!pr.retried;i++)await page.waitForTimeout(100);
   assert.deepEqual(pr.retried,{platform:'facebook'});
   pr.can_publish=false;pr.deliveries={};}
  // B12 / B7 / B11: ручная публикация в день поста, сбой отправки, неясный итог
  {const pr=R.get('pick','pk1');pr.can_publish=true;pr.post_today=true;pr.failDeliver=true;
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   const pcard=page.locator('[data-pick-card="pk1"]');
   await pcard.locator('[data-reel-pub]').click({timeout:9000});
   const nd=()=>calls.filter(x=>x.startsWith('POST deliver')).length,d0=nd();
   await pcard.locator('[data-reel-deliver]').click();
   await pcard.locator('.reel-warn',{hasText:'Сегодня по этому посту уже вышел или стоит в плане пост'}).waitFor();
   assert.equal(nd(),d0,'отправка ушла без подтверждения');
   assert.equal(await pcard.locator('[data-reel-deliver]').innerText(),'Всё равно опубликовать');
   // сбой сети/площадки: кнопка снова доступна
   await pcard.locator('[data-reel-deliver]').click();
   await page.locator('#toast',{hasText:'Площадка недоступна'}).waitFor({timeout:9000});
   assert.equal(await pcard.locator('[data-reel-deliver]').isDisabled(),false,'кнопка осталась заблокированной после сбоя');
   pr.failDeliver=false;
   await pcard.locator('[data-reel-deliver]').click();
   await pcard.locator('.pick-delivery.published',{hasText:'Instagram'}).waitFor({timeout:9000});
   assert.equal(nd(),d0+2);
   // без Instagram предупреждения нет
   pr.deliveries={};pr.post_today=true;
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   await pcard.locator('[data-reel-pub]').click({timeout:9000});
   await pcard.locator('[data-reel-target="instagram"]').uncheck();
   await pcard.locator('[data-reel-deliver]').click();
   await pcard.locator('.pick-delivery',{hasText:'Страница Facebook'}).waitFor({timeout:9000});
   assert.equal(await pcard.locator('.reel-warn').count(),0);
   assert.deepEqual(calls.filter(x=>x.startsWith('POST deliver')).pop().slice(0,40),'POST deliver {"platforms":["facebook"]}'.slice(0,40));
   // B11: неясная отправка — «Проверьте на площадке», «Не вышел» и «Вышел»
   pr.can_publish=true;pr.deliveries={instagram:{status:'unknown',error:'Instagram не ответил'}};
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   await pcard.locator('[data-reel-resolve="failed"]').waitFor({timeout:9000});
   assert.match(await pcard.locator('.pick-deliveries').innerText(),/\? Instagram[\s\S]*Проверьте на площадке[\s\S]*Вышел[\s\S]*Не вышел/);
   await pcard.locator('[data-reel-resolve="failed"]').click();
   await page.locator('#modal[open]',{hasText:'Если он всё-таки есть, выйдет дубль'}).waitFor();
   await page.locator('#cancel-modal').click();
   assert.equal(pr.resolved,undefined,'отметка без подтверждения');
   await pcard.locator('[data-reel-resolve="failed"]').click();
   await page.locator('#submit-modal',{hasText:'Да, не вышел'}).click();
   await pcard.locator('.pick-delivery.failed',{hasText:'Instagram'}).waitFor({timeout:9000});
   assert.deepEqual(pr.resolved,{platform:'instagram',outcome:'failed'});
   assert.equal(await pcard.locator('[data-reel-resolve]').count(),0);
   assert.equal(await pcard.locator('[data-reel-retry][data-platform="instagram"]').count(),1);
   pr.deliveries={instagram:{status:'unknown',error:'x'}};
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   await pcard.locator('[data-reel-resolve="published"]').click();
   await page.locator('#modal input[name="url"]').fill('https://www.instagram.com/reel/abc/');
   await page.locator('#submit-modal',{hasText:'Подтвердить'}).click();
   await pcard.locator('.pick-delivery.published',{hasText:'Instagram'}).waitFor({timeout:9000});
   assert.deepEqual(pr.resolved,{platform:'instagram',outcome:'published',url:'https://www.instagram.com/reel/abc/'});
   pr.can_publish=false;pr.post_today=false;pr.deliveries={};
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   await pcard.locator('.reel-plan').waitFor({state:'detached',timeout:9000});}
  // «План»: предложенная дата, постановка, снятие, предупреждение о дне поста
  {const pr=R.get('pick','pk1');pr.can_publish=true;pr.suggest_at='2026-12-16T09:30';
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   const pcard=page.locator('[data-pick-card="pk1"]');
   assert.match(await pcard.locator('.reel-plan').innerText(),/Предложено: 16 декабря, 09:30/);
   await pcard.locator('[data-reel-plan="2026-12-16T09:30"]',{hasText:'Поставить на 16 декабря, 09:30'}).click();
   await pcard.locator('.reel-plan',{hasText:'Запланировано: 16 декабря, 09:30'}).waitFor({timeout:9000});
   assert.ok(calls.some(x=>x.startsWith('POST plan {"at":"2026-12-16T09:30","confirm":false,"platforms":["instagram","facebook"]}')),'тело плана: '+calls.join('|'));
   await pcard.locator('[data-reel-unplan]',{hasText:'Снять с плана'}).click();
   for(let i=0;i<30&&pr.plan_at;i++)await page.waitForTimeout(100);
   assert.equal(pr.plan_at,null);
   // снят с плана, предложения нет: блок плана не пропадает — своя дата и «Поставить»
   await pcard.locator('.reel-plan [data-reel-at]').waitFor({timeout:9000});
   assert.match(await pcard.locator('.reel-plan').innerText(),/Дата публикации/);
   // галочки площадок как в «Опубликовать Reels…»: Telegram можно выбрать
   assert.equal(await pcard.locator('[data-reel-plan-target="instagram"]').isChecked(),true);
   assert.equal(await pcard.locator('[data-reel-plan-target="facebook"]').isChecked(),true);
   assert.equal(await pcard.locator('[data-reel-plan-target="telegram"]').isChecked(),false);
   await pcard.locator('[data-reel-plan-target="facebook"]').uncheck();
   await pcard.locator('[data-reel-plan-target="telegram"]').check();
   await pcard.locator('.reel-plan [data-reel-at]').fill('2026-12-22T18:00');
   await pcard.locator('[data-reel-plan-at]',{hasText:'Поставить'}).click();
   await pcard.locator('.reel-plan',{hasText:'Запланировано: 22 декабря, 18:00'}).waitFor({timeout:9000});
   assert.ok(calls.some(x=>x.startsWith('POST plan {"at":"2026-12-22T18:00","confirm":false,"platforms":["instagram","telegram"]}')),'своя дата: '+calls.join('|'));
   assert.match(await pcard.locator('.reel-plan').innerText(),/Куда: Instagram, Telegram/);
   // «Изменить дату»: поле с текущей датой
   assert.equal(await pcard.locator('.reel-plan [data-reel-at]').count(),0);
   await pcard.locator('[data-reel-replan]',{hasText:'Изменить дату'}).click();
   assert.equal(await pcard.locator('.reel-plan [data-reel-at]').inputValue(),'2026-12-22T18:00');
   assert.equal(await pcard.locator('[data-reel-plan-target="telegram"]').isChecked(),true);
   assert.equal(await pcard.locator('[data-reel-plan-target="facebook"]').isChecked(),false);
   await pcard.locator('.reel-plan [data-reel-at]').fill('2026-12-23T08:00');
   await pcard.locator('[data-reel-plan-at]').click();
   await pcard.locator('.reel-plan',{hasText:'Запланировано: 23 декабря, 08:00'}).waitFor({timeout:9000});
   await pcard.locator('[data-reel-unplan]').click();
   for(let i=0;i<30&&pr.plan_at;i++)await page.waitForTimeout(100);
   assert.equal(pr.plan_at,null);
   pr.sameDay=true;pr.suggest_at='2026-12-17T09:30';
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   await pcard.locator('[data-reel-plan="2026-12-17T09:30"]').click();
   await pcard.locator('.reel-plan.conflict',{hasText:'В этот день уже выходит пост — ролик лучше поставить на другой день'}).waitFor({timeout:9000});
   assert.match(await pcard.locator('.reel-plan.conflict').innerText(),/Поставить на 20 декабря, 09:30[\s\S]*Оставить как есть/);
   await pcard.locator('[data-reel-confirm]',{hasText:'Оставить как есть'}).click();
   await pcard.locator('.reel-plan',{hasText:'Запланировано: 17 декабря, 09:30'}).waitFor({timeout:9000});
   assert.ok(calls.some(x=>x.startsWith('POST plan {"at":"2026-12-17T09:30","confirm":true,"platforms":["instagram","facebook"]}')),'подтверждение: '+calls.join('|'));
   assert.match(await pcard.locator('.reel-plan').innerText(),/В этот день уже выходит пост/);
   pr.status='waiting_date';pr.suggest_at='2026-12-21T09:30';pr.same_day=true;
   await page.locator('[data-view="personal"]').click();await page.locator('[data-view="picks"]').click();
   await pcard.locator('.reel-plan',{hasText:'Ждёт новой даты'}).waitFor({timeout:9000});
   assert.match(await pcard.locator('.reel-plan').innerText(),/Ждёт новой даты[\s\S]*Поставить на 21 декабря, 09:30/);
   pr.status='final';pr.plan_at=null;pr.sameDay=false;pr.same_day=false;pr.suggest_at=null;pr.can_publish=false;}
  // пересборка того же сценария: та же ревизия, новая сборка — превью берётся заново
  {const posters=()=>calls.filter(x=>x==='GET poster').length,was=posters(),rev0=R.get('pick','pk1').revision;
   await card.locator('[data-reel-render]').click();
   await page.locator('#submit-modal',{hasText:'Продолжить'}).click();   // ролик с чистовым голосом: подтверждение
   await card.locator('.reel-frame.busy',{hasText:'Собираю ролик…'}).waitFor();
   R.built(R.get('pick','pk1'));assert.equal(R.get('pick','pk1').revision,rev0);
   await card.locator('.reel-frame.ready img').waitFor({timeout:9000});
   for(let i=0;i<100&&posters()===was;i++)await page.waitForTimeout(100);   // до 10 с: ждём по числу запросов
   assert.equal(posters(),was+1,'превью не загружено заново после пересборки');}
  // плеер
  await card.locator('[data-reel-play]').click();
  const video=page.locator('#modal video');await video.waitFor();
  assert.match(await video.getAttribute('src'),/^blob:/);
  const playerUrl=await video.getAttribute('src');
  assert.match(await page.locator('#cancel-modal').innerText(),/Закрыть/);
  await page.locator('#cancel-modal').click();
  // B6: адрес видео из плеера освобождён; B13: следующее окно снова с «Отмена»
  for(let i=0;i<50&&!(await page.evaluate(u=>window.__revoked.includes(u),playerUrl));i++)await page.waitForTimeout(100);
  assert.ok((await page.evaluate(()=>window.__revoked)).includes(playerUrl),'адрес видео плеера не освобождён');
  await page.evaluate(()=>modal('Проверка','<p>x</p>',null));
  assert.equal((await page.locator('#cancel-modal').innerText()).trim(),'Отмена');
  await page.locator('#cancel-modal').click();
  // устаревший сценарий
  // редактор
  await card.locator('[data-reel-open]').click();
  const editor=page.locator('[data-reel-editor]');await editor.locator('[data-reel-scene]').first().waitFor();
  assert.equal(await editor.evaluate(e=>getComputedStyle(e).gridColumnStart+'/'+getComputedStyle(e).gridColumnEnd),'1/-1');
  assert.equal(await editor.locator('[data-reel-scene]').count(),5);
  assert.equal(await editor.locator('[data-reel-scene="1"] .reel-dur').innerText(),'5,0 с');
  assert.equal(await editor.locator('[data-reel-video]').count(),1);
  await editor.locator('[data-reel-video][src^="blob:"]').waitFor();
  const ed=await editor.boundingBox(),grid=await page.locator('.pick-grid').first().boundingBox();
  assert.ok(ed.width>grid.width-4,'редактор не на всю ширину');
  const left=await editor.locator('.reel-editor-left').boundingBox(),right=await editor.locator('.reel-editor-right').boundingBox();
  assert.ok(left.x<right.x&&right.width>left.width,'плеер слева, сцены справа');
  if(process.env.SHOT)await page.screenshot({path:process.env.SHOT+'-editor.png'});
  // оформление: по умолчанию «Статичный»; выбор уходит на сервер, ролик помечается устаревшим
  assert.equal(await editor.locator('[data-reel-look].on').innerText(),'Статичный');
  assert.deepEqual(await editor.locator('[data-reel-look]').allInnerTexts(),['Статичный','Персонаж','Кинетика']);
  await editor.locator('[data-reel-look="cartoon"]').click();
  await editor.locator('[data-reel-look="cartoon"].on').waitFor();
  assert.ok(calls.some(c=>c.startsWith('POST look {"look":"cartoon"')),'выбор оформления не отправлен');
  await editor.locator('.reel-note').first().waitFor();
  // правка текста сцены
  const scene=editor.locator('[data-reel-scene="1"]');
  await scene.locator('[data-rv]').fill('Новый голос сцены про штраф.');
  await scene.locator('[data-rp="label"]').fill('самый большой штраф');
  // вставка и порядок сцен
  await editor.locator('[data-reel-down="1"]').click();
  assert.equal(await editor.locator('[data-reel-scene="2"] [data-rv]').inputValue(),'Новый голос сцены про штраф.');
  assert.equal(await editor.locator('[data-reel-scene="2"] [data-rp="label"]').inputValue(),'самый большой штраф');
  await editor.locator('[data-reel-up="2"]').click();
  await editor.locator('[data-reel-add]').click();
  assert.equal(await editor.locator('[data-reel-scene]').count(),6);
  await editor.locator('[data-reel-del="4"]').click();
  assert.equal(await editor.locator('[data-reel-scene]').count(),5);
  // расчёт: строки
  await editor.locator('[data-reel-scene="3"] [data-reel-row-add]').click();
  assert.equal(await editor.locator('[data-reel-scene="3"] [data-reel-row]').count(),2);
  await editor.locator('[data-reel-scene="3"] [data-reel-row-del="1"]').click();
  // смена типа
  await editor.locator('[data-reel-type="2"]').selectOption('myth');
  assert.equal(await editor.locator('[data-reel-scene="2"] [data-rp="norm"]').count(),1);
  await editor.locator('[data-reel-scene="2"] [data-rp="myth"]').fill('Газон можно топтать');
  // опрос не перетирает правку: ждём дольше 4 с
  await page.waitForTimeout(4600);
  assert.equal(await editor.locator('[data-reel-scene="2"] [data-rp="myth"]').inputValue(),'Газон можно топтать');
  // сохранить и собрать
  const rev=R.get('pick','pk1').revision;
  await editor.locator('[data-reel-save]').click();
  await editor.locator('fieldset.reel-fields[disabled]').waitFor();
  const saved=R.get('pick','pk1').last;
  assert.equal(saved.revision,rev);
  assert.equal(R.get('pick','pk1').revision,rev+1);
  assert.ok(saved.script.scenes.some(s=>s.voice==='Новый голос сцены про штраф.'&&s.params.label==='самый большой штраф'));
  assert.ok(saved.script.scenes.some(s=>s.type==='myth'&&s.params.myth==='Газон можно топтать'));
  for(let i=0;i<40&&!calls.some(x=>x.startsWith('POST render'));i++)await page.waitForTimeout(100);
  assert.ok(calls.some(x=>x.startsWith('POST render')),'после сохранения не пошла сборка');
  await editor.locator('.pick-busy',{hasText:'Собираю ролик…'}).waitFor();
  assert.match(await editor.locator('[data-reel-scene="1"] .reel-dur').innerText(),/^≈/);
  // ошибки проверки под сценой
  const r1=R.get('pick','pk1');R.built(r1);r1.check=[{scene:1,error:'Число 10 не найдено в тексте поста'},{scene:-1,error:'В подписи нужна строка'}];
  await editor.locator('fieldset.reel-fields:not([disabled])').waitFor({timeout:9000});
  await editor.locator('[data-reel-scene="1"] .reel-check').waitFor();
  assert.match(await editor.locator('[data-reel-scene="1"] .reel-check').innerText(),/^✕ Число 10/);
  assert.match(await editor.locator('.reel-fields > .reel-check').innerText(),/✕ В подписи/);
  // «Пересобрать сцену» с черновым голосом: сохранить и собрать без подтверждения
  r1.check=[];
  {const sb=calls.length;
   await editor.locator('[data-reel-scene="2"] [data-reel-rescene]').click();
   for(let i=0;i<40&&!calls.slice(sb).some(x=>x.startsWith('POST render'));i++)await page.waitForTimeout(100);
   assert.ok(calls.slice(sb).some(x=>x.startsWith('POST script'))&&calls.slice(sb).some(x=>x.startsWith('POST render {"voice":"draft"}')),'«Пересобрать сцену»: '+calls.slice(sb).join('|'));
   assert.equal(await page.locator('#modal[open]').count(),0);
   R.built(r1);
   await editor.locator('fieldset.reel-fields:not([disabled])').waitFor({timeout:9000});}
  await editor.locator('[data-reel-close]').first().click();
  await card.locator('.reel-frame.ready').waitFor();
  // B6: адрес видео закрытого редактора освобождён
  assert.ok((await page.evaluate(()=>window.__revoked.length))>=2);
  // B6: кэш превью и обложек ограничен
  assert.deepEqual(await page.evaluate(()=>{const m=new Map();for(let i=0;i<70;i++)reelCacheSet(m,'k'+i,'blob:x'+i);return [m.size,m.has('k0'),m.has('k69')];}),[50,false,true]);
  {const pk1=R.get('pick','pk1');
   // B2/B3/B4/B5/B8: правки при перерисовках, другой сценарий, 409, соседние карточки, чистовой голос
   picked.push({...picked[0],id:'pk2',title:'Второй пост'});
   const r2=R.get('pick','pk2');r2.status='rendering';r2.busy='reel_render';r2.revision=1;r2.script=SCRIPT();
   await card.locator('[data-reel-open]').click();
   const ed=page.locator('[data-reel-editor]');await ed.locator('[data-reel-scene]').first().waitFor();
   await ed.locator('[data-reel-video][src^="blob:"]').waitFor();
   const other=page.locator('[data-pick-card="pk2"]');
   await other.locator('.reel-frame.busy',{hasText:'Собираю ролик…'}).waitFor({timeout:9000});
   await ed.evaluate(el=>{el.dataset.mark='1';});
   // B1: подсветка — по одному слову в строке, запятая внутри фразы не режет её
   await ed.locator('[data-reel-type="2"]').selectOption('quote');
   await ed.locator('[data-reel-scene="2"] [data-rp="highlight"]').fill('штраф, пеня\nгазон');
   await ed.locator('[data-reel-scene="1"] [data-rv]').fill('Правка при перерисовке');
   await ed.locator('[data-reel-down="3"]').click();await ed.locator('[data-reel-up="4"]').click();
   assert.equal(await ed.locator('[data-reel-scene="2"] [data-rp="highlight"]').inputValue(),'штраф, пеня\nгазон');
   assert.deepEqual(await page.evaluate(()=>{reelCollect();return reelState.edit.script.scenes[2].params.highlight;}),['штраф, пеня','газон']);
   // B2: перерисовка «Подборки» и «Личного» не теряет ввод и плеер
   await page.evaluate(()=>renderPicks());
   await ed.locator('[data-reel-video][src^="blob:"]').waitFor();
   assert.equal(await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-rv]').inputValue(),'Правка при перерисовке');
   await page.evaluate(()=>renderPersonal());
   assert.equal(await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-rv]').inputValue(),'Правка при перерисовке');
   // B5: пока открыт редактор, соседняя карточка сама становится готовой, а редактор не перерисован
   await ed.evaluate(el=>{el.dataset.mark='1';});
   R.built(r2);
   await other.locator('.reel-frame.ready').waitFor({timeout:12000});
   assert.equal(await page.locator('[data-reel-editor]').getAttribute('data-mark'),'1','редактор перерисован опросом соседей');
   assert.equal(await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-rv]').inputValue(),'Правка при перерисовке');
   // B3: другой сценарий поверх несохранённых правок — вопрос в окне страницы, без window.confirm
   await page.evaluate(()=>{window.__open=reelOpen('personal','ps1');});
   await page.locator('#modal[open]',{hasText:'Правки открытого сценария пропадут'}).waitFor();
   await page.locator('#cancel-modal').click();
   await page.evaluate(()=>window.__open);
   assert.equal(await page.evaluate(()=>reelState.edit.id),'pk1');
   assert.equal(await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-rv]').inputValue(),'Правка при перерисовке');
   assert.deepEqual(dialogs,[],'window.confirm/alert вместо окна страницы: '+dialogs);
   // B4: 409 — правки автора на месте, два выбора
   pk1.revision+=1;pk1.script={...pk1.script,caption:'Чужая подпись'};
   await ed.locator('[data-reel-save]').click();
   await page.locator('.reel-conflict',{hasText:'Ролик изменился в другом окне — обновить (ваши правки пропадут) или сохранить поверх?'}).waitFor({timeout:9000});
   assert.equal(await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-rv]').inputValue(),'Правка при перерисовке');
   await page.locator('[data-reel-conflict="refresh"]').click();
   await page.locator('.reel-conflict').waitFor({state:'detached'});
   assert.equal(await page.locator('[data-reel-editor] [data-reel-caption]').inputValue(),'Чужая подпись');
   assert.notEqual(await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-rv]').inputValue(),'Правка при перерисовке');
   await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-rv]').fill('Моя правка поверх');
   pk1.revision+=1;
   await page.locator('[data-reel-save]').click();
   await page.locator('.reel-conflict').waitFor({timeout:9000});
   await page.locator('[data-reel-conflict="force"]').click();
   for(let i=0;i<40&&!(pk1.last&&pk1.last.script.scenes[1].voice==='Моя правка поверх');i++)await page.waitForTimeout(100);
   assert.equal(pk1.last.script.scenes[1].voice,'Моя правка поверх');
   assert.equal(pk1.last.revision,pk1.revision-1);
   for(let i=0;i<40&&!pk1.busy;i++)await page.waitForTimeout(100);
   R.built(pk1);
   await page.locator('fieldset.reel-fields:not([disabled])').waitFor({timeout:9000});
   // B8: чистовой голос — вопрос о кредитах только после успешного сохранения без ошибок проверки
   pk1.built.voice='neural';pk1.status='final';await page.evaluate(()=>reelReload());
   {const sb=calls.length,count=x=>calls.slice(sb).filter(c=>c.startsWith(x)).length;
    pk1.check=[{scene:1,error:'Числа нет в посте'}];
    await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-reel-rescene]').click();
    await page.locator('[data-reel-scene="1"] .reel-check').waitFor({timeout:9000});
    assert.equal(await page.locator('#modal[open]').count(),0,'вопрос о кредитах при ошибках проверки');
    assert.equal(count('POST render'),0);
    pk1.check=[];
    await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-reel-rescene]').click();
    await page.locator('#modal[open]',{hasText:'Озвучка расходует кредиты ElevenLabs'}).waitFor({timeout:9000});
    assert.ok(count('POST script')>=2,'сценарий не сохранён до вопроса');
    await page.locator('#cancel-modal',{hasText:'Отмена'}).click();
    await page.locator('fieldset.reel-fields:not([disabled])').waitFor({timeout:9000});
    assert.equal(count('POST render'),0,'сборка после отказа');
    await page.locator('[data-reel-editor] [data-reel-scene="1"] [data-reel-rescene]').click();
    await page.locator('#submit-modal',{hasText:'Продолжить'}).click();
    for(let i=0;i<40&&count('POST render {"voice":"neural"}')===0;i++)await page.waitForTimeout(100);
    assert.equal(count('POST render {"voice":"neural"}'),1);
    pk1.built.voice='neural';R.built(pk1);pk1.built.voice='neural';pk1.status='final';}
   await page.locator('fieldset.reel-fields:not([disabled])').waitFor({timeout:9000});
   await page.locator('[data-reel-editor] [data-reel-close]').first().click();
   await card.locator('.reel-frame.ready').waitFor();
   picked.splice(1,1);
   pk1.built.voice='draft';pk1.status='draft';}
  let ok=false;for(let i=0;i<30&&!ok;i++){ok=await card.locator('.reel-frame.ready img').evaluate(i=>i.complete&&i.naturalWidth>0).catch(()=>false);if(!ok)await page.waitForTimeout(100);}
  assert.ok(ok,'превью не загрузилось');
  // 340 px: обложка и рамка в одном ряду, без горизонтальной прокрутки
  await page.setViewportSize({width:340+250,height:900});
  await page.evaluate(()=>{document.querySelector('.pick-grid').style.gridTemplateColumns='340px';});
  const cw=await card.boundingBox();assert.ok(cw.width<=342,'карточка шире 340: '+cw.width);
  c=await box('.pick-cover img');f=await box('.reel-frame');
  assert.ok(Math.abs(c.y-f.y)<2&&f.x>c.x+c.width&&f.x+f.width<=cw.x+cw.width,'на 340 px обложка и рамка не в одном ряду');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth),'горизонтальная прокрутка');
  if(process.env.SHOT){await page.setViewportSize({width:1512,height:982});await page.evaluate(()=>{document.querySelector('.pick-grid').style.gridTemplateColumns='';});await card.screenshot({path:process.env.SHOT+'-card.png'});}
  // «Личное»
  await page.setViewportSize({width:1512,height:982});
  await page.locator('[data-view="personal"]').click();
  const pc=page.locator('[data-personal-card="ps1"]');await pc.waitFor();
  await pc.locator('.reel-frame.empty').waitFor();
  await pc.locator('[data-reel-make]').click();
  await pc.locator('.reel-frame.busy',{hasText:'Пишу сценарий…'}).waitFor();
  R.built(R.get('personal','ps1'));
  await pc.locator('.reel-frame.ready img').waitFor({timeout:9000});
  assert.match(await pc.locator('.reel-caption').innerText(),/Reels · 32 с/);
  await pc.locator('[data-reel-open]').click();
  await page.locator('[data-reel-editor] [data-reel-scene]').first().waitFor();
  // B2: перерисовка «Личного» при открытом редакторе не теряет ввод и плеер
  await page.locator('[data-reel-editor] [data-reel-video][src^="blob:"]').waitFor();
  await page.locator('[data-reel-editor] [data-reel-scene="0"] [data-rs]').fill('Личная правка');
  await page.evaluate(()=>renderPersonal());
  await page.locator('[data-reel-editor] [data-reel-video][src^="blob:"]').waitFor();
  assert.equal(await page.locator('[data-reel-editor] [data-reel-scene="0"] [data-rs]').inputValue(),'Личная правка');
  await page.locator('[data-reel-editor] [data-reel-close]').first().click();
  await page.locator('#modal[open]',{hasText:'Правки сценария пропадут'}).waitFor();
  await page.locator('#submit-modal',{hasText:'Закрыть'}).click();
  await pc.locator('.reel-frame.ready').waitFor({timeout:9000});
  // состояние ошибки
  const pr=R.get('personal','ps1');pr.built=null;pr.status='failed';pr.error='Ролик не собрался';
  await page.locator('[data-view="picks"]').click();await page.locator('[data-view="personal"]').click();
  await pc.locator('.reel-frame.failed').waitFor();
  assert.match(await pc.locator('.reel-frame.failed').innerText(),/Ролик не собрался[\s\S]*Повторить/);
  // повтор при ошибке: со сценарием — сборка, без сценария — новый сценарий
  const before=calls.length;
  await pc.locator('.reel-frame.failed [data-reel-render]').click();
  for(let i=0;i<30&&!calls.slice(before).some(x=>x.startsWith('POST render'));i++)await page.waitForTimeout(100);
  assert.ok(calls.slice(before).some(x=>x.startsWith('POST render')),'повтор со сценарием должен собирать, а не писать заново');
  assert.ok(!calls.slice(before).some(x=>x.startsWith('POST make')));
  pr.status='failed';pr.busy=null;pr.script=null;pr.error='Сценарий не получился';
  await page.locator('[data-view="picks"]').click();await page.locator('[data-view="personal"]').click();
  await pc.locator('.reel-frame.failed [data-reel-make]').click();
  for(let i=0;i<30&&!calls.slice(before).some(x=>x.startsWith('POST make'));i++)await page.waitForTimeout(100);
  assert.ok(calls.slice(before).some(x=>x.startsWith('POST make')));
  // сценарий не прошёл проверку и со второй попытки: он у автора, ошибки под сценами, собрать нельзя
  pr.status='script';pr.busy=null;pr.built=null;pr.error=null;pr.script=SCRIPT();pr.check=[{scene:1,error:'Числа нет в посте: 999'}];
  await page.locator('[data-view="picks"]').click();await page.locator('[data-view="personal"]').click();
  await pc.locator('.reel-frame',{hasText:'Сценарий не прошёл проверку'}).waitFor({timeout:9000});
  assert.equal(await pc.locator('.reel-frame [data-reel-render]').count(),0);
  await pc.locator('.reel-frame [data-reel-open]',{hasText:'Исправить'}).click();
  await page.locator('[data-reel-editor] [data-reel-scene="1"] .reel-check',{hasText:'Числа нет в посте: 999'}).waitFor({timeout:9000});
  await page.locator('[data-reel-editor] [data-reel-close]').first().click();
  pr.check=[];
  // «Библиотека»: материал подборки показывает рамку ролика, обычный материал — нет
  {const base={revision:1,category:'life',body:'<p>Текст поста про газон.</p>',kk_body:'',en_body:'',angle:'',sources:[],claims:[],notes:'',status:'draft',report:null,approved_revision:null,review_base:null,created_at:'2026-12-13T10:00:00+00:00',updated_at:'2026-12-13T10:00:00+00:00',review_note:'',origin_url:null,created_by:null,title_original:null,title_ru:null,translation_status:null,decision_items:[],project:false};
   const mats={pk1:{...base,id:'pk1',title:'Штраф за газон',pick:{langs:['ru'],run:1}},mp1:{...base,id:'mp1',title:'Обычный материал'}};
   const lr=R.get('pick','pk1');lr.status='empty';lr.busy=null;lr.built=null;lr.script=null;lr.error=null;lr.revision=0;
   await context.route(u=>/\/api\/materials(\/[^/]+)?(\?.*)?$/.test(u.pathname),route=>{
    const req=route.request(),id=new URL(req.url()).pathname.split('/')[3];
    if(req.method()!=='GET')return route.continue();
    if(!id)return json(route,Object.values(mats));
    return json(route,mats[id].pick?{...mats[id],reel:R.list('pick','pk1')}:mats[id]);
   });
   await context.route('**/api/materials/*/draft',route=>json(route,{error:'нет'},404));
   await page.reload();await page.locator('#new-button').waitFor();
   await page.locator('[data-view="library"]').click();
   await page.locator('[data-open="pk1"]').click();
   const lib=page.locator('#library-reel');
   await lib.locator('.reel-frame.empty').waitFor({timeout:9000});
   assert.match(await lib.locator('.reel-frame').innerText(),/Сделать Reels/);
   await lib.locator('img[data-lib-zoom]').waitFor({timeout:9000});
   assert.ok((await lib.locator('img[data-lib-zoom]').getAttribute('src')).startsWith('data:image/png'),'нет обложки в библиотеке');
   assert.ok(await lib.locator('.reel-frame').count()===1,'рамка пропала после загрузки обложки');
   // B10: перерисовка документа не пересобирает рамку; опрос не сбрасывается и останавливается вне «Библиотеки»
   await lib.locator('.reel-frame').evaluate(el=>{el.dataset.keep='1';});
   await page.evaluate(()=>renderDocument());
   assert.equal(await lib.locator('.reel-frame').getAttribute('data-keep'),'1','рамка пересобрана без причины');
   assert.deepEqual(await page.evaluate(()=>{const m=state.current,was=m.reel;m.reel={...was,status:'rendering'};reelLibPoll();const a=reelState.libTimer;reelLibPoll();const same=a!==null&&a===reelState.libTimer;state.view='picks';reelLibPoll();const stopped=reelState.libTimer===null;state.view='library';m.reel=was;return [same,stopped];}),[true,true]);
   const lbefore=calls.length;
   await lib.locator('[data-reel-make]').click();
   for(let i=0;i<30&&!calls.slice(lbefore).some(x=>x.startsWith('POST make'));i++)await page.waitForTimeout(100);
   assert.ok(calls.slice(lbefore).some(x=>x.startsWith('POST make')),'«Сделать Reels» в библиотеке не запустил задание');
   await lib.locator('.reel-frame.busy',{hasText:'Пишу сценарий…'}).waitFor({timeout:9000});
   R.built(lr);
   await lib.locator('.reel-frame.ready img').waitFor({timeout:12000});
   // редактор сценария на всю ширину внутри документа
   await lib.locator('[data-reel-open]').click();
   await lib.locator('[data-reel-editor] [data-reel-scene]').first().waitFor({timeout:9000});
   const ew=await lib.locator('[data-reel-editor]').evaluate(el=>el.getBoundingClientRect().width),dw=await page.locator('.editor-main').evaluate(el=>el.getBoundingClientRect().width);
   assert.ok(ew>dw*0.8,'редактор не на всю ширину: '+ew+' из '+dw);
   await page.locator('#body-editor [contenteditable="true"]').first().click();
   await page.keyboard.type('Дописка');
   assert.ok((await page.locator('#body-editor').innerText()).includes('Дописка'),'текст библиотеки не печатается рядом с редактором ролика');
   assert.equal(await lib.locator('[data-reel-editor]').count(),1);
   await lib.locator('[data-reel-editor] [data-reel-close]').first().click();
   await lib.locator('.reel-frame.ready').waitFor({timeout:9000});
   // B2: переход к другому материалу с несохранённым сценарием — вопрос в окне страницы
   await lib.locator('[data-reel-open]').click();
   await lib.locator('[data-reel-editor] [data-reel-scene="0"] [data-rs]').waitFor({timeout:9000});
   await lib.locator('[data-reel-editor] [data-reel-scene="0"] [data-rs]').fill('Правка заголовка');
   await page.locator('[data-open="mp1"]').click();
   await page.locator('#modal[open]',{hasText:'Правки сценария ролика пропадут'}).waitFor();
   await page.locator('#cancel-modal').click();
   assert.equal(await lib.locator('[data-reel-editor] [data-reel-scene="0"] [data-rs]').inputValue(),'Правка заголовка');
   await page.locator('[data-open="mp1"]').click();
   await page.locator('#submit-modal',{hasText:'Перейти'}).click();
   for(let i=0;i<50&&await page.evaluate(()=>!!reelState.edit);i++)await page.waitForTimeout(100);
   assert.equal(await page.evaluate(()=>reelState.edit),null,'редактор не закрыт при переходе');
   // обычный материал — без рамки
   await page.locator('[data-open="mp1"]').click();
   await page.locator('#title-input').waitFor();
   for(let i=0;i<50&&(await page.locator('#title-input').inputValue())!=='Обычный материал';i++)await page.waitForTimeout(100);
   assert.equal(await page.locator('#title-input').inputValue(),'Обычный материал');
   assert.equal(await page.locator('#document .reel-frame').count(),0);
   assert.equal(await page.locator('#library-reel').innerText(),'');}
  // согласие расписания включает модель роликов (роль «reels»), подготовка материала — нет
  {const cfg={roles:{prepare:'loc',reels:'cl'},providers:[{id:'loc',kind:'local',name:'Л',base_url:'http://127.0.0.1'},{id:'cl',kind:'cloud',revision:'r1',name:'Облако',base_url:'https://api.example.com'}],model:{}};
   assert.deepEqual(await page.evaluate(c=>cloudTargets(c,'schedule').map(t=>t.id+':'+t.revision),cfg),['cl:r1']);
   assert.deepEqual(await page.evaluate(c=>cloudTargets(c).map(t=>t.id),cfg),[]);}
  assert.deepEqual(errors,[]);
  console.log('browser-reels: OK');
 }finally{await browser.close();await fx.stop();}
})().catch(e=>{console.error(e);process.exitCode=1;});
