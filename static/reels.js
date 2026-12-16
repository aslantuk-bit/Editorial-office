'use strict';
// Reels в карточках «Подборки» и «Личного»: рамка 9:16 рядом с обложкой, плеер, редактор сценария.
const reelState={conflict:null,picker:null,planOn:{},pub:null,voiceReady:false,voiceEngine:null,voiceDown:false,edit:null,posters:new Map(),libCovers:new Map(),libCoverBusy:new Set(),videos:new Map(),latest:{},timer:null,bound:false,libTimer:null,libTimerId:null,othersTimer:null};
const reelTypes={hook:'Зацепка',number:'Число',quote:'Цитата нормы',compare:'Сравнение RU и KK',myth:'Миф и норма',calc:'Расчёт',outro:'Вывод'};
const reelFields={
  number:[['value','Число'],['label','Подпись под числом']],
  quote:[['text','Цитата','area'],['highlight','Слова для подсветки (по одному в строке)','list'],['ref','Ссылка на статью']],
  compare:[['ru','Норма по-русски','area'],['kk','Норма по-казахски','area'],['highlight_ru','Подсветить в русском (по одному в строке)','list'],['highlight_kk','Подсветить в казахском (по одному в строке)','list'],['ref','Ссылка на статью']],
  myth:[['myth','Говорят'],['norm','В кодексе','area']]
};
const reelCols=[['label','Строка'],['a','Первое'],['op','Знак'],['b','Второе'],['result','Итог']];
function reelKey(kind,id){return kind+':'+id;}
function reelAttr(kind,id){return ' data-reel-kind="'+esc(kind)+'" data-reel-id="'+esc(id)+'"';}
function reelBusy(r){return !!r&&(!!r.busy||['scripting','rendering'].includes(r.status));}
function reelBusyText(r){return r.busy==='reel_deliver'?'Публикую ролик…':r.busy==='reel_render'||r.status==='rendering'?'Собираю ролик…':'Пишу сценарий…';}
function reelEditing(kind,id){return !!reelState.edit&&reelState.edit.kind===kind&&reelState.edit.id===id;}
function reelStamp(kind,id,r,name){return kind+'|'+id+'|'+name+'|'+(r.built?.at||r.revision);}
// Кэш превью и обложек ограничен: самые давно использованные вытесняются (blob-адреса освобождаются).
const reelCacheMax=50;
function reelCacheSet(map,key,value){
  map.delete(key);map.set(key,value);
  while(map.size>reelCacheMax){
    const [old,url]=map.entries().next().value;map.delete(old);
    if(typeof url==='string'&&url.startsWith('blob:'))URL.revokeObjectURL(url);
    for(const k of Object.keys(reelState.latest))if(reelState.latest[k]===old)delete reelState.latest[k];
  }
}
function reelPosterSrc(kind,id,r){
  if(!r?.built?.poster)return '';
  const key=reelStamp(kind,id,r,r.built.poster),url=reelState.posters.get(key);
  if(url){reelState.posters.delete(key);reelState.posters.set(key,url);}
  return url||'';
}
function reelCaption(r){
  const b=r.built,sec=b?.duration?Math.round(b.duration)+' с':'';
  return 'Reels'+(sec?' · '+sec:'')+(b?.voice==='draft'?' · черновой голос':b?.voice==='neural'?' · чистовой голос':'');
}
const reelNames={telegram:'Telegram',facebook:'Страница Facebook',instagram:'Instagram'};
const reelDefaultOn={instagram:true,facebook:true,telegram:false};
function reelTargets(kind){
  const d=kind==='pick'?(typeof pickState!=='undefined'?pickState.data:null):(typeof personalState!=='undefined'?personalState.data:null);
  return (d?.targets||[]).filter(t=>reelNames[t.platform]);
}
function reelDeliveries(kind,id,r){
  const list=Object.entries(r.deliveries||{}),busy=r.busy==='reel_deliver';
  if(!list.length)return '';
  const marks={published:'✓',failed:'✕',unknown:'?',skipped:'—'};
  return '<div class="pick-deliveries">'+list.map(([k,d])=>'<span class="pick-delivery '+esc(d.status)+'" title="'+esc(d.error||(d.note?d.note+(d.at?' · '+d.at:''):'')||d.account||'')+'">'+(marks[d.status]||'')+' '+esc(reelNames[k]||k)+'</span>'+(typeof kkCommentMark==='function'?kkCommentMark(d):'')
    +((d.status==='failed'||d.comment?.status==='failed')&&!busy?' <button type="button" class="text-button" data-reel-retry="1" data-platform="'+esc(k)+'"'+reelAttr(kind,id)+'>повторить</button>':'')
    +(d.status==='unknown'&&!busy?' <span class="reel-note reel-unknown">Проверьте на площадке</span> <button type="button" class="text-button" data-reel-resolve="published" data-platform="'+esc(k)+'"'+reelAttr(kind,id)+'>Вышел</button> <button type="button" class="text-button" data-reel-resolve="failed" data-platform="'+esc(k)+'"'+reelAttr(kind,id)+'>Не вышел</button>':'')).join(' ')+'</div>';
}
function reelPubPanel(kind,id,r){
  if(!reelState.pub||reelState.pub.kind!==kind||reelState.pub.id!==id)return '';
  const targets=reelTargets(kind);
  if(!targets.length)return '<div class="personal-panel">Площадки не подключены: «Настройки» → «Расписание и площадки».</div>';
  const done=r.deliveries||{},on=reelState.pub.checked;
  const boxes=targets.map(t=>{const d=done[t.platform]?.status,sent=d==='published'||d==='unknown';
    const checked=!sent&&(t.platform in on?on[t.platform]:reelDefaultOn[t.platform]);
    return '<label class="check-label"><input type="checkbox" data-reel-target="'+esc(t.platform)+'"'+(sent?' disabled':'')+(checked?' checked':'')+'> '+esc(reelNames[t.platform])+' · '+esc(t.name||'')+(sent?' (уже отправлен)':'')+'</label>';}).join('');
  const warn=reelState.pub.warn?'<div class="reel-note reel-warn">'+reelSameDayNow+'</div>':'';
  return '<div class="personal-panel"><strong>Опубликовать Reels</strong>'+boxes+warn
    +'<div class="pick-actions"><button type="button" class="primary" data-reel-deliver="1"'+(reelState.pub.warn?' data-reel-confirm="1"':'')+reelAttr(kind,id)+'>'+(reelState.pub.warn?'Всё равно опубликовать':'Опубликовать')+'</button><button type="button" data-reel-pub-close="1">Отмена</button></div>'
    +'<div class="field-help">Подпись со строкой об ИИ, на Instagram и Facebook казахский перевод подписи идёт первым комментарием. Повторно на ту же площадку ролик не отправляется.</div></div>';
}
function reelPubButton(kind,id,r){
  if(!r.can_publish||reelBusy(r))return '';
  const left=reelTargets(kind).some(t=>!['published','unknown'].includes((r.deliveries||{})[t.platform]?.status));
  return reelTargets(kind).length&&!left?'':'<button type="button" data-reel-pub="1"'+reelAttr(kind,id)+'>Опубликовать Reels…</button>';
}
const reelMonths=['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'];
function reelWhen(at){return Number(at.slice(8,10))+' '+reelMonths[Number(at.slice(5,7))-1]+', '+at.slice(11,16);}
const reelSameDay='В этот день уже выходит пост — ролик лучше поставить на другой день';
const reelSameDayNow='Сегодня по этому посту уже вышел или стоит в плане пост. Ролик в Instagram лучше выпустить в другой день.';
// Своя дата: поле даты и времени и «Поставить»; тот же путь, что у предложенной даты (с проверкой дня поста).
function reelPicker(kind,id,value){
  const at=reelAttr(kind,id);
  return '<div class="reel-actions reel-pick"><input type="datetime-local" data-reel-at="1" value="'+esc(value||'')+'" aria-label="Дата и время публикации ролика"'+at+'><button type="button" data-reel-plan-at="1"'+at+'>Поставить</button></div>';
}
// Куда уйдёт ролик по плану: те же галочки, что в «Опубликовать Reels…» (Instagram и Facebook отмечены, Telegram нет).
function reelPlanTargets(kind,id,r){
  const targets=reelTargets(kind);if(!targets.length)return '';
  const on=reelState.planOn[reelKey(kind,id)]||{},saved=r.plan_at&&Array.isArray(r.platforms)?r.platforms:null;
  return '<div class="reel-plan-targets">'+targets.map(t=>{
    const checked=t.platform in on?on[t.platform]:saved?saved.includes(t.platform):reelDefaultOn[t.platform];
    return '<label class="check-label"><input type="checkbox" data-reel-plan-target="'+esc(t.platform)+'"'+(checked?' checked':'')+'> '+esc(reelNames[t.platform])+'</label>';}).join('')+'</div>';
}
function reelPlanChosen(kind,id,r){
  // undefined — площадки не подключены или неизвестны (сервер возьмёт подключённые Instagram и Facebook)
  const targets=reelTargets(kind);if(!targets.length)return undefined;
  const on=reelState.planOn[reelKey(kind,id)]||{},saved=r&&r.plan_at&&Array.isArray(r.platforms)?r.platforms:null;
  return targets.map(t=>t.platform).filter(p=>p in on?on[p]:saved?saved.includes(p):reelDefaultOn[p]);
}
function reelPlanBlock(kind,id,r){
  if(reelBusy(r)||r.status==='published')return '';
  const at=reelAttr(kind,id),c=reelState.conflict&&reelState.conflict.kind===kind&&reelState.conflict.id===id?reelState.conflict:null;
  const put=(when,label)=>'<button type="button" class="primary" data-reel-plan="'+esc(when)+'"'+at+'>'+label+' '+esc(reelWhen(when))+'</button>';
  if(c)return '<div class="reel-plan conflict"><div class="reel-note">'+reelSameDay+'</div><div class="reel-actions">'+put(c.suggest,'Поставить на')
    +'<button type="button" data-reel-plan="'+esc(c.at)+'" data-reel-confirm="1"'+at+'>Оставить как есть</button></div></div>';
  const picking=reelState.picker&&reelState.picker.kind===kind&&reelState.picker.id===id;
  if(r.plan_at&&['planned','waiting_date'].includes(r.status)){
    const head=r.status==='waiting_date'?'Ждёт новой даты (на '+reelWhen(r.plan_at)+' выходит пост)':'Запланировано: '+reelWhen(r.plan_at);
    const where=Array.isArray(r.platforms)&&r.platforms.length?'<div class="reel-note">Куда: '+r.platforms.map(p=>esc(reelNames[p]||p)).join(', ')+'</div>':'';
    return '<div class="reel-plan"><div class="reel-note">'+esc(head)+'</div>'+where
      +(r.same_day&&r.status==='planned'?'<div class="reel-note">'+reelSameDay+'</div>':'')
      +'<div class="reel-actions">'+(r.status==='waiting_date'&&r.suggest_at?put(r.suggest_at,'Поставить на'):'')+'<button type="button" data-reel-replan="1"'+at+'>Изменить дату</button><button type="button" data-reel-unplan="1"'+at+'>Снять с плана</button></div>'
      +(picking?reelPlanTargets(kind,id,r)+reelPicker(kind,id,r.plan_at):'')+'</div>';
  }
  if(r.can_publish)return '<div class="reel-plan">'+reelPlanTargets(kind,id,r)+(r.suggest_at?'<div class="reel-note">Предложено: '+esc(reelWhen(r.suggest_at))+'</div><div class="reel-actions">'+put(r.suggest_at,'Поставить на')+'</div>':'')
    +'<div class="reel-note">'+(r.suggest_at?'Или своя дата:':'Дата публикации:')+'</div>'+reelPicker(kind,id,r.suggest_at)+'</div>';
  return '';
}
const reelNoVoice='Подключите голос в «Настройках»',reelSileroDown='Служба голоса Silero не отвечает';
function reelNoVoiceText(){return reelState.voiceDown?reelSileroDown:reelNoVoice;}
function reelNeuralButton(r,at){
  if(r.built?.voice!=='draft')return '';
  const ok=reelState.voiceReady;
  return '<button type="button" data-reel-neural="1"'+at+(ok?'':' disabled title="'+esc(reelNoVoiceText())+'"')+'>Озвучить чисто</button>'
    +(ok?'':'<span class="reel-hint">'+esc(reelNoVoiceText())+'</span>');
}
// Чистовой голос готов: Silero — когда служба отвечает; ElevenLabs — когда есть ключ и выбран голос.
function reelVoiceApply(v){
  const eng=v&&(v.engine==='elevenlabs'||v.engine==='apple')?v.engine:'silero';
  reelState.voiceEngine=eng;
  reelState.voiceDown=eng==='silero'&&!(v&&v.silero&&v.silero.ok);
  reelState.voiceReady=eng==='silero'?!reelState.voiceDown:eng==='apple'?!!(v&&v.voice&&v.voice.voice_id&&((v.apple||{}).voices||[]).some(x=>x.id===v.voice.voice_id)):!!(v&&v.key_present&&v.voice);
}
// Вопрос про кредиты — только у платного ElevenLabs; Silero бесплатный.
// Закрыто по умолчанию: пока движок неизвестен (голос не загрузился), платную озвучку без подтверждения не запускаем.
function reelCreditsNeeded(neural){return !!neural&&reelState.voiceEngine!=='silero'&&reelState.voiceEngine!=='apple';}
async function reelVoiceLoad(){
  try{reelVoiceApply(await api('/api/reels/voice'));}
  catch{reelState.voiceReady=false;reelState.voiceDown=false;reelState.voiceEngine=null;}
}
// Сценарий не прошёл проверку (модель не справилась и со второй попытки или правка автора): собрать нельзя.
const reelBadScript='Сценарий не прошёл проверку. Ошибки отмечены в сценарии.';
function reelProblems(r){return (r.check_count||(Array.isArray(r.check)?r.check.length:0))>0;}
function reelSlot(kind,id,r){
  r=r||{status:'empty'};
  const at=reelAttr(kind,id);let frame,info='';
  const built=r.built&&(r.status!=='empty');
  if(reelBusy(r)){
    frame='<div class="reel-frame busy"><span class="pick-spinner"></span><span>'+esc(reelBusyText(r))+'</span></div>';
  }else if(built){
    const src=reelPosterSrc(kind,id,r);
    frame='<button type="button" class="reel-frame ready" data-reel-play="1"'+at+' aria-label="Смотреть ролик">'+(src?'<img src="'+src+'" alt="Первый кадр ролика">':'')+'<span class="reel-play">▶</span></button>';
    info='<div class="reel-caption">'+esc(reelCaption(r))+'</div>'
      +(r.stale?'<div class="reel-note">Сценарий, голос или оформление изменены — пересоберите</div>':'')
      +(reelProblems(r)?'<div class="reel-error">'+reelBadScript+'</div>':'')
      +(r.status==='failed'&&r.error?'<div class="reel-error">'+esc(r.error)+'</div>':'')
      +'<div class="reel-actions"><button type="button" data-reel-open="1"'+at+'>Сценарий</button><button type="button" data-reel-render="1"'+at+'>Пересобрать</button>'+reelNeuralButton(r,at)+reelPubButton(kind,id,r)+'<a class="reel-download" download="reels-'+esc(id)+'.mp4" href="/api/reels/'+esc(kind)+'/'+encodeURIComponent(id)+'/video" data-reel-download="1"'+at+'>Скачать</a></div>'+reelPlanBlock(kind,id,r)+reelPubPanel(kind,id,r)+reelDeliveries(kind,id,r);
  }else if(r.status==='failed'){
    frame='<div class="reel-frame failed"><span class="reel-error" title="'+esc(r.error||'')+'">'+esc(r.error||'Ролик не получился')+'</span><button type="button" class="primary" '+(r.has_script?'data-reel-render="1"':'data-reel-make="1"')+at+'>Повторить</button></div>';
  }else if(r.status==='script'&&reelProblems(r)){
    frame='<div class="reel-frame empty"><span class="reel-error">'+reelBadScript+'</span><button type="button" class="primary" data-reel-open="1"'+at+'>Исправить</button></div>';
    info='<div class="reel-actions"><button type="button" data-reel-open="1"'+at+'>Сценарий</button></div>';
  }else if(r.status==='script'){
    frame='<div class="reel-frame empty"><span>Сценарий готов</span><button type="button" class="primary" data-reel-render="1"'+at+'>Собрать</button></div>';
    info='<div class="reel-actions"><button type="button" data-reel-open="1"'+at+'>Сценарий</button></div>';
  }else{
    frame='<div class="reel-frame empty"><button type="button" class="primary" data-reel-make="1"'+at+'>Сделать Reels</button></div>';
  }
  return '<div class="reel-slot" data-reel-slot="'+esc(reelKey(kind,id))+'">'+frame+(info?'<div class="reel-info">'+info+'</div>':'')+'</div>';
}
function reelPutSlot(kind,id,r){
  document.querySelectorAll('[data-reel-slot="'+CSS.escape(reelKey(kind,id))+'"]').forEach(slot=>{slot.outerHTML=reelSlot(kind,id,r);});
}
async function reelFetchBlob(path){
  const response=await fetch(path,{cache:'no-store',headers:{'X-Editorial-Session':sessionStorage.getItem('editorial_session')||''}});
  if(!response.ok)throw new Error('Не удалось загрузить ролик');
  return response.blob();
}
// Превью берём с заголовком сессии (в <video src> и <img src> его не передать) и держим в памяти.
async function reelLoadPosters(kind,posts){
  const was=reelState.voiceReady;await reelVoiceLoad();
  if(was!==reelState.voiceReady)for(const p of posts||[])if(p.reel?.built)reelPutSlot(kind,p.id,p.reel);
  for(const p of posts||[]){
    const r=p.reel;if(!r?.built?.poster||!r.poster_url)continue;
    const key=reelStamp(kind,p.id,r,r.built.poster);
    if(reelState.posters.has(key))continue;
    try{
      const url=URL.createObjectURL(await reelFetchBlob(r.poster_url));
      const old=reelState.latest[kind+'|'+p.id];if(old&&old!==key){URL.revokeObjectURL(reelState.posters.get(old));reelState.posters.delete(old);}
      reelCacheSet(reelState.posters,key,url);reelState.latest[kind+'|'+p.id]=key;
      reelPutSlot(kind,p.id,r);
    }catch{}
  }
}
async function reelVideoUrl(kind,id,r){
  const key=reelStamp(kind,id,r,r.built?.video||'');
  if(reelState.videos.has(key))return reelState.videos.get(key);
  const url=URL.createObjectURL(await reelFetchBlob('/api/reels/'+kind+'/'+encodeURIComponent(id)+'/video?v='+r.revision));
  for(const [k,u] of [...reelState.videos])if(k.startsWith(kind+'|'+id+'|')){URL.revokeObjectURL(u);reelState.videos.delete(k);}
  reelState.videos.set(key,url);return url;
}
// «Библиотека»: ролик поста подборки внутри открытого материала (state.current.reel).
function reelLibCurrent(kind,id){const m=state.current;return kind==='pick'&&m&&m.pick&&m.id===id?m:null;}
function reelLibMount(){
  const host=document.getElementById('library-reel');if(!host)return;
  const m=state.current;
  if(!m||!m.pick){host.innerHTML='';delete host.dataset.sig;return;}
  if(reelEditing('pick',m.id)){
    if(!host.querySelector('[data-reel-editor]')){delete host.dataset.sig;host.innerHTML=reelEditor('pick',m.id,reelState.edit.view);reelMountVideo();}
    return;
  }
  const src=reelState.libCovers.get(m.id+'|'+m.title);
  // Ничего не поменялось — не перерисовываем (иначе рамка и обложка мигают при каждой перерисовке документа).
  const sig=JSON.stringify([m.id,src||'',reelPosterSrc('pick',m.id,m.reel||{}),reelState.voiceReady,m.reel||null]);
  if(host.dataset.sig===sig&&host.firstElementChild){if(!src)reelLibCover(m);return;}
  host.dataset.sig=sig;
  host.innerHTML='<figure class="pick-cover library-reel" data-lib-cover="'+esc(m.id)+'">'+(src?'<img src="'+esc(src)+'" alt="Обложка поста" data-lib-zoom="1">':'')+reelSlot('pick',m.id,m.reel)+'</figure>';
  reelLoadPosters('pick',[m]);
  if(!src)reelLibCover(m);
}
// Обложка поста для «Библиотеки»: тот же эндпоинт, что у карточек, но без состояния «Подборки».
async function reelLibCover(m){
  const key=m.id+'|'+m.title;
  if(reelState.libCovers.has(key)||reelState.libCoverBusy.has(key))return;
  reelState.libCoverBusy.add(key);
  try{
    const c=await api('/api/picks/'+encodeURIComponent(m.id)+'/cover');
    if(c&&c.image&&c.title===m.title)reelCacheSet(reelState.libCovers,key,c.image);
  }catch{}
  reelState.libCoverBusy.delete(key);
  if(reelState.libCovers.has(key)&&state.current===m&&state.view==='library'&&!reelEditing('pick',m.id))reelLibMount();
}
document.addEventListener('click',ev=>{const z=ev.target.closest('[data-lib-zoom]');if(z)z.closest('.pick-cover').classList.toggle('big');});
function reelLibPoll(){
  const m=state.current;
  if(!m||!m.pick||state.view!=='library'||!reelBusy(m.reel)||reelEditing('pick',m.id)){clearTimeout(reelState.libTimer);reelState.libTimer=null;reelState.libTimerId=null;return;}
  if(reelState.libTimer&&reelState.libTimerId===m.id)return;   // уже ждём: перерисовка документа не сбрасывает отсчёт
  clearTimeout(reelState.libTimer);reelState.libTimerId=m.id;
  reelState.libTimer=setTimeout(()=>{reelState.libTimer=null;reelState.libTimerId=null;reelLibReload(m.id);},4000);
}
async function reelLibReload(id){
  const m=state.current;if(!m||m.id!==id||!m.pick||state.view!=='library')return;
  try{
    const v=await api('/api/reels/pick/'+encodeURIComponent(id));
    v.has_script=!!v.script;v.check_count=(v.check||[]).length;delete v.script;delete v.check;
    if(state.current!==m)return;
    m.reel=v;
  }catch{}
  if(state.current===m&&state.view==='library'&&!reelEditing('pick',id))reelLibMount();
  reelLibPoll();
}
function reelDropVideos(kind,id){
  for(const [k,u] of [...reelState.videos])if(k.startsWith(kind+'|'+id+'|')){URL.revokeObjectURL(u);reelState.videos.delete(k);}
}
// Закрыть редактор без перерисовки: остановить опросы, освободить видео.
function reelCloseEdit(){
  const e=reelState.edit;clearTimeout(reelState.timer);clearTimeout(reelState.othersTimer);reelState.edit=null;
  if(e)reelDropVideos(e.kind,e.id);
}
// «Библиотека»: переход к другому материалу при открытом редакторе ролика — с вопросом, если есть правки.
async function reelLeaveEdit(nextId){
  const e=reelState.edit;if(!e||e.id===nextId)return true;
  reelCollect();
  if(e.dirty&&!await reelConfirm('Несохранённые правки','Правки сценария ролика пропадут. Перейти к другому материалу?','Перейти'))return false;
  if(reelState.edit===e)reelCloseEdit();
  return true;
}
function reelRefresh(){
  reelCollect();
  if(state.view==='library'){const host=document.getElementById('library-reel');if(host&&state.current?.pick)reelLibMount();return;}
  const lib=document.getElementById('library-reel');if(lib)lib.innerHTML='';
  if(state.view==='picks')return renderPicks();
  if(state.view==='personal')return renderPersonal();
}
// --- редактор -----------------------------------------------------------------------------
const reelClone=v=>JSON.parse(JSON.stringify(v));
function reelSeconds(s){const w=(String(s.voice||'').match(/[\p{L}\p{N}_]+/gu)||[]).length;return Math.max(1,Math.round(w/2.3));}
function reelParamField(i,f,params){
  const [key,label,kind]=f,val=params[key],text=Array.isArray(val)?val.join('\n'):(val??'');
  const attrs=' data-rp="'+key+'"'+(kind==='list'?' data-rl="1"':'');
  return '<label class="reel-field">'+esc(label)+(kind==='area'||kind==='list'?'<textarea rows="2"'+attrs+'>'+esc(text)+'</textarea>':'<input'+attrs+' value="'+esc(text)+'">')+'</label>';
}
function reelCalc(params){
  const rows=Array.isArray(params.rows)?params.rows:[];
  return '<div class="reel-rows">'+rows.map((row,j)=>'<div class="reel-row" data-reel-row="'+j+'">'+reelCols.map(([k,l])=>'<input data-rc="'+k+'" placeholder="'+l+'" aria-label="'+l+'" value="'+esc(row[k]??'')+'">').join('')+'<button type="button" class="text-button" data-reel-row-del="'+j+'" aria-label="Убрать строку">✕</button></div>').join('')
    +'<button type="button" class="text-button" data-reel-row-add="1">＋ Строка расчёта</button></div>';
}
function reelScene(s,i,n,errors,real){
  const type=s.type,params=s.params||{};
  const opts=Object.entries(reelTypes).map(([k,l])=>'<option value="'+k+'"'+(k===type?' selected':'')+'>'+l+'</option>').join('');
  const extra=type==='calc'?reelCalc(params):(reelFields[type]||[]).map(f=>reelParamField(i,f,params)).join('');
  return '<section class="reel-scene" data-reel-scene="'+i+'" data-type="'+esc(type)+'">'
    +'<div class="reel-scene-head"><strong>Сцена '+(i+1)+'</strong><select data-reel-type="'+i+'" aria-label="Тип сцены">'+opts+'</select><span class="reel-dur" title="'+(real!=null?'Длительность по озвучке':'Оценка по тексту голоса')+'">'+(real!=null?real.toFixed(1).replace('.',',')+' с':'≈ '+reelSeconds(s)+' с')+'</span>'
    +'<span class="reel-move"><button type="button" data-reel-rescene="'+i+'" title="Сохранить сценарий и собрать ролик заново; озвучивается только изменённое">Пересобрать сцену</button><button type="button" data-reel-up="'+i+'"'+(i?'':' disabled')+' aria-label="Вверх">↑</button><button type="button" data-reel-down="'+i+'"'+(i<n-1?'':' disabled')+' aria-label="Вниз">↓</button><button type="button" class="pick-no" data-reel-del="'+i+'">Удалить</button></span></div>'
    +'<label class="reel-field">Текст на экране<textarea rows="2" data-rs="1">'+esc(s.screen||'')+'</textarea></label>'
    +'<label class="reel-field">Текст голоса<textarea rows="2" data-rv="1">'+esc(s.voice||'')+'</textarea></label>'
    +extra+errors.map(e=>'<div class="reel-check">✕ '+esc(e.error)+'</div>').join('')+'</section>';
}
const reelLooks=[['static','Статичный'],['cartoon','Персонаж'],['kinetic','Кинетика']];
function reelLookPicker(view,disabled){
  const cur=view.look||'static';
  return '<div class="reel-look" role="group" aria-label="Оформление"><span class="reel-look-title">Оформление:</span>'
    +reelLooks.map(([k,l])=>'<button type="button" class="reel-look-btn'+(k===cur?' on':'')+'" data-reel-look="'+k+'" aria-pressed="'+(k===cur)+'"'+(disabled?' disabled':'')+'>'+l+'</button>').join('')+'</div>';
}
function reelEditor(kind,id,r){
  const e=reelState.edit;
  const head='<div class="pick-top"><span class="pick-cat">Сценарий ролика</span><button type="button" class="text-button" data-reel-close="1">Закрыть</button></div>';
  if(!e||!e.script)return '<article class="pick-card editing reel-editor" data-reel-editor="1">'+head+'<div class="pick-status">'+(e?.error?esc(e.error):'Загружаю сценарий…')+'</div></article>';
  const view=e.view||{},busy=reelBusy(view),check=e.check||[],n=e.script.scenes.length;
  const conflict=e.conflict?'<div class="reel-error reel-conflict" role="alert">Ролик изменился в другом окне — обновить (ваши правки пропадут) или сохранить поверх?<div class="reel-actions"><button type="button" data-reel-conflict="refresh">Обновить</button><button type="button" class="primary" data-reel-conflict="force">Сохранить поверх</button></div></div>':'';
  const scenes=e.script.scenes.map((s,i)=>reelScene(s,i,n,check.filter(c=>c.scene===i),!view.stale&&Array.isArray(view.built?.durations)&&view.built.durations.length===n&&typeof view.built.durations[i]==='number'?view.built.durations[i]:null)).join('');
  const capErr=check.filter(c=>c.scene===-1).map(c=>'<div class="reel-check">✕ '+esc(c.error)+'</div>').join('');
  const built=view.built;
  const player=built?'<video class="reel-player" controls playsinline data-reel-video="1"></video><div class="reel-caption">'+esc(reelCaption(view))+'</div>'+(view.stale?'<div class="reel-note">Сценарий, голос или оформление изменены — пересоберите</div>':'')
    :'<div class="reel-frame empty big"><span>'+(busy?esc(reelBusyText(view)):'Ролик ещё не собран')+'</span></div>';
  return '<article class="pick-card editing reel-editor" data-reel-editor="1"'+reelAttr(kind,id)+'>'+head
    +'<div class="reel-editor-grid"><div class="reel-editor-left">'+player+(busy&&built?'<div class="pick-busy">'+esc(reelBusyText(view))+'</div>':'')+(built?'<a class="reel-download" download="reels-'+esc(id)+'.mp4" href="/api/reels/'+esc(kind)+'/'+encodeURIComponent(id)+'/video" data-reel-download="1"'+reelAttr(kind,id)+'>Скачать</a>':'')+'</div>'
    +'<div class="reel-editor-right"><fieldset class="reel-fields"'+(busy||e.saving?' disabled':'')+'>'+scenes
    +'<button type="button" data-reel-add="1">＋ Добавить сцену</button>'
    +'<label class="reel-field">Подпись к ролику<textarea rows="4" data-reel-caption="1">'+esc(e.script.caption||'')+'</textarea></label>'+capErr
    +'</fieldset>'+conflict+(view.error&&!busy?'<div class="reel-error">'+esc(view.error)+'</div>':'')
    +reelLookPicker(view,busy||e.saving||view.status==='published')
    +'<div class="pick-actions"><button type="button" class="primary" data-reel-save="1"'+(busy||e.saving?' disabled':'')+'>'+(e.saving?'Сохраняю…':'Сохранить и собрать')+'</button><button type="button" data-reel-close="1">Закрыть</button></div></div></div></article>';
}
function reelEditorEl(){const all=[...document.querySelectorAll('[data-reel-editor]')];return all.find(el=>el.offsetParent)||all[0]||null;}
function reelCollect(){
  const e=reelState.edit,root=reelEditorEl();
  if(!e||!e.script||!root||!root.querySelector('[data-reel-scene]')&&e.script.scenes.length)return;
  const scenes=[...root.querySelectorAll('[data-reel-scene]')].map(el=>{
    const type=el.dataset.type,params={};
    el.querySelectorAll('[data-rp]').forEach(f=>{params[f.dataset.rp]=f.dataset.rl?f.value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean):f.value;});
    if(type==='calc')params.rows=[...el.querySelectorAll('[data-reel-row]')].map(r=>Object.fromEntries([...r.querySelectorAll('[data-rc]')].map(f=>[f.dataset.rc,f.value])));
    return {type,screen:el.querySelector('[data-rs]').value,voice:el.querySelector('[data-rv]').value,params};
  });
  e.script={...e.script,scenes,caption:root.querySelector('[data-reel-caption]').value};
}
async function reelDraw(){
  const e=reelState.edit,old=reelEditorEl();if(!e||!old)return;
  const holder=document.createElement('div');holder.innerHTML=reelEditor(e.kind,e.id,e.view);
  old.replaceWith(holder.firstElementChild);reelMountVideo();
}
async function reelMountVideo(){
  const e=reelState.edit,v=document.querySelector('[data-reel-video]');
  if(!e||!v||!e.view?.built)return;
  try{const url=await reelVideoUrl(e.kind,e.id,e.view);if(v.isConnected&&reelState.edit===e&&v.getAttribute('src')!==url)v.src=url;}catch{}
}
function reelScrollTo(){reelEditorEl()?.scrollIntoView({behavior:'smooth',block:'start'});}
async function reelOpen(kind,id){
  const cur=reelState.edit;
  if(cur&&cur.kind===kind&&cur.id===id){reelScrollTo();return;}
  if(cur){
    reelCollect();
    if(cur.dirty&&!await reelConfirm('Несохранённые правки','Правки открытого сценария пропадут. Открыть другой сценарий?','Открыть'))return;
    if(reelState.edit!==cur)return;
    reelCloseEdit();
  }
  const e=reelState.edit={kind,id,view:null,script:null,check:[],dirty:false,saving:false,conflict:false};
  await reelRefresh();
  try{await reelReload();}catch(err){e.error=err.message;}
  if(reelState.edit!==e)return;
  await reelDraw();reelMountVideo();reelScrollTo();reelEditPoll();reelOthersPoll();
}
async function reelReload(){
  const e=reelState.edit;
  const v=await api('/api/reels/'+e.kind+'/'+encodeURIComponent(e.id));
  e.view=v;e.check=v.check||[];
  if(!e.dirty)e.script=reelClone(v.script||{scenes:[],caption:''});
}
function reelEditPoll(){
  clearTimeout(reelState.timer);
  const e=reelState.edit;if(!e||!reelBusy(e.view))return;
  reelState.timer=setTimeout(async()=>{
    const cur=reelState.edit;if(cur!==e)return;
    try{await reelReload();}catch{}
    if(reelState.edit!==e)return;
    reelCollect();await reelDraw();
    if(reelBusy(e.view))reelEditPoll();else{e.dirty=false;e.script=reelClone(e.view.script||e.script);await reelDraw();reelMountVideo();reelListsRefresh();}
  },4000);
}
function reelListsRefresh(){
  if(state.view==='library')return state.current?.pick?reelLibReload(state.current.id):undefined;
  if(state.view==='picks')return renderPicks();
  if(state.view==='personal')return renderPersonal();
}
// Подтверждение в окне страницы (не window.confirm): чистовая озвучка тратит кредиты.
const reelCredits='Озвучка расходует кредиты ElevenLabs. Продолжить?';
function reelConfirm(title,text,label='Продолжить'){
  return new Promise(resolve=>{
    let ok=false;
    modal(title,'<p>'+esc(text)+'</p>',async()=>{ok=true;},label);
    $('#cancel-modal').textContent='Отмена';
    $('#modal').addEventListener('close',()=>resolve(ok),{once:true});
  });
}
function reelAsk(text){return reelConfirm('Чистовой голос',text,'Продолжить');}
// Подтверждение неясной отправки: «Вышел» (со ссылкой, если есть) или «Не вышел». Запрос уходит из окна, ошибка видна в нём.
function reelResolveAsk(kind,id,platform,outcome){
  return new Promise(resolve=>{
    let done=false;const name=reelNames[platform]||platform;
    const send=async fd=>{
      const url=fd?String(fd.get('url')||'').trim():'';
      await api('/api/reels/'+kind+'/'+encodeURIComponent(id)+'/resolve','POST',{platform,outcome,...(url?{url}:{})});done=true;
    };
    if(outcome==='published')modal('Ролик вышел','<p>'+esc(name)+': ролик на площадке есть. Ссылка на него (если есть):</p><input name="url" type="url" autocomplete="off" aria-label="Ссылка на ролик" placeholder="https://">',send,'Подтвердить');
    else modal('Ролик не вышел','<p>'+esc(name)+': ролика на площадке нет. После этого его можно отправить повторно. Если он всё-таки есть, выйдет дубль.</p>',send,'Да, не вышел');
    $('#cancel-modal').textContent='Отмена';
    $('#modal').addEventListener('close',()=>resolve(done),{once:true});
  });
}
// askCredits: чистовая озвучка тратит кредиты — спрашиваем только когда сценарий сохранён и ошибок проверки нет.
async function reelSave(voice='draft',askCredits=false){
  const e=reelState.edit;if(!e)return;
  reelCollect();e.saving=true;e.conflict=false;await reelDraw();
  const base='/api/reels/'+e.kind+'/'+encodeURIComponent(e.id),sent=e.view.revision;
  try{
    const v=await api(base+'/script','POST',{revision:sent,script:e.script});
    e.view=v;e.check=v.check||[];e.script=reelClone(v.script);e.dirty=false;
    if(e.check.length){toast('Исправьте отмеченные ошибки в сценарии',true);}
    else if(reelCreditsNeeded(askCredits)&&!await reelAsk(reelCredits)){toast('Сценарий сохранён, ролик не пересобран');}
    else{await api(base+'/render','POST',{voice});await reelReload();toast(voice==='neural'?'Собираю ролик: чистовым голосом озвучиваю только изменённые сцены':'Собираю ролик с черновым голосом');}
  }catch(err){
    e.dirty=true;   // правки автора остаются в редакторе, что бы ни пришло с сервера
    try{await reelReload();}catch{}
    if(err.status===409&&e.view&&e.view.revision!==sent&&!reelBusy(e.view))e.conflict=true;
    else toast(err.message,true);
  }
  if(reelState.edit!==e)return;
  e.saving=false;await reelDraw();reelEditPoll();
}
function reelOthersSig(r){return JSON.stringify([r.status,r.busy,r.revision,r.built?.at,r.plan_at,r.suggest_at,r.deliveries,r.platforms,r.error,r.can_publish,r.stale]);}
// Пока открыт редактор, остальные карточки не перерисовываются целиком, но их состояние «Собираю…/Публикую…» обновляем по одной.
function reelOthersPoll(){
  clearTimeout(reelState.othersTimer);
  if(!reelState.edit)return;
  const e=reelState.edit;
  reelState.othersTimer=setTimeout(async()=>{
    if(reelState.edit!==e)return;
    const view=state.view;
    if(view==='picks'||view==='personal'){
      const kind=view==='picks'?'pick':'personal',all=view==='picks'?pickAll:personalAll;
      try{
        const was=Object.fromEntries(all().map(p=>[p.id,p.reel?reelOthersSig(p.reel):'']));
        const d=await api(view==='picks'?'/api/picks':'/api/personal');
        if(reelState.edit===e&&state.view===view){
          if(view==='picks')pickState.data=d;else personalState.data=d;
          const list=all(d);
          for(const p of list){
            if(!p.reel||reelEditing(kind,p.id))continue;
            if(was[p.id]!==reelOthersSig(p.reel))reelPutSlot(kind,p.id,p.reel);
          }
          reelLoadPosters(kind,list.filter(p=>!reelEditing(kind,p.id)));
        }
      }catch{}
    }
    reelOthersPoll();
  },4000);
}
function reelNewScene(){return {type:'myth',screen:'',voice:'',params:{myth:'',norm:''}};}
async function reelPlay(kind,id,r){
  try{
    const view=r&&r.built?r:await api('/api/reels/'+kind+'/'+encodeURIComponent(id));
    const url=await reelVideoUrl(kind,id,view);
    modal('Ролик Reels','<video class="reel-player big" controls autoplay playsinline src="'+esc(url)+'"></video>',null);
    $('#cancel-modal').textContent='Закрыть';
    $('#modal').addEventListener('close',()=>{const v=document.querySelector('#modal video');if(v){v.pause();v.removeAttribute('src');}if(!reelEditing(kind,id))reelDropVideos(kind,id);},{once:true});
  }catch(err){toast(err.message,true);}
}
async function reelDownload(kind,id,r){
  const url=await reelVideoUrl(kind,id,r);
  const a=document.createElement('a');a.href=url;a.download='reels-'+id+'.mp4';document.body.appendChild(a);a.click();a.remove();
}
function reelOf(kind,id){
  if(reelState.edit&&reelState.edit.kind===kind&&reelState.edit.id===id&&reelState.edit.view)return reelState.edit.view;
  const cur=reelLibCurrent(kind,id);if(cur&&state.view==='library')return cur.reel||null;
  const list=kind==='pick'?(typeof pickAll==='function'?pickAll():[]):(typeof personalAll==='function'?personalAll():[]);
  return list.find(p=>p.id===id)?.reel||null;
}
function reelBind(){
  if(reelState.bound)return;reelState.bound=true;
  document.addEventListener('input',ev=>{if(ev.target.closest('[data-reel-editor]')&&reelState.edit&&!ev.target.matches('select'))reelState.edit.dirty=true;});
  document.addEventListener('change',ev=>{
    const t=ev.target.closest('[data-reel-target]');
    if(t&&reelState.pub)reelState.pub.checked[t.dataset.reelTarget]=t.checked;
    const pt=ev.target.closest('[data-reel-plan-target]'),holder=pt?.closest('[data-reel-slot]');
    if(pt&&holder){const key=holder.dataset.reelSlot;(reelState.planOn[key]=reelState.planOn[key]||{})[pt.dataset.reelPlanTarget]=pt.checked;}
  });
  document.addEventListener('change',async ev=>{
    const sel=ev.target.closest('[data-reel-type]');if(!sel||!reelState.edit)return;
    reelCollect();const i=Number(sel.dataset.reelType);
    reelState.edit.script.scenes[i]={...reelState.edit.script.scenes[i],type:sel.value,params:{}};reelState.edit.dirty=true;await reelDraw();
  });
  document.addEventListener('click',async ev=>{
    const lk=ev.target.closest('[data-reel-look]');
    if(lk&&reelState.edit&&!lk.disabled){
      ev.preventDefault();const e=reelState.edit;
      try{
        reelCollect();
        e.view=await api('/api/reels/'+e.kind+'/'+encodeURIComponent(e.id)+'/look','POST',{look:lk.dataset.reelLook});
        e.check=e.view.check||[];toast('Оформление: '+lk.textContent+(e.view.stale?'. Пересоберите ролик':''));
        await reelDraw();reelListsRefresh&&reelListsRefresh();
      }catch(err){toast(err.message,true);}
      return;
    }
    const b=ev.target.closest('[data-reel-make],[data-reel-render],[data-reel-neural],[data-reel-open],[data-reel-play],[data-reel-download],[data-reel-close],[data-reel-save],[data-reel-rescene],[data-reel-add],[data-reel-up],[data-reel-down],[data-reel-del],[data-reel-row-add],[data-reel-row-del],[data-reel-plan],[data-reel-plan-at],[data-reel-replan],[data-reel-unplan],[data-reel-pub],[data-reel-pub-close],[data-reel-deliver],[data-reel-retry],[data-reel-resolve],[data-reel-conflict]');
    if(!b)return;
    const holder=b.closest('[data-reel-kind]'),kind=b.dataset.reelKind||holder?.dataset.reelKind,id=b.dataset.reelId||holder?.dataset.reelId;
    ev.preventDefault();ev.stopPropagation();
    const e=reelState.edit;
    try{
      if(b.dataset.reelClose){
        reelCollect();
        if(e?.dirty&&!await reelConfirm('Закрыть без сохранения?','Правки сценария пропадут.','Закрыть'))return;
        if(reelState.edit!==e)return;
        reelCloseEdit();await reelListsRefresh();return;
      }
      if(b.dataset.reelConflict){
        if(!e)return;
        if(b.dataset.reelConflict==='refresh'){e.conflict=false;e.dirty=false;e.script=reelClone(e.view.script||{scenes:[],caption:''});e.check=e.view.check||[];await reelDraw();reelMountVideo();return;}
        await reelSave();return;
      }
      if(b.dataset.reelResolve){
        if(await reelResolveAsk(kind,id,b.dataset.platform,b.dataset.reelResolve)){toast(b.dataset.reelResolve==='published'?'Отмечено: ролик вышел':'Отмечено: ролик не вышел, можно повторить');await reelListsRefresh();}
        return;
      }
      if(b.dataset.reelSave){await reelSave();return;}
      if(b.dataset.reelRescene!==undefined){
        const neural=e?.view?.built?.voice==='neural';
        await reelSave(neural?'neural':'draft',neural);return;
      }
      if(b.dataset.reelAdd||b.dataset.reelUp!==undefined||b.dataset.reelDown!==undefined||b.dataset.reelDel!==undefined||b.dataset.reelRowAdd||b.dataset.reelRowDel!==undefined){
        reelCollect();const s=e.script.scenes;
        if(b.dataset.reelAdd)s.splice(Math.max(0,s.length-1),0,reelNewScene());
        else if(b.dataset.reelUp!==undefined){const i=Number(b.dataset.reelUp);[s[i-1],s[i]]=[s[i],s[i-1]];}
        else if(b.dataset.reelDown!==undefined){const i=Number(b.dataset.reelDown);[s[i+1],s[i]]=[s[i],s[i+1]];}
        else if(b.dataset.reelDel!==undefined)s.splice(Number(b.dataset.reelDel),1);
        else{
          const i=Number(b.closest('[data-reel-scene]').dataset.reelScene),rows=(s[i].params.rows=s[i].params.rows||[]);
          if(b.dataset.reelRowAdd)rows.push({label:'',a:'',op:'',b:'',result:''});else rows.splice(Number(b.dataset.reelRowDel),1);
        }
        e.dirty=true;await reelDraw();return;
      }
      if(b.dataset.reelReplan){
        const open=reelState.picker&&reelState.picker.kind===kind&&reelState.picker.id===id;
        reelState.picker=open?null:{kind,id};reelPutSlot(kind,id,reelOf(kind,id));return;
      }
      if(b.dataset.reelPlan||b.dataset.reelPlanAt||b.dataset.reelUnplan){
        const when=b.dataset.reelPlanAt?(b.closest('.reel-pick')?.querySelector('[data-reel-at]')?.value||'').slice(0,16):b.dataset.reelPlan;
        if(b.dataset.reelPlanAt&&!when){toast('Выберите дату и время',true);return;}
        const c=reelState.conflict&&reelState.conflict.kind===kind&&reelState.conflict.id===id?reelState.conflict:null;
        const platforms=c?c.platforms:reelPlanChosen(kind,id,reelOf(kind,id));
        if(!b.dataset.reelUnplan&&platforms&&!platforms.length){toast('Отметьте, куда отправить ролик',true);return;}
        b.disabled=true;
        const got=await api('/api/reels/'+kind+'/'+encodeURIComponent(id)+'/plan','POST',b.dataset.reelUnplan?{at:null}:{at:when,confirm:!!b.dataset.reelConfirm,...(platforms?{platforms}:{})});
        if(got&&got.conflict){reelState.conflict={kind,id,at:when,suggest:got.suggest,platforms};reelPutSlot(kind,id,reelOf(kind,id));return;}
        reelState.conflict=null;reelState.picker=null;delete reelState.planOn[reelKey(kind,id)];toast(b.dataset.reelUnplan?'Ролик снят с плана':'Ролик поставлен в план');await reelListsRefresh();return;
      }
      if(b.dataset.reelPub){reelState.pub={kind,id,checked:{},warn:false};reelPutSlot(kind,id,reelOf(kind,id));return;}
      if(b.dataset.reelPubClose){const was=reelState.pub;reelState.pub=null;if(was)reelPutSlot(was.kind,was.id,reelOf(was.kind,was.id));return;}
      if(b.dataset.reelDeliver){
        const platforms=[...document.querySelectorAll('[data-reel-target]:checked')].map(x=>x.dataset.reelTarget);
        if(!platforms.length){toast('Отметьте, куда отправить ролик',true);return;}
        if(platforms.includes('instagram')&&!b.dataset.reelConfirm&&reelOf(kind,id)?.post_today){reelState.pub.warn=true;reelPutSlot(kind,id,reelOf(kind,id));return;}
        b.disabled=true;
        await api('/api/reels/'+kind+'/'+encodeURIComponent(id)+'/deliver','POST',{platforms});
        reelState.pub=null;toast('Публикую ролик: '+platforms.map(p=>reelNames[p]).join(', '));await reelListsRefresh();return;
      }
      if(b.dataset.reelRetry){
        b.disabled=true;
        await api('/api/reels/'+kind+'/'+encodeURIComponent(id)+'/retry','POST',{platform:b.dataset.platform});
        toast('Повторяю отправку');await reelListsRefresh();return;
      }
      if(b.dataset.reelOpen){await reelOpen(kind,id);return;}
      if(b.dataset.reelPlay){await reelPlay(kind,id,reelOf(kind,id));return;}
      if(b.dataset.reelDownload){const r=reelOf(kind,id);if(r)await reelDownload(kind,id,r);return;}
      if(b.dataset.reelMake||b.dataset.reelRender||b.dataset.reelNeural){
        if(b.dataset.reelRender&&reelCreditsNeeded(reelOf(kind,id)?.built?.voice==='neural')&&!await reelAsk(reelCredits))return;
        b.disabled=true;
        const base='/api/reels/'+kind+'/'+encodeURIComponent(id);
        if(b.dataset.reelMake){await api(base+'/make','POST',{});toast('Пишу сценарий и собираю ролик');}
        else{
          const neural=!!b.dataset.reelNeural||reelOf(kind,id)?.built?.voice==='neural';
          await api(base+'/render','POST',{voice:neural?'neural':'draft'});
          toast(neural?'Озвучиваю ролик чистовым голосом':'Собираю ролик с черновым голосом');
        }
        await reelListsRefresh();
      }
    }catch(err){toast(err.message,true);if(b.disabled)b.disabled=false;}
  },true);
}
reelBind();
// --- «Настройки»: голос для чистовой озвучки ----------------------------------------------
const reelVoiceUi={urls:[],view:null};
const reelSileroNames=['aidar','eugene','baya','kseniya','xenia'];
const reelSileroLabels={aidar:'Айдар (муж.)',eugene:'Евгений (муж.)',baya:'Бая (жен.)',kseniya:'Ксения (жен.)',xenia:'Ксения-2 / xenia (жен.)'};
const reelAppleHint='Голос Yuri бесплатный: Системные настройки → Универсальный доступ → Устной контент → Системный голос → Управлять голосами → Русский → Yuri (Enhanced)';
function reelVoiceBlock(){
  return '<section id="reel-voice" class="operations-link"><h2>Голос для Reels</h2>'
    +'<p class="field-help">Чистовая озвучка: бесплатный голос на этом Mac или платный ElevenLabs.</p>'
    +'<label class="reel-engine"><input type="radio" name="reel-engine" id="reel-engine-silero" value="silero"> Silero на этом Mac (бесплатно)</label>'
    +'<div id="reel-silero"><p id="reel-silero-status" class="field-help"></p><div id="reel-silero-list"></div></div>'
    +'<label class="reel-engine"><input type="radio" name="reel-engine" id="reel-engine-apple" value="apple"> Голоса macOS (бесплатно)</label>'
    +'<div id="reel-apple"><p id="reel-apple-hint" class="field-help"></p><div id="reel-apple-list"></div></div>'
    +'<label class="reel-engine"><input type="radio" name="reel-engine" id="reel-engine-eleven" value="elevenlabs"> ElevenLabs (платно, по ключу)</label>'
    +'<div id="reel-eleven">'
    +'<p class="field-help">Ключ хранится в связке ключей macOS и в программе не показывается.</p>'
    +'<label for="reel-voice-key">Ключ ElevenLabs</label><input id="reel-voice-key" type="password" autocomplete="off" spellcheck="false">'
    +'<div class="reel-actions"><button type="button" id="reel-voice-save">Сохранить ключ</button><span id="reel-voice-status" class="field-help"></span></div>'
    +'<p id="reel-voice-current" class="field-help"></p>'
    +'<div class="reel-actions"><button type="button" id="reel-voice-samples">Послушать голоса</button><span id="reel-voice-busy" class="field-help"></span></div>'
    +'<div id="reel-voice-list"></div></div>'
    +'<div class="reel-speed"><label for="reel-speed">Скорость речи: <span id="reel-speed-label"></span></label>'
    +'<input type="range" id="reel-speed" min="0.75" max="1.5" step="0.05" value="1">'
    +'<div class="reel-actions"><button type="button" id="reel-speed-preview">Послушать</button><span id="reel-speed-audio"></span></div>'
    +'<p class="field-help">Скорость одна для всех голосов. После смены скорости (или голоса) собранный ролик помечается устаревшим: пересоберите его — озвучка сделается заново. ElevenLabs при смене скорости кредиты не тратит.</p></div></section>';
}
function reelVoiceItem(name,id,chosen,play,choose){
  return '<div class="reel-voice-item"><strong>'+esc(name)+(chosen?' · выбран':'')+'</strong>'
    +'<span class="reel-voice-audio"><button type="button" data-voice-play="'+esc(play)+'" aria-label="Послушать голос '+esc(name)+'">▶</button></span><button type="button" data-voice-choose="'+esc(choose)+'">Выбрать</button></div>';
}
function reelVoiceDraw(v){
  const st=document.getElementById('reel-voice-status');if(!st)return;
  const eng=v.engine==='elevenlabs'||v.engine==='apple'?v.engine:'silero';
  const view=reelVoiceUi.view||eng;
  document.getElementById('reel-engine-apple').checked=view==='apple';
  document.getElementById('reel-apple').hidden=view!=='apple';
  document.getElementById('reel-engine-silero').checked=view==='silero';
  document.getElementById('reel-engine-eleven').checked=view==='elevenlabs';
  document.getElementById('reel-silero').hidden=view!=='silero';
  document.getElementById('reel-eleven').hidden=view!=='elevenlabs';
  const ok=!!(v.silero&&v.silero.ok);
  document.getElementById('reel-silero-status').textContent=ok?'Служба голоса работает':reelSileroDown;
  const names=reelSileroNames.filter(n=>!(v.silero&&v.silero.voices&&v.silero.voices.length)||v.silero.voices.includes(n));
  const picked=eng==='silero'&&v.voice?v.voice.voice_id:null;
  document.getElementById('reel-silero-list').innerHTML=names.map(n=>reelVoiceItem(reelSileroLabels[n]||n,n,picked===n,'silero-'+n,n)).join('');
  const apple=(v.apple&&v.apple.voices)||[];
  document.getElementById('reel-apple-hint').textContent=apple.length?'':reelAppleHint;
  const ap=eng==='apple'&&v.voice?v.voice.voice_id:null;
  document.getElementById('reel-apple-list').innerHTML=apple.map(x=>reelVoiceItem(x.name,x.id,ap===x.id,'apple-'+x.id,x.id)).join('');
  const sp=Number(v.speed)||1,slider=document.getElementById('reel-speed');
  slider.value=String(sp);document.getElementById('reel-speed-label').textContent=sp.toFixed(2).replace(/0$/,'').replace('.',',')+'×';
  st.textContent=v.key_present?'Ключ сохранён':'Ключа нет';
  document.getElementById('reel-voice-current').textContent=eng==='elevenlabs'&&v.voice?'Выбран голос: '+v.voice.name:'Голос не выбран';
  document.getElementById('reel-voice-samples').disabled=!v.key_present;
  const list=document.getElementById('reel-voice-list');
  reelVoiceUi.urls.forEach(u=>URL.revokeObjectURL(u));reelVoiceUi.urls=[];
  // Образцы грузим только по нажатию «▶»: список не тянет все аудиофайлы сразу.
  list.innerHTML=(v.voices||[]).map(x=>reelVoiceItem(x.name,x.id,eng==='elevenlabs'&&v.voice&&v.voice.voice_id===x.id,x.id,x.id)).join('');
}
async function reelVoiceSettings(){
  const view=document.getElementById('settings-view');if(!view||document.getElementById('reel-voice'))return;
  view.insertAdjacentHTML('beforeend',reelVoiceBlock());
  const reload=async()=>{const v=await api('/api/reels/voice');reelVoiceApply(v);await reelVoiceDraw(v);return v;};
  try{await reload();}catch(e){toast(e.message,true);}
  const play=async ev=>{
    const pl=ev.target.closest('[data-voice-play]');if(!pl)return false;
    pl.disabled=true;
    try{
      const url=URL.createObjectURL(await reelFetchBlob('/api/reels/voice/sample/'+encodeURIComponent(pl.dataset.voicePlay)));reelVoiceUi.urls.push(url);
      const host=pl.parentElement;if(!host||!host.isConnected){URL.revokeObjectURL(url);return true;}
      host.innerHTML='<audio controls autoplay src="'+esc(url)+'"></audio>';
    }catch(e){pl.disabled=false;toast(e.message,true);}
    return true;
  };
  document.getElementById('reel-engine-silero').onchange=()=>{reelVoiceUi.view='silero';reload().catch(e=>toast(e.message,true));};
  document.getElementById('reel-engine-eleven').onchange=()=>{reelVoiceUi.view='elevenlabs';reload().catch(e=>toast(e.message,true));};
  document.getElementById('reel-silero-list').onclick=async ev=>{
    if(await play(ev))return;
    const b=ev.target.closest('[data-voice-choose]');if(!b)return;
    try{await api('/api/reels/voice/choose','POST',{engine:'silero',voice_id:b.dataset.voiceChoose});reelVoiceUi.view=null;await reload();toast('Голос выбран');}
    catch(e){toast(e.message,true);}
  };
  document.getElementById('reel-engine-apple').onchange=()=>{reelVoiceUi.view='apple';reload().catch(e=>toast(e.message,true));};
  document.getElementById('reel-apple-list').onclick=async ev=>{
    if(await play(ev))return;
    const b=ev.target.closest('[data-voice-choose]');if(!b)return;
    try{await api('/api/reels/voice/choose','POST',{engine:'apple',voice_id:b.dataset.voiceChoose});reelVoiceUi.view=null;await reload();toast('Голос выбран');}
    catch(e){toast(e.message,true);}
  };
  const slider=document.getElementById('reel-speed');
  slider.oninput=()=>{document.getElementById('reel-speed-label').textContent=Number(slider.value).toFixed(2).replace(/0$/,'').replace('.',',')+'×';};
  slider.onchange=async()=>{
    try{await api('/api/reels/voice/speed','POST',{speed:Number(slider.value)});await reload();toast('Скорость сохранена');}
    catch(e){toast(e.message,true);await reload().catch(()=>{});}
  };
  document.getElementById('reel-speed-preview').onclick=async()=>{
    const btn=document.getElementById('reel-speed-preview'),host=document.getElementById('reel-speed-audio');
    btn.disabled=true;
    try{
      const url=URL.createObjectURL(await reelFetchBlob('/api/reels/voice/sample/preview-'+Math.round(Number(slider.value)*100)));reelVoiceUi.urls.push(url);
      host.innerHTML='<audio controls autoplay src="'+esc(url)+'"></audio>';
    }catch(e){toast(e.message,true);}
    btn.disabled=false;
  };
  document.getElementById('reel-voice-save').onclick=async()=>{
    const input=document.getElementById('reel-voice-key');
    try{await api('/api/reels/voice/key','POST',{key:input.value});input.value='';await reload();toast('Ключ сохранён');}
    catch(e){toast(e.message,true);}
  };
  document.getElementById('reel-voice-samples').onclick=async()=>{
    const btn=document.getElementById('reel-voice-samples'),busy=document.getElementById('reel-voice-busy');
    btn.disabled=true;busy.textContent='Готовлю образцы…';
    try{
      const job=await api('/api/reels/voice/samples','POST',{});
      for(let i=0;i<120;i++){
        await new Promise(r=>setTimeout(r,1000));
        const j=await api('/api/jobs/'+job.id);
        if(j.status==='failed')throw new Error(j.error||'Голос не получился');
        if(j.status==='done')break;
      }
      await reload();
    }catch(e){toast(e.message,true);}
    busy.textContent='';btn.disabled=false;
  };
  document.getElementById('reel-voice-list').onclick=async ev=>{
    if(await play(ev))return;
    const b=ev.target.closest('[data-voice-choose]');if(!b)return;
    try{await api('/api/reels/voice/choose','POST',{engine:'elevenlabs',voice_id:b.dataset.voiceChoose});reelVoiceUi.view=null;await reload();toast('Голос выбран');}
    catch(e){toast(e.message,true);}
  };
}
