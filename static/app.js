'use strict';
const $ = (selector, root=document) => root.querySelector(selector);
const $$ = (selector, root=document) => [...root.querySelectorAll(selector)];
const esc = s => String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const categories={life:'Право и жизнь',technology:'Право и технологии',workflow:'Инструменты практики',institutions:'Институты и гарантии'};
const sourceTypes={auto:'Автоматическое определение',feed:'Новостная лента',html:'Страница новостей',reference:'Справочная база'};
const countries={KZ:'Казахстан',KG:'Кыргызстан',UZ:'Узбекистан',World:'Мир',EU:'Евросоюз',Europe:'Европа',US:'США',UK:'Великобритания',CA:'Канада',FR:'Франция'};
const statuses={draft:'Черновик',blocked:'Нужны основания',ready_for_review:'На финальной проверке',approved:'Одобрен',needs_revision:'На доработке',deferred:'Отложен',rejected:'Отклонён'};
const languages={ru:{label:'Русский',field:'body'},kk:{label:'Казахский',field:'kk_body'},en:{label:'Английский',field:'en_body'}};
const state={showArchive:false,libTab:'work',view:'picks',materials:[],current:null,lang:'ru',dirty:false,panel:false,job:null,config:null,editEpoch:0,selection:0};
let toastTimer,readerTimer,readerId,dialogEpoch=0,readerRequestEpoch=0;
function russianMessage(message){
 const text=String(message||'Не удалось выполнить действие');
 if(/CERTIFICATE_VERIFY_FAILED|certificate verify|SSLError/i.test(text))return 'Не удалось проверить сертификат источника. Проверьте адрес или попробуйте позже.';
 if(/Failed to fetch|NetworkError|Load failed|fetch failed/i.test(text))return 'Не удалось связаться с редакцией. Проверьте соединение и повторно откройте приложение из Dock.';
 if(/Unexpected token|Unexpected end|JSON.parse|not valid JSON/i.test(text))return 'Сервер вернул некорректный ответ. Сохранённые материалы доступны; повторите действие.';
 return text;
}
function sourceError(message){const text=russianMessage(message);return /[А-Яа-яЁё]/.test(text)?text:'Источник временно недоступен. Попробуйте проверить его позже.';}
function toast(message,error=false){message=russianMessage(message);const t=$('#toast');t.textContent=message;t.classList.toggle('error',error);t.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.hidden=true,error?9000:4500);}
async function api(path,method='GET',body){
  if(method==='DELETE'&&body===undefined)body={};
  if(!path.startsWith('/api/'))throw new Error('Недопустимый адрес запроса');
  const headers={'X-Editorial-Session':sessionStorage.getItem('editorial_session')||''};if(body)headers['Content-Type']='application/json';
  let response,data;
  try{response=await fetch(path,{method,headers,body:body?JSON.stringify(body):undefined});}
  catch{const e=new Error('Не удалось связаться с редакцией. Повторно откройте приложение из Dock.');e.network=true;throw e;}
  try{data=await response.json();}catch{const e=new Error('Сервер вернул некорректный ответ. Повторите действие.');e.status=response.status;throw e;}
  if(!response.ok){const e=new Error(russianMessage(data.error||'Не удалось выполнить действие'));e.status=response.status;throw e;}
  return data;
}
const stamp=s=>{const d=new Date(s);return Number.isNaN(+d)?'Дата не установлена':d.toLocaleDateString('ru-RU',{day:'numeric',month:'short',timeZone:'Asia/Almaty'});};
const badge=m=>m.pick&&m.pick.published_at&&m.status==='approved'?'<span class="status approved">Опубликован</span>':'<span class="status '+esc(m.status)+'">'+esc(statuses[m.status]||'Неизвестное состояние')+'</span>';
const safeLink=url=>{try{const u=new URL(url);return ['http:','https:'].includes(u.protocol)?u.href:'#';}catch{return '#';}};
function modal(title,content,submit,label='Сохранить'){
  ++dialogEpoch;clearTimeout(readerTimer);readerId=null;$('#modal').classList.remove('reader-dialog');$('#cancel-modal').textContent='Отмена';
  $('#modal-content').innerHTML='<h2>'+esc(title)+'</h2>'+content+'<div id="modal-error" class="modal-error" hidden></div>';
  $('#submit-modal').textContent=label;$('#submit-modal').hidden=!submit;$('#submit-modal').disabled=false;
  const ownEpoch=dialogEpoch;$('#modal-form').onsubmit=async e=>{e.preventDefault();const button=$('#submit-modal');if(button.disabled)return;button.disabled=true;try{if(submit)await submit(new FormData(e.target));if(ownEpoch===dialogEpoch)$('#modal').close();}catch(error){if(ownEpoch===dialogEpoch){$('#modal-error').hidden=false;$('#modal-error').textContent=error.message;}else toast(error.message,true);}finally{if(ownEpoch===dialogEpoch)button.disabled=false;}};
  $('#modal').showModal();
}
function canLeave(){capture();const r=currentRecord();return !(window.releaseDirty||(r&&(otherDirty(r)||(draftDirty(r)&&!r.saver?.confirmed()))))||confirm('Есть несохранённые правки. Перейти без сохранения?');}
async function openFirstVisible(){const vis=state.visible||[];if(state.dirty||!vis.length||vis.some(m=>m.id===state.current?.id))return;await selectMaterial(vis[0].id);}
async function refresh(){state.materials=await api('/api/materials');renderList();}
function materialTitle(m){const saved=state.materials.find(x=>x.id===m.id&&x.title===m.title),view=m.title_original===m.title?m:saved||m;return (view.title_original===m.title?view.title_ru:'')||(view.translation_status==='pending'||view.translation_status==='failed'?'Перевод названия готовится':m.title);}
const libTabs=[['work','В работе'],['review','На проверке'],['published','Опубликованные'],['archive','Архив']];
const isPublished=m=>Boolean(m.pick&&m.pick.published_at);
const inLibTab=(m,tab)=>tab==='archive'?Boolean(m.archived_at):!m.archived_at&&(tab==='published'?isPublished(m):tab==='review'?['ready_for_review','blocked','needs_revision'].includes(m.status):!isPublished(m));
function renderList(){
  const q=$('#search').value.toLocaleLowerCase(),cat=$('#category-filter').value;
  const tab=state.libTab||'work';state.showArchive=tab==='archive';
  const counts=Object.fromEntries(libTabs.map(([k])=>[k,state.materials.filter(m=>inLibTab(m,k)).length]));
  $('#library-tabs').innerHTML=libTabs.filter(([k])=>k==='work'||counts[k]||k===tab).map(([k,n])=>'<button type="button" role="tab" class="text-button'+(k===tab?' active':'')+'" aria-selected="'+(k===tab)+'" data-lib-tab="'+k+'">'+n+(k==='work'?'':' ('+counts[k]+')')+'</button>').join('');
  const all=state.materials.filter(m=>inLibTab(m,tab)&&(!cat||m.category===cat)&&(!q||(m.title+' '+(m.title_ru||'')+' '+m.body).toLocaleLowerCase().includes(q)));
  state.visible=all;$('#material-count').textContent=all.length;
  const rc=$('#review-count');if(rc){rc.textContent=counts.review;rc.hidden=!counts.review;}
  $('#queue-title').textContent=Object.fromEntries(libTabs)[tab]==='В работе'?'Все материалы':Object.fromEntries(libTabs)[tab];
  $('#material-list').innerHTML=all.length?all.map(m=>'<button class="material-item '+(state.current?.id===m.id?'selected':'')+'" data-open="'+esc(m.id)+'"><span class="category-label">'+esc(categories[m.category])+'</span><h3>'+esc(materialTitle(m))+'</h3>'+badge(m)+'<small> &nbsp;'+stamp(m.updated_at)+'</small></button>').join(''):'<p class="field-help">'+(tab==='review'?'Нет материалов, ждущих проверки.':'Здесь появятся ваши материалы.')+'</p>';
  $$('[data-lib-tab]').forEach(b=>b.onclick=async()=>{state.libTab=b.dataset.libTab;renderList();await openFirstVisible();});
}
const editorRecords=new Map();
const draftFields=['title','angle','category','body','kk_body','en_body','review_base'];
const versionFields=[...draftFields,'sources','claims','notes'];
let renderedMaterialId=null,editorQuiet=false;
let historyPanel=null,historyTimer=null;
const canonical=value=>JSON.stringify(value,(_key,v)=>v&&typeof v==='object'&&!Array.isArray(v)?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
const same=(a,b)=>canonical(a)===canonical(b);
const pick=(m,fields)=>Object.fromEntries(fields.map(k=>[k,m[k]??(k.endsWith('body')||['title','angle'].includes(k)?'':null)]));
function recordFor(m){
  let r=editorRecords.get(m.id);
  if(!r){r={id:m.id,saved:structuredClone(m),material:structuredClone(m),epoch:0,loaded:false,saver:null,saving:false,draftState:null,recovered:null};editorRecords.set(m.id,r);}
  return r;
}
function currentRecord(){return state.current?editorRecords.get(state.current.id):null;}
function draftData(r){return pick(r.material,draftFields);}
function draftDirty(r){return !same(pick(r.material,draftFields),pick(r.saved,draftFields));}
function otherDirty(r){return !same(pick(r.material,['sources','claims','notes']),pick(r.saved,['sources','claims','notes']));}
function recordDirty(r){return draftDirty(r)||otherDirty(r);}
function makeSaver(r){
  r.saver=window.WordDraft.createDraftSaver({materialId:r.id,getBase:()=>r.saved.revision,getData:()=>draftDirty(r)?draftData(r):null,onState:(kind,at)=>{
    r.draftState=kind;r.draftAt=at;r.restoredAt=null;
    if((kind==='saved'||kind==='other-window')&&r.recovered&&r.saver.confirmed()){window.WordDraft.clearEmergency(r.id,r.recovered);r.recovered=null;}
    if(state.current?.id===r.id)renderChrome();
  }});
  return r.saver;
}
function withEditorQuiet(fn){const old=editorQuiet;editorQuiet=true;try{return fn();}finally{editorQuiet=old;}}
function setHeaderValues(m){for(const [id,k] of [['title-input','title'],['angle-input','angle'],['editor-category','category']]){const el=$('#'+id);if(el&&el.value!==m[k])el.value=m[k]??'';}sizeTitle();}
function syncDirty(r){if(state.current?.id===r.id)state.dirty=recordDirty(r);}
function capture(){
  const r=currentRecord();if(!r||!$('#body-input'))return;
  Object.assign(r.material,window.WordEditor.getTexts(),{review_base:window.WordEditor.getReviewBase(),title:$('#title-input').value,angle:$('#angle-input').value,category:$('#editor-category').value});
  state.current=r.material;syncDirty(r);
}
function markDirty(){
  if(editorQuiet||!state.current)return;
  capture();const r=currentRecord();r.epoch++;state.editEpoch++;r.restoredAt=null;r.draftState='pending';
  if(r.saving)r.saver?.remember();else r.saver?.schedule();
  renderChrome();
  clearTimeout(historyTimer);if(historyPanel&&!historyPanel.conflict)historyTimer=setTimeout(()=>{if(historyPanel)selectHistoryVersion(historyPanel,historyPanel.selected);},150);
}
function sizeTitle(){const el=$('#title-input');if(el){el.style.height='auto';el.style.height=el.scrollHeight+'px';}}
function wordCount(){if($('#word-count'))$('#word-count').textContent=window.WordEditor.wordCount()+' слов';}
function jobForCurrent(){return state.job&&state.job.material_id===state.current?.id;}
function renderChrome(){
  const r=currentRecord();if(!r)return;syncDirty(r);const m=r.material;
  const label=$('.revision-label');if(label)label.textContent='Версия '+r.saved.revision;
  const tag=$('.editor-toolbar .status');if(tag)tag.outerHTML=badge(m);
  const archived=Boolean(m.archived_at),modelLocked=Boolean(jobForCurrent())||Boolean(state.resolving),locked=modelLocked||Boolean(r.loading)||archived;window.WordEditor.setReadOnly(locked);
  if($('#archive-banner'))$('#archive-banner').hidden=!archived;
  if($('#archive-button')){$('#archive-button').hidden=archived;$('#archive-button').disabled=modelLocked||Boolean(r.loading)||r.saving;}
  $$('[data-review],#material-variants').forEach(b=>{b.disabled=archived;});
  $$('[data-history-restore-hunk],#history-restore-all').forEach(b=>{b.disabled=archived;});
  for(const id of ['title-input','angle-input','editor-category'])if($('#'+id))$('#'+id).disabled=locked;
  lockDecisions();if($('#job-stage'))$('#job-stage').textContent=jobForCurrent()?(state.job.message||''):'';
  if($('#pick-publish-button'))$('#pick-publish-button').disabled=locked||r.saving||m.status==='approved';
  for(const id of ['prepare-button','check-button','human-check-button','rephrase-button','arguments-button','arguments-source','arguments-deep','save-button','discard-draft','load-other-draft'])if($('#'+id))$('#'+id).disabled=locked||r.saving;
  if($('#history-button'))$('#history-button').disabled=modelLocked||Boolean(r.loading)||r.saving;
  const reviewBase=window.WordEditor.getReviewBase(),texts=window.WordEditor.getTexts(),counts=window.WordEditor.reviewCounts();
  const pending=Object.entries(languages).filter(([code,l])=>reviewBase?.[l.field]!=null&&reviewBase[l.field]!==texts[l.field]).map(([code,l])=>l.label);
  const approve=$('[data-review="approve"]');if(approve){approve.disabled=m.status!=='ready_for_review'||state.dirty||locked||pending.length>0;approve.title=pending.length?'Примите или отклоните правки: '+pending.join(', '):'';}
  const tm=s=>new Date(s||Date.now()).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
  let text='Сохранено, версия '+r.saved.revision;
  if(modelLocked)text='Модель работает с версией '+r.saved.revision+', правка откроется, когда она закончит';
  else if(r.loading)text=r.loadError?'Не удалось загрузить черновик. Повторите загрузку.':r.needsChoice?'Выберите черновик или сохранённую версию':'Загружаем черновик…';
  else if(state.dirty){
    if(otherDirty(r))text='Есть несохранённые правки';
    else if(r.restoredAt)text='Восстановлены несохранённые правки от '+tm(r.restoredAt);
    else if(r.draftState==='offline')text='Черновик не сохранён: нет связи с сервисом';
    else if(r.draftState==='other-window')text='Черновик изменён в другом окне';
    else if(r.draftState==='saved')text='Черновик сохранён '+tm(r.draftAt);
    else text='Есть несохранённые правки';
  }else if(r.draftState==='offline'&&!r.saver?.confirmed())text='Черновик не сохранён: нет связи с сервисом';
  else if(r.draftState==='other-window')text='Черновик изменён в другом окне';
  if($('#save-state'))$('#save-state').textContent=text;
  if($('#discard-draft'))$('#discard-draft').hidden=!recordDirty(r);
  if($('#load-other-draft'))$('#load-other-draft').hidden=r.draftState!=='other-window';
  if($('#retry-draft'))$('#retry-draft').hidden=!(r.loadError||r.needsChoice);
  $$('[data-lang]').forEach(b=>{b.classList.toggle('active',b.dataset.lang===state.lang);b.setAttribute('aria-pressed',b.dataset.lang===state.lang);b.textContent=languages[b.dataset.lang].label+(counts[b.dataset.lang]?' · '+counts[b.dataset.lang]:'');});
  if($('#body-input'))$('#body-input').lang=state.lang;
  wordCount();
}
async function fetchDraft(id){
  const response=await fetch('/api/materials/'+id+'/draft',{headers:{'X-Editorial-Session':sessionStorage.getItem('editorial_session')||''}});
  if(response.status===404)return null;
  const result=await response.json();if(!response.ok)throw new Error(result.error||'Не удалось прочитать черновик');return result;
}
function applyDraft(r,draft,{ack=false,seen=false}={}){
  const data=draft.data;r.loaded=true;r.loading=false;r.needsChoice=false;r.loadError=false;
  if(r.cachedConflict===draft){Object.assign(r.material,draft.extraChanges);r.cachedConflict=null;}
  if(data)Object.assign(r.material,pick({...r.saved,...data},draftFields));
  else Object.assign(r.material,pick(r.saved,draftFields));
  if(state.current?.id===r.id){withEditorQuiet(()=>window.WordEditor.applyExternal(pick(r.material,['body','kk_body','en_body','review_base'])));setHeaderValues(r.material);syncDirty(r);}
  r.restoredAt=draft.updated_at||new Date().toISOString();
  if(seen)r.saver.setSeen(draft);
  if(ack)r.saver.acknowledge();else{if(!data)r.saver.acknowledge();r.saver.schedule();r.restoredAt=draft.updated_at||new Date().toISOString();}
  if(state.current?.id===r.id)renderChrome();
}
async function restoreDraft(r,selection,epoch){
  if(r.loaded)return;
  r.loading=true;r.loadError=false;renderChrome();
  const emergency=window.WordDraft.readEmergency(r.id);
  let server;
  try{server=await fetchDraft(r.id);}catch(error){
    if(!emergency){r.loadError=true;if(state.current?.id===r.id){renderChrome();toast(error.message,true);}return;}
  }
  if(selection!==state.selection||state.current?.id!==r.id||epoch!==state.editEpoch){r.loading=false;return;}
  const local=emergency&&(!server||Date.parse(emergency.updated_at)>=Date.parse(server.updated_at));
  const draft=r.cachedConflict||(local?emergency:server);
  if(!draft){r.loaded=true;r.loading=false;renderChrome();return;}
  if(local)r.recovered=emergency;
  if(draft.base_revision!==r.saved.revision){
    r.needsChoice=true;renderChrome();
    modal('Есть несохранённый черновик','<p>Черновик основан на версии '+draft.base_revision+', сохранённая версия — '+r.saved.revision+'. Выберите, какой текст открыть.</p><button type="button" id="compare-draft">Сравнить</button> <button type="button" id="keep-saved-draft">Оставить сохранённую версию</button>',()=>{if(state.current?.id!==r.id||state.editEpoch!==epoch)throw new Error('Материал изменился. Откройте его заново.');applyDraft(r,draft);},'Открыть черновик');
    $('#compare-draft').onclick=()=>{
      $('#modal').close();
      openHistoryPanel(r,[{revision:draft.base_revision,action:'draft',created_at:draft.updated_at,snapshot:{...r.saved,...draft.data}}],{
        conflict:true,onClose:()=>{if(state.current?.id===r.id)void restoreDraft(r,state.selection,epoch);}
      });
    };
    $('#keep-saved-draft').onclick=async()=>{
      let seen=null;try{
        if(state.current?.id!==r.id||state.editEpoch!==epoch)throw new Error('Материал изменился');
        await r.saver.cancel();if(server&&!r.saver.seen().updated_at)r.saver.setSeen(server);seen=r.saver.seen();const gone=await api('/api/materials/'+r.id+'/draft','DELETE',{seen});
        window.WordDraft.clearEmergency(r.id);if(r.recovered)window.WordDraft.clearEmergency(r.id,r.recovered);
        r.recovered=null;r.cachedConflict=null;r.loaded=true;r.loading=false;r.needsChoice=false;makeSaver(r);r.restoredAt=null;r.draftState=gone.kept_other?'other-window':null;
        $('#modal').close();renderChrome();
      }catch(error){makeSaver(r);if(seen)r.saver.setSeen(seen);toast(error.message,true);}
    };
    return;
  }
  applyDraft(r,draft,{ack:!local,seen:!local});
}
async function selectMaterial(id){
  if(typeof reelLeaveEdit==='function'&&!await reelLeaveEdit(id))return;
  if(!canLeave())return;capture();const previous=currentRecord();if(previous&&!previous.saving)void previous.saver?.flush();
  closeHistoryPanel();
  const selection=++state.selection,epoch=state.editEpoch,m=await api('/api/materials/'+id);
  if(selection!==state.selection||epoch!==state.editEpoch)return;
  const r=recordFor(m);if(m.pick)r.material.reel=m.reel;
  if(r.saved.revision!==m.revision){
    const conflict=recordDirty(r)?{base_revision:r.saved.revision,data:draftData(r),updated_at:new Date().toISOString(),extraChanges:Object.fromEntries(['sources','claims','notes'].filter(k=>!same(r.material[k],r.saved[k])).map(k=>[k,structuredClone(r.material[k])]))}:null;
    await r.saver?.cancel();if(selection!==state.selection||epoch!==state.editEpoch){makeSaver(r);return;}
    r.cachedConflict=conflict;r.loaded=false;r.saved=structuredClone(m);r.material=structuredClone(m);makeSaver(r);
  }
  state.current=r.material;state.lang='ru';if(!r.loaded)r.loading=true;renderDocument();renderList();
  try{sessionStorage.setItem('editorial_active_material',id);}catch{}
  await restoreDraft(r,selection,epoch);
}
function renderDocument(){
  let m=state.current;if(!m||!window.WordEditor||!window.WordDraft)return;
  if(typeof reelCollect==='function')reelCollect();
  const r=recordFor(m);
  if(m!==r.material){r.saved=structuredClone(m);r.material=structuredClone(m);}
  state.current=r.material;m=r.material;
  if(renderedMaterialId===m.id){withEditorQuiet(()=>{window.WordEditor.applyExternal(pick(m,['body','kk_body','en_body','review_base']));window.WordEditor.markSaved(r.saved);});setHeaderValues(m);renderChrome();renderEvidence();reelLibMount();reelLibPoll();reelMountVideo();return;}
  renderedMaterialId=m.id;if(m.report&&m.decision_items?.length)state.panel=true;
  const synthetic=m.sources.some(s=>s.provenance==='synthetic');
  $('#document').innerHTML='<div class="editor-toolbar"><div>'+badge(m)+'<span class="revision-label">Версия '+m.revision+'</span></div><div class="toolbar-right"><button id="history-button">История</button><button id="evidence-button" aria-expanded="'+state.panel+'">Основания '+m.sources.length+'</button></div></div><div class="editor-main"><div id="library-reel"></div><div id="archive-banner" class="archive-banner" role="status" hidden><span>Материал в архиве. Правка и публикация отключены.</span><button id="restore-button" type="button">Вернуть из архива</button></div>'+(synthetic?'<div class="synthetic">Учебный пример. Источник и обстоятельства вымышлены; материал показывает работу редакции.</div>':'')+
    '<select id="editor-category" class="category-select" aria-label="Направление материала">'+Object.entries(categories).map(([k,v])=>'<option value="'+k+'" '+(k===m.category?'selected':'')+'>'+v+'</option>').join('')+'</select>'+
    (materialTitle(m)!==m.title?'<h2 class="translated-material-title">'+esc(materialTitle(m))+'</h2><small class="field-help">Название оригинала</small>':'')+'<textarea id="title-input" class="title-input" aria-label="Заголовок" placeholder="Заголовок материала" rows="2">'+esc(m.title)+'</textarea>'+
    '<textarea id="angle-input" class="angle-input" aria-label="Авторский угол" placeholder="Какой вопрос раскрываем и почему он важен читателю?">'+esc(m.angle)+'</textarea>'+
    '<div class="language-tabs">'+Object.entries(languages).map(([code,l])=>'<button data-lang="'+code+'" aria-pressed="'+(state.lang===code)+'" class="'+(state.lang===code?'active':'')+'">'+l.label+'</button>').join('')+'<small id="word-count"></small></div><div id="body-editor"></div>'+
    '<div class="editor-footer"><span id="save-state" class="save-state"></span><button id="retry-draft" hidden>Повторить загрузку черновика</button><button id="discard-draft" hidden>Выбросить черновик</button><button id="load-other-draft" hidden>Загрузить из другого окна</button><button id="save-button" class="primary">Сохранить</button></div>'+
    (m.pick?'<div class="draft-actions"><span id="rephrase-group" class="pick-rephrase"><button id="rephrase-button">Переформулировать</button></span><span id="arguments-group" class="pick-rephrase"><button id="arguments-button">Проверить доводы</button></span><button id="read-translation-button">Источник</button></div><p id="job-stage" class="job-stage" role="status" aria-live="polite"></p><div id="editor-args" hidden></div>':
    '<div class="draft-actions"><button id="prepare-button">'+(m.project?(m.body.trim()?'Подготовить проект заново':'Подготовить проект'):'Подготовить и проверить')+'</button><button id="check-button">Проверить моделью</button><button id="human-check-button">Я проверил основания</button><button id="read-translation-button">Оригинал и русский перевод</button></div><p id="job-stage" class="job-stage" role="status" aria-live="polite"></p>')+
    (m.pick?'<div class="review-strip"><h3>Решение автора</h3><div class="review-buttons"><button id="pick-publish-button" class="primary">'+(m.status==='approved'?'Опубликовано':'Опубликовать')+'</button><button data-review="defer">Отложить</button><button id="archive-button">В архив</button><details class="more-menu"><summary>Ещё</summary><button id="export-button">Скачать Markdown</button><button id="material-variants">Версии для публикации</button></details></div></div></div>':
    '<div class="review-strip"><button id="material-variants" class="text-button">Версии для публикации</button><h3>Решение автора</h3><div class="review-buttons"><button data-review="approve" class="primary">Одобрить текст</button><button data-review="revise">На доработку</button><button data-review="defer">Отложить</button><button data-review="reject" class="danger">Отклонить</button><button id="export-button">Скачать Markdown</button><button id="archive-button">Убрать из библиотеки</button></div><p class="field-help">Одобряется сохранённая версия. После изменения текста или источников потребуется новая проверка.</p></div></div>');
  withEditorQuiet(()=>{window.WordEditor.mount($('#body-editor'),{onChange:()=>{markDirty();wordCount();},onReviewUpdate:renderChrome});window.WordEditor.open(r.saved,state.lang);window.WordEditor.applyExternal(pick(r.material,['body','kk_body','en_body','review_base']));window.WordEditor.markSaved(r.saved);});
  if(!r.saver)makeSaver(r);
  $('#title-input').addEventListener('input',()=>{markDirty();sizeTitle();});$('#angle-input').addEventListener('input',markDirty);$('#editor-category').addEventListener('change',markDirty);
  $('#read-translation-button').onclick=readMaterialTranslation;
  sizeTitle();renderChrome();renderEvidence();if(m.pick)renderEditorArgs(m);reelLibMount();reelLibPoll();reelMountVideo();
}
async function setArchived(archived){
  capture();const r=currentRecord();if(!r)return;
  if(archived){
    if(r.loading||!r.loaded||recordDirty(r)||r.saving||r.draftState==='pending'){toast('Сохраните правки перед переносом в архив',true);return;}
    if(!confirm('Убрать материал из библиотеки? Он перейдёт в архив, его можно вернуть.'))return;
  }
  const keepText=!archived&&recordDirty(r);
  const saved=await api('/api/materials/'+r.id+'/archive','POST',{revision:r.saved.revision,archived});
  r.saved=structuredClone(saved);
  if(keepText)for(const k of ['revision','updated_at','archived_at'])r.material[k]=saved[k];else r.material=structuredClone(saved);
  if(state.current?.id===r.id){state.current=r.material;if(!keepText){withEditorQuiet(()=>{window.WordEditor.applyExternal(pick(r.material,['body','kk_body','en_body','review_base']));window.WordEditor.markSaved(saved);});setHeaderValues(r.material);}syncDirty(r);renderChrome();renderEvidence();}
  if(keepText)r.saver.schedule();
  await refresh();toast(archived?'Материал перенесён в архив':'Материал возвращён из архива');
}
async function discardDraft(){
  const r=currentRecord();if(!r||!confirm('Выбросить несохранённые правки и открыть сохранённую версию?'))return;
  let seen=null;try{
    await r.saver.cancel();seen=r.saver.seen();const gone=await api('/api/materials/'+r.id+'/draft','DELETE',{seen});window.WordDraft.clearEmergency(r.id);if(r.recovered)window.WordDraft.clearEmergency(r.id,r.recovered);r.recovered=null;
    Object.assign(r.material,pick(r.saved,versionFields));r.draftState=gone.kept_other?'other-window':null;r.restoredAt=null;makeSaver(r);
    if(state.current?.id===r.id){withEditorQuiet(()=>{window.WordEditor.applyExternal(pick(r.material,['body','kk_body','en_body','review_base']));window.WordEditor.markSaved(r.saved);});setHeaderValues(r.material);renderChrome();}
  }catch(error){makeSaver(r);if(seen)r.saver.setSeen(seen);if(recordDirty(r))r.saver.schedule();throw error;}
}
async function loadOtherDraft(){const r=currentRecord(),epoch=state.editEpoch,draft=await fetchDraft(r.id);if(!draft||state.current?.id!==r.id||state.editEpoch!==epoch)return;applyDraft(r,draft,{ack:draft.base_revision===r.saved.revision,seen:true});}
function renderEvidence(){
  const m=state.current;
  $('#workspace').classList.toggle('has-evidence',Boolean(m&&state.panel));$('#evidence-panel').hidden=!m||!state.panel;
  if(!m)return;
  const sources=m.sources.map((s,i)=>'<article class="source-item"><div class="source-meta"><span class="source-number">'+(i+1)+'</span>'+esc(s.authority==='primary'?'Первоисточник':s.authority==='secondary'?'Обзор / пересказ':'Тип не указан')+'</div><strong>'+esc(s.title||'Без названия')+'</strong><div class="source-meta">'+esc(s.provenance==='direct'?'Прочитано по ссылке':s.provenance==='synthetic'?'Учебный источник':'Текст добавлен вручную')+'</div>'+(s.url?'<a class="text-button" href="'+esc(safeLink(s.url))+'" target="_blank" rel="noopener noreferrer">Открыть источник</a>':'')+'<details><summary>Текст источника</summary><div class="source-text">'+esc(s.text)+'</div></details><button class="text-button" data-edit-source="'+i+'">Изменить</button></article>').join('');
  const claims=m.claims.map((c,i)=>'<article class="claim-item '+(['supported','human_confirmed'].includes(c.verdict)?'confirmed':'')+'"><strong>'+esc(c.text)+'</strong><small>'+esc(c.kind==='comparison'?'Сравнение редакций':c.kind==='inference'?'Аналитический вывод':c.kind==='opinion'?'Мнение автора':'Утверждение')+' · '+(c.evidence?.length||0)+' оснований</small><button data-edit-claim="'+i+'">Посмотреть связь с источниками</button></article>').join('');
  $('#evidence-panel').innerHTML='<div class="evidence-heading"><h2>Основания</h2><button id="close-evidence" aria-label="Закрыть основания">×</button></div><p class="evidence-intro">Утверждение связано с конкретным фрагментом. Смысл и актуальность оцениваются отдельно.</p><section id="decisions" class="decisions" hidden></section><div class="panel-label"><h3>Источники ('+m.sources.length+')</h3><button id="add-source">＋ Добавить</button></div>'+(sources||'<p class="field-help">Вставьте текст первоисточника или загрузите открытую страницу.</p>')+'<div class="panel-label"><h3>Утверждения ('+m.claims.length+')</h3><button id="add-claim">＋ Добавить</button></div>'+(claims||'<p class="field-help">Выделите существенные утверждения и укажите подтверждающие фрагменты.</p>')+
    (m.report?'<div class="panel-label"><h3>Результат проверки</h3></div>'+m.report.findings.map(f=>'<div class="finding">'+esc(f.message)+'</div>').join('')+'<p class="report-note">'+esc(m.report.method)+'</p><p class="report-note">'+esc(m.report.review_notes||'')+'</p>':'');
  window.Decisions.render($('#decisions'),m);lockDecisions();
}
function lockDecisions(){const r=currentRecord();if(!r)return;const locked=Boolean(jobForCurrent())||Boolean(state.resolving)||Boolean(r.loading)||Boolean(r.material.archived_at)||Boolean(r.saving);$$('#decisions button').forEach(b=>{b.disabled=locked;});}
async function save(overrides={}){
  capture();const r=currentRecord();if(!r)return null;
  if(r.loading||!r.loaded)throw new Error('Дождитесь загрузки черновика или повторите её');
  if(r.savePromise){if(Object.keys(overrides).length)throw new Error('Дождитесь завершения сохранения');return r.savePromise;}
  if(!recordDirty(r)&&!Object.keys(overrides).length)return r.material;
  Object.assign(r.material,overrides);
  const submitted=structuredClone(r.material);
  const epoch=r.epoch,baseRevision=r.saved.revision,oldSaver=r.saver;
  r.saving=true;renderChrome();
  r.savePromise=(async()=>{
    try{
      await oldSaver.cancel();
      const changes=pick(submitted,versionFields);
      const saved=await api('/api/materials/'+r.id,'PATCH',{revision:baseRevision,changes});
      r.saved=structuredClone(saved);
      if(r.epoch===epoch)r.material=structuredClone(saved);
      else r.material={...structuredClone(saved),...pick(r.material,versionFields.filter(k=>!same(r.material[k],submitted[k])))};
      if(r.recovered)window.WordDraft.clearEmergency(r.id,r.recovered);r.recovered=null;
      r.draftState=null;r.restoredAt=null;
      if(state.current?.id===r.id){state.current=r.material;withEditorQuiet(()=>{window.WordEditor.applyExternal(pick(r.material,['body','kk_body','en_body','review_base']));window.WordEditor.markSaved(saved);});setHeaderValues(r.material);syncDirty(r);renderEvidence();}
      await refresh();return saved;
    }finally{
      r.saving=false;r.savePromise=null;makeSaver(r);
      if(recordDirty(r))r.saver.schedule();else window.WordDraft.clearEmergency(r.id);
      if(state.current?.id===r.id)renderChrome();
    }
  })();
  return r.savePromise;
}
function ensureCurrent(m){if(state.current?.id!==m.id||state.dirty||state.current.revision!==m.revision)throw new Error('Материал изменился. Сохраните новые правки и повторите действие.');}
async function newMaterial(){
  if(!canLeave())return;
  modal('Новый материал','<label for="new-title">Тема или рабочий заголовок</label><input id="new-title" name="title" required placeholder="Какой вопрос разберём?"><label for="new-category">Направление</label><select id="new-category" name="category">'+Object.entries(categories).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')+'</select><label for="new-body">Готовый текст, если есть</label><textarea id="new-body" name="body" placeholder="Можно добавить материал, подготовленный вами или другим помощником."></textarea>',async f=>{
    const m=await api('/api/materials','POST',Object.fromEntries(f));recordFor(m).loaded=true;state.current=m;state.dirty=false;state.lang='ru';await showView('library',true);await refresh();renderDocument();
  },'Создать материал');
}
function sourceDialog(index=null){
  if(state.current?.archived_at){toast('Материал в архиве. Правка отключена.',true);return;}
  if(currentRecord()?.loading){toast('Дождитесь загрузки черновика',true);return;}
  capture();const original=index===null?null:state.current.sources[index];const source=original||{title:'',url:'',text:'',authority:'unclassified',provenance:'user',read_status:'supplied'};let fetched=null;
  modal(original?'Источник':'Добавить источник','<p>Укажите конкретный документ и нужный фрагмент. Загрузка страницы не определяет её юридическую силу.</p><label for="source-url">Ссылка</label><input id="source-url" name="url" type="url" value="'+esc(source.url)+'" placeholder="https://…"><button type="button" id="fetch-source" class="text-button">Прочитать открытую страницу</button><label for="source-title">Название</label><input id="source-title" name="title" required value="'+esc(source.title)+'"><label for="source-authority">Тип источника</label><select id="source-authority" name="authority"><option value="unclassified">Нужно определить</option><option value="primary">Первоисточник</option><option value="secondary">Обзор или пересказ</option></select><label for="source-text">Текст / подтверждающий фрагмент</label><textarea id="source-text" name="text" required>'+esc(source.text)+'</textarea>'+(original?'<button type="button" id="delete-source" class="text-button danger">Удалить источник</button>':''),async f=>{
    const fields=Object.fromEntries(f);const direct=fetched&&fields.url===fetched.url&&fields.text===fetched.text;
    const unchanged=original&&fields.url===original.url&&fields.text===original.text;
    const s={...(unchanged?original:direct?fetched:{}),...fields,id:original?.id||fetched?.id||crypto.randomUUID(),provenance:unchanged?original.provenance:direct?'direct':'user',read_status:direct?'read':unchanged?original.read_status:'supplied'};
    const sources=structuredClone(state.current.sources);if(index===null)sources.push(s);else sources[index]=s;
    await save({sources});state.panel=true;renderEvidence();toast('Источник сохранён');
  });
  $('#source-authority').value=source.authority;
  $('#fetch-source').onclick=async()=>{const b=$('#fetch-source');b.disabled=true;b.textContent='Читаем страницу…';try{fetched=await api('/api/source','POST',{url:$('#source-url').value});$('#source-title').value=fetched.title;$('#source-text').value=fetched.text;$('#source-url').value=fetched.url;toast('Страница прочитана. Проверьте тип и нужный фрагмент.');}catch(e){$('#modal-error').textContent=e.message;$('#modal-error').hidden=false;}finally{b.disabled=false;b.textContent='Прочитать открытую страницу';}};
  if(original)$('#delete-source').onclick=async()=>{if(confirm('Удалить источник? Связанные утверждения потребуют проверки.')){state.current.sources.splice(index,1);markDirty();try{await save();$('#modal').close();}catch(e){toast(e.message,true);}}};
}
function claimDialog(index=null){
  if(state.current?.archived_at){toast('Материал в архиве. Правка отключена.',true);return;}
  if(currentRecord()?.loading){toast('Дождитесь загрузки черновика',true);return;}
  capture();const c=index===null?{text:'',kind:'fact',central:true,evidence:[]}:state.current.claims[index];
  if(!state.current.sources.length){toast('Сначала добавьте источник',true);state.panel=true;renderEvidence();return;}
  const options=state.current.sources.map(s=>'<option value="'+esc(s.id)+'">'+esc(s.title||s.id)+'</option>').join('');
  function refForm(ref={},n){return '<div class="quote-block"><label for="ref-source-'+n+'">Источник '+(n+1)+'</label><select id="ref-source-'+n+'" name="source_'+n+'"><option value="">Не выбран</option>'+options+'</select><label for="ref-role-'+n+'">Роль фрагмента</label><select id="ref-role-'+n+'" name="role_'+n+'"><option value="support">Основание</option><option value="previous">Прежняя редакция</option><option value="current">Новая редакция</option></select><label for="ref-quote-'+n+'">Дословный фрагмент</label><textarea id="ref-quote-'+n+'" name="quote_'+n+'">'+esc(ref.quote||'')+'</textarea></div>';}
  modal(index===null?'Новое утверждение':'Связь с источниками','<label for="claim-text">Что утверждается в публикации</label><textarea id="claim-text" name="text" required>'+esc(c.text)+'</textarea><div class="form-row"><div><label for="claim-kind">Тип</label><select id="claim-kind" name="kind"><option value="fact">Факт / правило</option><option value="comparison">Сравнение</option><option value="inference">Аналитический вывод</option><option value="opinion">Мнение автора</option></select></div><div><label for="claim-central">Значимость</label><select id="claim-central" name="central"><option value="true">Центральный тезис</option><option value="false">Дополнительное утверждение</option></select></div></div>'+refForm(c.evidence[0],0)+refForm(c.evidence[1],1)+'<p>Для сравнения укажите две редакции. Цитата должна встречаться в сохранённом тексте источника.</p>'+(index!==null?'<button id="delete-claim" type="button" class="text-button danger">Удалить утверждение</button>':''),async f=>{
    const refs=[...f.keys()].filter(k=>k.startsWith('source_')).map(k=>Number(k.slice(7))).filter(i=>f.get('source_'+i)).map(i=>({source_id:f.get('source_'+i),role:f.get('role_'+i),quote:f.get('quote_'+i)}));
    const claim={id:c.id||crypto.randomUUID(),text:f.get('text'),kind:f.get('kind'),central:f.get('central')==='true',evidence:refs,verdict:'unchecked'};
    const claims=structuredClone(state.current.claims);if(index===null)claims.push(claim);else claims[index]=claim;
    await save({claims});toast('Утверждение сохранено');
  });
  $('#claim-kind').value=c.kind;$('#claim-central').value=String(c.central);
  c.evidence.forEach((ref,i)=>{if(i>1)$('#modal-content').insertAdjacentHTML('beforeend',refForm(ref,i));$('#ref-source-'+i).value=ref.source_id;$('#ref-role-'+i).value=ref.role;});
  if(index!==null)$('#delete-claim').onclick=async()=>{state.current.claims.splice(index,1);markDirty();try{await save();$('#modal').close();}catch(e){toast(e.message,true);}};
}
function cloudTargets(config,task='prepare'){
  const all=[config.roles.prepare,config.roles.review||config.roles.prepare,config.roles.search||config.roles.prepare];
  // Разрешение расписания покрывает и сценарии роликов (роль «reels», без неё — роль подготовки).
  const ids=task==='schedule'?[...all,config.roles.reels||config.roles.prepare]:task==='prepare'||task==='research'?all:[config.roles.review||config.roles.prepare];
  const targets=[];
  for(const id of ids){
    const p=(config.providers||[]).find(p=>p.id===id);
    if(p?.kind==='cloud')targets.push({id:p.id,revision:p.revision,name:p.name+' ('+p.base_url+')'});
    else if(!id&&config.model?.allow_external)targets.push({id:'legacy',revision:config.model_revision,name:'Облачная модель ('+config.model.base_url+')'});
  }
  return [...new Map(targets.map(t=>[t.id,t])).values()];
}
async function startJob(task,item){
  if(state.job){toast('Дождитесь текущего этапа',true);return;}
  const m=await save();ensureCurrent(m);let allow_external=false,cloud_consent={};
  if(task!=='human_check'){
    const config=await api('/api/config'),cloud=cloudTargets(config,task);
    if(cloud.length){if(!confirm((task==='prepare'&&m.project&&m.body.trim()?'Проект будет подготовлен заново: поиск по твоим тезисам и новый текст. Прежний текст останется в «Истории».\n\n':'')+'Передать текст, источники и редакционные указания для материала «'+m.title+'» в облачную модель: '+cloud.map(p=>p.name).join(', ')+'?'))return;allow_external=true;cloud_consent=Object.fromEntries(cloud.map(p=>[p.id,p.revision]));}
    ensureCurrent(m);
  }
  state.job={material_id:m.id,status:'queued'};renderChrome();
  try{state.job=await api('/api/materials/'+m.id+'/jobs','POST',{revision:m.revision,task,allow_external,cloud_consent,...(item?{item}:{})});toast(task==='prepare'?'Готовим материал…':task==='research'?'Ищем источник…':'Проверяем основания…');renderChrome();pollJob();}
  catch(error){state.job=null;renderChrome();throw error;}
}
let jobFails=0;
async function adoptFresh(materialId,given){
  const fresh=given||await api('/api/materials/'+materialId),r=recordFor(fresh);
  await r.saver?.cancel();r.saved=structuredClone(fresh);r.material=structuredClone(fresh);r.draftState=null;r.restoredAt=null;makeSaver(r);
  state.job=null;
  if(state.current?.id===fresh.id){state.current=r.material;withEditorQuiet(()=>{window.WordEditor.applyExternal(pick(fresh,['body','kk_body','en_body','review_base']));window.WordEditor.markSaved(fresh);});setHeaderValues(fresh);renderChrome();if(fresh.pick)renderEditorArgs(fresh);else{state.panel=true;renderEvidence();}}
  await refresh();return fresh;
}
async function pollJob(){
  if(!state.job?.id)return;const id=state.job.id,materialId=state.job.material_id;
  try{
    const job=await api('/api/jobs/'+id);if(state.job?.id!==id){jobFails=0;return;}jobFails=0;
    if(['done','failed'].includes(job.status)){
      const fresh=await adoptFresh(job.material_id);
      if(job.status==='failed')toast(job.error,true);else if(['rephrase','arguments'].includes(job.task))toast(job.task==='arguments'?'Доводы проверены':'Текст переформулирован');else toast(fresh.status==='ready_for_review'?'Материал готов к вашему решению':'Проверка завершена. Посмотрите замечания.');
    }else{state.job.message=job.message||'';renderChrome();setTimeout(pollJob,1500);}
  }catch(error){
    if(state.job?.id!==id){jobFails=0;return;}
    if(error.status===404){jobFails=0;try{await adoptFresh(materialId);}catch(e){state.job=null;renderChrome();toast(e.message,true);}return;}
    if(error.network||error.status>=500){
      if(jobFails===0)toast('Нет связи с редакцией. Повторяем проверку задания…',true);
      setTimeout(pollJob,[1500,3000,6000][jobFails]??10000);jobFails++;return;
    }
    jobFails=0;state.job=null;renderChrome();toast(error.message,true);
  }
}
async function sha256hex(text){const d=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text));return [...new Uint8Array(d)].map(b=>b.toString(16).padStart(2,'0')).join('');}
async function renderEditorArgs(m){
  const box=$('#editor-args');if(!box)return;const a=m.pick?.arguments;
  if(!a||!a.items||state.argsHidden===m.id+':'+a.checked_at){box.hidden=true;return;}
  if(await sha256hex(m.body)!==a.body_sha||!$('#editor-args')){box.hidden=true;return;}
  box.hidden=false;box.className='';box.innerHTML=window.argsPanelHtml(a,'id="args-apply-button"','id="args-hide-button"');
}
async function startPickJob(path,extra={}){
  if(state.job){toast('Дождитесь текущего этапа',true);return;}
  const m=await save();ensureCurrent(m);
  state.job={material_id:m.id,status:'queued'};renderChrome();
  try{state.job=await api('/api/picks/'+encodeURIComponent(m.id)+'/'+path,'POST',{revision:m.revision,...extra});renderChrome();pollJob();}
  catch(error){state.job=null;renderChrome();throw error;}
}
async function resolveDecision(item,action){
  if(state.job||state.resolving){toast('Дождитесь текущего этапа',true);return;}
  const m=await save();ensureCurrent(m);
  if(action==='research'){await startJob('research',item);return;}
  // One decision at a time: the editor and the list stay locked until the server answers.
  const send=async()=>{if(state.resolving)return;state.resolving=true;renderChrome();
    try{const fresh=await api('/api/materials/'+m.id+'/resolve','POST',{revision:m.revision,item,action});await adoptFresh(fresh.id,fresh);}
    finally{state.resolving=false;renderChrome();}};
  if(action==='responsibility'){modal('Моё утверждение','<p>Будет опубликовано как ваше утверждение без ссылки на первоисточник.</p>',send,'Подтвердить');return;}
  await send();
}
async function review(action){
  const m=await save();ensureCurrent(m);
  modal(action==='approve'?'Одобрить сохранённую версию?':action==='revise'?'Вернуть на доработку':action==='reject'?'Отклонить материал':'Отложить материал','<p>'+esc(action==='approve'?'Одобрение относится к версии '+m.revision+'. Публичная публикация не выполняется.':'Добавьте причину: она сохранится в истории материала.')+'</p><label for="review-note">Комментарий</label><textarea id="review-note" name="note"></textarea>',async f=>{
    state.current=await api('/api/materials/'+m.id+'/review','POST',{revision:m.revision,action,note:f.get('note')});state.dirty=false;renderDocument();await refresh();toast(action==='approve'?'Текст одобрен':'Решение сохранено');
  },action==='approve'?'Одобрить текст':'Сохранить решение');
}
function closeHistoryPanel(returnChoice=false){
  clearTimeout(historyTimer);
  if(!historyPanel)return;
  const old=historyPanel;historyPanel=null;old.comparison?.destroy();old.node.remove();
  $('#workspace').classList.remove('has-history');
  if(state.panel&&state.current)$('#evidence-panel').hidden=false;
  if(returnChoice)old.onClose?.();
}
function openHistoryPanel(record,rows,options={}){
  closeHistoryPanel();
  const node=document.createElement('aside');node.id='history-panel';node.className='history-panel';node.setAttribute('aria-label','История материала');
  $('#workspace').appendChild(node);$('#workspace').classList.add('has-history');$('#evidence-panel').hidden=true;
  const panel={record,rows,node,selected:null,comparison:null,...options};historyPanel=panel;
  const actions={created:'Создано',edited:'Правка',review:'Правки',prepared:'Подготовлено',checked:'Проверка',languages_updated:'Добавлена казахская версия',approve:'Одобрено',revise:'На доработку',defer:'Отложено',reject:'Отклонено',draft:'Несохранённый черновик',archived:'В архив',restored:'Возвращён из архива'};
  node.innerHTML='<div class="evidence-heading"><h2>'+(panel.conflict?'Сравнение черновика':'История')+'</h2><button id="history-close" aria-label="Закрыть историю">×</button></div><div class="history-versions">'+rows.slice().sort((a,b)=>b.revision-a.revision).map(row=>'<button type="button" data-history-version="'+row.revision+'">Версия '+row.revision+' · '+esc(actions[row.action]||'Изменение')+' · '+stamp(row.created_at)+'</button>').join('')+'</div><div id="history-comparison"></div>';
  $('#history-close',node).onclick=()=>closeHistoryPanel(true);
  $$('[data-history-version]',node).forEach(button=>button.onclick=()=>selectHistoryVersion(panel,rows.find(row=>row.revision===Number(button.dataset.historyVersion))));
  selectHistoryVersion(panel,rows.slice().sort((a,b)=>b.revision-a.revision)[0]);
}
function selectHistoryVersion(panel,row){
  if(!row||historyPanel!==panel||state.current?.id!==panel.record.id)return;
  capture();panel.comparison?.destroy();panel.selected=row;
  const field=languages[state.lang].field,current=window.WordEditor.getTexts()[field],past=row.snapshot[field]||'',lang=state.lang;
  $$('[data-history-version]',panel.node).forEach(b=>b.setAttribute('aria-pressed',String(Number(b.dataset.historyVersion)===row.revision)));
  const area=$('#history-comparison',panel.node),m=panel.record.material;
  area.innerHTML='<p class="field-help">'+esc(languages[lang].label)+' · '+(panel.conflict?'Черновик → сохранённая версия':'Было в версии '+row.revision+' → текущий текст')+'</p>'+['title','angle'].map(k=>'<div class="history-header-compare"><strong>'+(k==='title'?'Заголовок':'Авторский угол')+'</strong><small>Было</small><p>'+esc(row.snapshot[k]||'')+'</p><small>Стало</small><p>'+esc(m[k]||'')+'</p></div>').join('')+'<div class="history-text"></div><div class="history-hunks"></div>'+(panel.conflict?'':'<button type="button" id="history-restore-all">Вернуть всю версию</button><p class="field-help">Текст можно отменить через ⌘Z. Основания возвращаются с подтверждением; их можно сохранить или выбросить вместе с черновиком.</p>');
  panel.comparison=window.WordEditor.compareView($('.history-text',area),past,current);
  const list=$('.history-hunks',area);
  if(!panel.comparison.hunks.length)list.textContent='Тексты совпадают';
  else if(!panel.conflict)panel.comparison.hunks.forEach((h,i)=>{
    const b=document.createElement('button');b.type='button';b.dataset.historyRestoreHunk=String(i);b.textContent='Вернуть этот фрагмент · '+(i+1);
    b.onclick=()=>{try{
      if(historyPanel!==panel||state.current?.id!==panel.record.id||state.lang!==lang)throw Error('Выбран другой материал или язык. Откройте сравнение заново.');
      if(panel.record.material.archived_at)throw Error('Материал в архиве');window.WordEditor.restoreFragment(past,current,h);selectHistoryVersion(panel,row);
      toast('Фрагмент возвращён в черновик');
    }catch(e){toast(e.message,true);selectHistoryVersion(panel,row);}};list.appendChild(b);
  });
  $$('[data-history-restore-hunk],#history-restore-all',area).forEach(b=>{b.disabled=Boolean(m.archived_at);});
  if(!panel.conflict)$('#history-restore-all',area).onclick=()=>{
    try{
      if(panel.record.material.archived_at)throw Error('Материал в архиве');
      if(historyPanel!==panel||state.current?.id!==panel.record.id||state.lang!==lang||panel.record.loading||jobForCurrent())throw Error('Редактор изменился. Откройте сравнение заново.');
      capture();const m=panel.record.material,before=window.WordEditor.getTexts(),basis=window.WordEditor.getReviewBase();
      const sourceFields=['sources','claims','notes'];
      const headerFields=['title','angle','category'],saved=panel.record.saved;
      const unsaved=headerFields.filter(k=>(m[k]??'')!==(saved[k]??'')&&(m[k]??'')!==(row.snapshot[k]??''));
      const keepHeader=unsaved.length>0&&!confirm('Заменить несохранённые заголовок, угол и направление значениями этой версии?');
      const changed=sourceFields.some(k=>!same(m[k],row.snapshot[k]));
      const restoreEvidence=changed&&confirm('Восстановить текст и основания этой версии? Потребуется новая проверка.\n\nОК — вернуть также основания. Отмена — вернуть только текст.');
      const payload={...pick(row.snapshot,['body','kk_body','en_body']),review_base:basis??before};
      window.WordEditor.applyExternal(payload);
      for(const k of headerFields)if(!(keepHeader&&unsaved.includes(k)))m[k]=row.snapshot[k]??'';
      if(restoreEvidence)for(const k of sourceFields)m[k]=structuredClone(row.snapshot[k]??(k==='notes'?'':[]));
      setHeaderValues(m);markDirty();renderEvidence();$('#evidence-panel').hidden=true;
      selectHistoryVersion(panel,row);toast('Версия возвращена в черновик. Нажмите «Сохранить».');
    }catch(e){toast(e.message,true);}
  };
}
async function showHistory(){
  const r=currentRecord();if(!r||r.loading){toast('Дождитесь загрузки черновика',true);return;}
  capture();const id=r.id,rows=await api('/api/materials/'+id+'/history');
  if(state.current?.id!==id)return;
  openHistoryPanel(r,rows);
}

async function exportMaterial(){
  await save();const result=await api('/api/materials/'+state.current.id+'/export');
  const url=URL.createObjectURL(new Blob([result.text],{type:'text/markdown;charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download=result.filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
}
async function loadDemo(){
  if(!canLeave())return;const m=await api('/api/demo','POST',{});recordFor(m).loaded=true;
  state.current=m;state.dirty=false;state.panel=true;state.lang='ru';await showView('library',true);renderDocument();await refresh();toast('Открыт вымышленный учебный материал');
}
const settingsViews=['operations','settings','research','policy'];
async function showView(view,force=false){
  if(!force&&!canLeave())return;
  closeHistoryPanel();
  if(state.dirty){state.dirty=false;state.current=null;}window.releaseDirty=false;
  // Меню из 5 разделов (06.12.2026): «Сегодня» вошло в «Публикации», «На проверке» — вкладка библиотеки,
  // «Площадки», «Поиск тем» и указания к текстам — вкладки «Настроек».
  if(view==='overview')view='publishing';
  if(view==='review'){view='library';state.libTab='review';}
  const tab=settingsViews.includes(view)?view:null;
  if(view==='policy')view='operations';
  state.view=view;const navView=tab?'settings':view;
  $$('[data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===navView));
  $('#view-name').textContent={picks:'Подборка',personal:'Личное',library:'Библиотека',projects:'Проекты',publishing:'Публикации',settings:'Настройки',operations:'Настройки',research:'Настройки'}[view];
  $('#settings-tabs').hidden=!tab;$$('[data-tab-view]').forEach(b=>b.classList.toggle('active',b.dataset.tabView===tab));
  $('#operations-view').classList.toggle('only-policy',tab==='policy');$('#operations-view').classList.toggle('no-policy',tab==='operations');
  $('#workspace').hidden=view!=='library';$('#research-view').hidden=view!=='research';$('#settings-view').hidden=view!=='settings';
  for(const name of ['overview','operations','projects','picks','personal'])$('#'+name+'-view').hidden=view!==name;
  $('#publishing-view').hidden=$('#publishing-balance').hidden=view!=='publishing';
  if(view==='picks')await renderPicks();else if(view==='personal')await renderPersonal();else if(view==='projects')await renderProjects();else if(view==='publishing'){await renderPlan();await renderPublishingBalance();}else if(view==='operations')await renderOperations();else if(view==='settings')await renderSettings();else if(view==='research')await renderResearch();else{renderList();const first=(state.visible||[])[0];if(state.current&&!(state.visible||[]).some(m=>m.id===state.current.id)&&!state.dirty)state.current=null;if(!state.current&&first)await selectMaterial(first.id);}
}
async function renderPublishingBalance(){
  const d=await api('/api/dashboard');if(state.view!=='publishing')return;
  $('#publishing-balance').innerHTML='<h2>Баланс за '+d.balance.days+' дней</h2><table class="balance-table"><thead><tr><th>Направление</th><th>Подготовлено</th><th>Одобрено</th><th>Опубликовано</th></tr></thead><tbody>'+Object.entries(categories).map(([k,n])=>'<tr><td>'+esc(n)+'</td><td>'+d.balance.prepared[k]+'</td><td>'+d.balance.approved[k]+'</td><td>'+d.balance.published[k]+'</td></tr>').join('')+'</tbody></table>';
}
async function renderSettings(){
  state.config=await api('/api/config');const c=state.config,profiles=c.providers||[];
  const options='<option value="">Не выбрана</option>'+profiles.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+(p.kind==='cloud'?' (облако)':' (локально)')+'</option>').join('');
  const screenOptions='<option value="">Не отбирать</option>'+options.slice(options.indexOf('</option>')+9);
  $('#settings-view').innerHTML='<h1>Модели и источники</h1><p>Для подготовки и проверки можно выбрать разные модели. Перед передачей материала в облако редакция запросит ваше разрешение.</p><div class="provider-heading"><h2>Подключения</h2><button id="add-provider" class="primary">Добавить модель</button></div><p class="field-help">Ключи сохраняются в связке ключей macOS. В базе материалов и экспорте их нет. Сохранённый ключ не показывается повторно.</p><div class="provider-list">'+(profiles.length?profiles.map(p=>'<article class="provider-row"><div><strong>'+esc(p.name)+'</strong><small>'+esc(p.kind==='cloud'?'Облачная модель':'Локальная модель')+' · '+esc(p.model||'Модель не указана')+'</small><small>'+esc(p.base_url||'Адрес API ещё не указан')+'</small><small>'+esc(p.key_present?'Ключ сохранён в macOS':'Ключ не задан')+'</small></div><button data-edit-provider="'+esc(p.id)+'">Изменить</button></article>').join(''):'<p class="field-help">Добавьте локальную модель или облачный API.</p>')+'</div><form id="settings-form" class="settings-form"><h2>Кто готовит и проверяет</h2><label for="prepare-provider">Подготовка публикации</label><select id="prepare-provider" name="prepare">'+options+'</select><label for="review-provider">Проверка публикации</label><select id="review-provider" name="review">'+options+'</select><label for="search-provider">Поиск в интернете, выбор источников и тем</label><select id="search-provider" name="search">'+options+'</select><p class="field-help">Если модель поиска не выбрана, ищет модель подготовки.</p><label for="screen-provider">Отбор тем в «Поиске тем»</label><select id="screen-provider" name="screen">'+screenOptions+'</select><p class="field-help">Модель читает заголовки новых тем и названия источников и откладывает не ваши темы в «Отсеяно моделью». Выбор облачной модели разрешает отправлять ей заголовки в фоне. Достаточно Claude Haiku.</p><label for="reels-provider">Модель для Reels</label><select id="reels-provider" name="reels">'+options+'</select><p class="field-help">Пишет сценарии коротких роликов. Если не выбрана, пишет модель подготовки.</p><p class="field-help">Запросы выполняются последовательно. Выбор профиля не запускает и не скачивает модель.</p><label for="feeds">Источники: RSS / Atom и новостные страницы</label><textarea id="feeds" name="feeds" placeholder="Один адрес источника на строку">'+esc(c.feeds.join('\n'))+'</textarea><p class="field-help">Каталог обновляется автоматически. Можно вставлять адреса, маркированные списки и ссылки Markdown; подробные статусы — в «Поиске тем».</p><button type="submit" class="primary">Сохранить настройки</button></form>';
  $('#settings-view').insertAdjacentHTML('beforeend','<div class="operations-link"><h2>Расписание и распространение</h2><p>Время подготовки, редакционные правила и прямые подключения площадок.</p><button id="open-operations">Настроить работу редакции</button></div>');$('#open-operations').onclick=()=>showView('operations');if(typeof reelVoiceSettings==='function')reelVoiceSettings();
  $('#prepare-provider').value=c.roles.prepare||'';$('#review-provider').value=c.roles.review||'';$('#search-provider').value=c.roles.search||'';$('#screen-provider').value=c.roles.screen||'';$('#reels-provider').value=c.roles.reels||'';
  $('#add-provider').onclick=()=>providerDialog();
  $$('[data-edit-provider]').forEach(b=>b.onclick=()=>providerDialog(profiles.find(p=>p.id===b.dataset.editProvider)));
  $('#settings-form').onsubmit=async e=>{e.preventDefault();const f=new FormData(e.target);try{await api('/api/config','POST',{roles:{prepare:f.get('prepare'),review:f.get('review'),search:f.get('search'),screen:f.get('screen'),reels:f.get('reels')},feeds:f.get('feeds').split('\n').map(s=>s.trim()).filter(Boolean)});toast('Настройки сохранены');}catch(error){toast(error.message,true);}};
}
function providerDialog(profile=null){
  const p=profile||{name:'',kind:'cloud',base_url:'',model:'',key_present:false,web_search:'responses'};
  modal(profile?'Подключение модели':'Добавить модель','<label for="provider-name">Название</label><input id="provider-name" name="name" required value="'+esc(p.name)+'" placeholder="Как назвать подключение"><label for="provider-kind">Где работает модель</label><select id="provider-kind" name="kind"><option value="local">Локально на этом компьютере</option><option value="cloud">Облачный API</option></select><label for="provider-url">Базовый адрес API</label><input id="provider-url" name="base_url" type="url" value="'+esc(p.base_url)+'" placeholder="https://…/v1"><p class="field-help">Поддерживаются обычный API диалоговых моделей, Responses API и родной Claude API. Для облачного подключения обязателен HTTPS.</p><label for="provider-model">Идентификатор модели</label><input id="provider-model" name="model" value="'+esc(p.model)+'" placeholder="Имя, которое принимает сервер"><label for="provider-key">API-ключ</label><input id="provider-key" name="api_key" type="password" autocomplete="new-password" spellcheck="false" placeholder="'+(p.key_present?'Ключ сохранён. Пустое поле оставит его прежним.':'Можно добавить позже')+'"><p class="field-help">Ключ передаётся в связку ключей macOS и не включается в материал. macOS может запросить разрешение на доступ.</p>'+(p.key_present?'<button type="button" id="remove-provider-key" class="text-button danger">Удалить сохранённый ключ</button>':''),async f=>{
    const payload={...Object.fromEntries(f),local_runtime:f.has('local_runtime')?((()=>{try{return new URL(f.get('base_url')).port==='8004'?'omlx':'flash_next';}catch{return 'flash_next';}})()):''};if(profile)payload.id=p.id;
    const draft=new FormData($('#settings-form'));await api('/api/providers','POST',payload);$('#provider-key').value='';await renderSettings();restoreSettingsDraft(draft);toast('Подключение сохранено');
  });
  $('#provider-kind').value=p.kind;
  $('#provider-model').insertAdjacentHTML('afterend','<label for="provider-web-search">Интернет-поиск для проектов</label><select id="provider-web-search" name="web_search"><option value="none">Только подготовка текста</option><option value="responses">Responses API: самостоятельный поиск и проверка</option><option value="anthropic">Claude API: самостоятельный поиск и проверка</option></select><p class="field-help">Для проекта под ключ нужен Claude API или облачный Responses API с поддержкой интернет-поиска. Он используется для поиска, написания и проверки. Поиск может оплачиваться провайдером отдельно.</p>');
  $('#provider-web-search').value=p.web_search||'none';$('#provider-kind').addEventListener('change',()=>{if($('#provider-kind').value==='local')$('#provider-web-search').value='none';});$('#provider-url').addEventListener('input',()=>{try{if(new URL($('#provider-url').value).hostname==='api.anthropic.com'&&$('#provider-kind').value==='cloud')$('#provider-web-search').value='anthropic';}catch{}});
  $('#provider-model').insertAdjacentHTML('afterend','<label class="runtime-choice"><input type="checkbox" name="local_runtime" '+(p.local_runtime?'checked':'')+'>Поднимать локальную модель штатным запуском на время задания</label><p class="field-help">Только для существующего локального API: oMLX (Qwen4) на порту 8004 или Flash-Next на порту 8002. Сохраняются защита памяти и проверка занятости; новые модели не скачиваются.</p>');
  if(p.key_present)$('#remove-provider-key').onclick=async()=>{if(!confirm('Удалить ключ этого подключения из связки ключей macOS?'))return;try{const draft=new FormData($('#settings-form'));await api('/api/providers/'+p.id+'/key','DELETE',{});$('#modal').close();await renderSettings();restoreSettingsDraft(draft);toast('Ключ удалён');}catch(e){toast(e.message,true);}};
}
function restoreSettingsDraft(draft){for(const key of ['prepare','review','search','screen','reels','feeds']){const field=$('#settings-form [name="'+key+'"]');if(field)field.value=draft.get(key)||'';}}
function renderDailyPanel(job){
  const panel=$('#daily-panel');if(!panel)return;
  const active=['queued','running'].includes(job.status);
  const heading=active?'Готовим выпуск':job.material_id?'Черновик выпуска':job.status==='done'?'Результат поиска':'Выпуск на проверку автору';
  panel.innerHTML='<div class="daily-heading"><div><h2>'+esc(heading)+'</h2><p>'+esc(job.status==='failed'?job.error:job.message||'Поиск темы, чтение оснований и черновик на русском, казахском и английском.')+'</p></div><span class="daily-languages">РУС / КАЗ / АНГЛ</span></div><div class="daily-actions">'+
    (!job.material_id?'<button id="daily-start" class="primary" '+(active?'disabled':'')+'>'+(active?'Подготовка выполняется':job.status==='done'?'Проверить ещё раз':'Подготовить выпуск')+'</button>':'<button id="daily-open" class="primary">Открыть черновик</button>')+
    '<small>Публикация выполняется только после отдельного решения автора.</small></div>'+
    (job.limitations?.length?'<details class="daily-limitations"><summary>Ограничения проверки</summary>'+job.limitations.map(s=>'<p>'+esc(s)+'</p>').join('')+'</details>':'');
  if($('#daily-start'))$('#daily-start').onclick=()=>startDaily(job.status==='done'||job.status==='failed');
  if($('#daily-open'))$('#daily-open').onclick=async()=>{try{if(state.dirty){toast('Сначала сохраните текущие правки',true);return;}await refresh();await showView('library',true);await selectMaterial(job.material_id);state.panel=true;renderEvidence();}catch(e){toast(e.message,true);}};
  if(active&&state.dailyJob!==job.id){state.dailyJob=job.id;pollDaily();}
}
async function startDaily(force=false){
  const button=$('#daily-start');if(button)button.disabled=true;
  try{
    const config=await api('/api/config');
    const cloud=cloudTargets(config);
    let allow_external=false,cloud_consent={};
    if(cloud.length){if(!confirm('Для подготовки выпуска передать выбранные публичные статьи и их источники в облако: '+cloud.map(p=>p.name).join(', ')+'? Редакционные инструкции также передаются. Личные материалы библиотеки в этот поиск не включаются.'))return;allow_external=true;cloud_consent=Object.fromEntries(cloud.map(p=>[p.id,p.revision]));}
    const job=await api('/api/daily','POST',{allow_external,force,cloud_consent});
    renderDailyPanel(job);
  }catch(e){toast(e.message,true);}finally{if(button?.isConnected&&!state.dailyJob)button.disabled=false;}
}
async function pollDaily(){
  const id=state.dailyJob;if(!id)return;
  try{
    const job=await api('/api/jobs/'+id);if(state.dailyJob!==id)return;state.dailyPollErrors=0;
    if(['done','failed'].includes(job.status)){state.dailyJob=null;await refresh();renderDailyPanel(job);toast(job.status==='failed'?job.error:job.message,job.status==='failed');}
    else{renderDailyPanel(job);setTimeout(pollDaily,1500);}
  }catch(e){
    if(state.dailyJob!==id)return;
    state.dailyPollErrors=(state.dailyPollErrors||0)+1;
    if(state.dailyPollErrors===1)toast(e.message,true);
    if(state.dailyPollErrors<3)setTimeout(pollDaily,3000);
    else if($('#daily-panel')&&!$('#daily-reconnect')){
      const button=document.createElement('button');button.id='daily-reconnect';button.textContent='Обновить состояние';
      button.onclick=()=>{state.dailyPollErrors=0;button.remove();pollDaily();};$('#daily-panel').append(button);
    }
  }
}

let researchTimer,researchRejected=false,researchScreened=false;
async function renderResearch(result){
  clearTimeout(researchTimer);
  result=result||await api('/api/research');
  if(state.view!=='research')return;
  const rows=result.sources||[],active=rows.filter(r=>r.enabled&&r.kind!=='reference'),read=rows.filter(r=>r.status==='read');
  const all=researchRejected?(result.rejected_candidates||[]):researchScreened?(result.screened_out||[]):(result.candidates||[]),visible=all.slice(0,180),screen=result.screen_worker||{};
  const health={pending:'Ещё не проверен',read:'Прочитан',unread:'Недоступен',empty:'Нет доступных записей',invalid:'Неверный адрес',reference:'Справочная база'};
  $('#research-view').innerHTML='<h1>Что заслуживает разбора?</h1><p>Автономный обход публичных RSS и новостных страниц. Каждые 30 минут — следующие 24 источника; до четырёх запросов одновременно. Черновик готовится по отдельному расписанию и проходит проверку автора.</p><div class="work-summary"><div><strong>'+rows.length+'</strong><span>источников в каталоге</span></div><div><strong>'+read.length+'</strong><span>успешно прочитано</span></div><div><strong>'+all.length+'</strong><span>'+(researchRejected?'отброшенных тем':researchScreened?'тем отсеяно моделью':'тем на выбор')+'</span></div></div><div id="daily-panel" class="daily-panel"></div><div class="research-toolbar"><button id="discover-button" '+(result.worker?.running?'disabled':'')+'>'+(result.worker?.running?'Идёт фоновый обход…':'Проверить весь каталог')+'</button><button id="add-sources">Добавить источники</button><button id="research-settings">Модели и настройки</button></div><p class="field-help">'+active.length+' источников включено для поиска. Дата страницы не подменяется датой обнаружения. Старые темы сохраняются отдельно от свежих новостей.</p>'+(result.translation_worker?.error?'<p class="finding">'+esc(russianMessage(result.translation_worker.error))+'</p>':'')+'<label for="topic-filter">Фильтр тем</label><input id="topic-filter" type="search" placeholder="Данные, налоги, ИИ, договор…"><div id="topic-list" class="research-result"></div><details class="coverage"><summary>Каталог и состояние каждого источника</summary><p>Справочные базы используются для проверки конкретных документов. Ошибки сайта не удаляют ранее найденные темы.</p>'+rows.map(r=>'<article class="source-health"><label><input type="checkbox" data-toggle-source="'+esc(r.id)+'" '+(r.enabled?'checked':'')+' '+(r.status==='invalid'?'disabled':'')+'> <strong>'+esc(r.name)+'</strong></label><small>'+esc(categories[r.stream]||'Другое направление')+' · '+esc(countries[r.jurisdiction]||'Другая юрисдикция')+' · '+esc(sourceTypes[r.kind]||'Другой источник')+'</small><a href="'+esc(safeLink(r.url))+'" target="_blank" rel="noopener noreferrer">'+esc(r.url)+'</a><p>'+esc(r.kind==='reference'?'Справочная база':health[r.status]||'Неизвестное состояние')+' · '+r.count+' записей</p>'+(r.error?'<p class="field-help">'+esc(sourceError(r.error))+'</p>':'')+(r.note?'<p class="field-help">'+esc(r.note)+'</p>':'')+'<small>Последнее успешное чтение: '+esc(r.last_success_at?fullStamp(r.last_success_at):'пока нет')+'</small></article>').join('')+'</details>';
  $('#topic-filter').insertAdjacentHTML('beforebegin','<div class="topic-modes"><button id="show-rejected" class="text-button">'+(researchRejected?'Показать новые темы':'Отброшенные темы: '+(result.rejected_candidates||[]).length)+'</button>'+(result.screen_enabled||(result.screened_out||[]).length?'<button id="show-screened" class="text-button">'+(researchScreened?'Показать новые темы':'Отсеяно моделью: '+(result.screened_out||[]).length)+'</button>':'')+'</div>'+(result.screen_enabled?'<p class="field-help">'+esc(screen.running?'Модель отбирает новые темы…':screen.error?russianMessage(screen.error):(result.candidates||[]).some(c=>c.screen_fit==='pending')?'Новые темы ждут отбора моделью.':'Все темы отобраны моделью. Подходящие стоят первыми.')+'</p>':''));
  $('#show-rejected').onclick=()=>{researchRejected=!researchRejected;researchScreened=false;renderResearch(result).catch(e=>toast(e.message,true));};
  if($('#show-screened'))$('#show-screened').onclick=()=>{researchScreened=!researchScreened;researchRejected=false;renderResearch(result).catch(e=>toast(e.message,true));};
  function topics(){
    const needle=$('#topic-filter').value.toLocaleLowerCase(),chosen=all.filter(c=>!needle||(c.title+' '+(c.title_ru||'')+' '+c.source_name).toLocaleLowerCase().includes(needle)).slice(0,180);
    $('#topic-list').innerHTML=chosen.length?chosen.map(c=>'<article class="candidate"><h3>'+esc(c.title_ru||(c.translation_status==='original'||(!c.translation_status&&/[А-Яа-яЁё]/.test(c.title)&&!/[ӘҒҚҢӨҰҮҺІәғқңөұүһі]/.test(c.title))?c.title:c.translation_status==='failed'?'Название пока не переведено':'Перевод названия готовится'))+'</h3>'+(c.translation_status&&c.translation_status!=='original'||c.title_ru&&c.title_ru!==c.title||!/[А-Яа-яЁё]/.test(c.title)?'<details class="original-headline"><summary>Оригинальное название</summary><p>'+esc(c.title_original||c.title)+'</p></details>':'')+'<small>'+esc(c.source_name||c.feed||'Источник')+' · '+esc(c.freshness==='in_window'?'В новостном окне':c.freshness==='archive'?'Архивная тема — проверить актуальность':'Дата не подтверждена')+'</small>'+(c.screen_reason&&!researchRejected?'<small class="screen-note'+(c.screen_fit==='strong'?' strong':'')+'">'+esc((c.screen_fit==='strong'&&!c.screen_by_author?'По вашей теме: ':c.screen_fit==='no'?'Отсеяно: ':'')+c.screen_reason)+'</small>':'')+'<a href="'+esc(safeLink(c.url))+'" target="_blank" rel="noopener noreferrer">Открыть материал</a> <button data-read-url="'+esc(c.url)+'">Читать с переводом</button> '+(researchRejected?'<button data-restore-topic="'+esc(c.url)+'">Вернуть в поиск</button>':researchScreened?'<button data-keep-topic="'+esc(c.url)+'">Вернуть в поиск</button> <button class="text-button" data-reject-topic="'+esc(c.url)+'">Отбросить</button>':'<button class="primary" data-topic-url="'+esc(c.url)+'">Взять в работу</button> <button class="text-button" data-reject-topic="'+esc(c.url)+'">Отбросить</button>')+'</article>').join(''):'<p>'+(researchRejected?'Нет отброшенных тем.':researchScreened?'Модель пока ничего не отсеяла.':'Подходящих тем пока нет. Банк пополняется при успешном чтении источников.')+'</p>';
    $$('[data-topic-url]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{await openProjectBrief(all.find(c=>c.url===b.dataset.topicUrl));}catch(e){toast(e.message,true);}finally{b.disabled=false;}});
    for(const [attribute,action] of [['rejectTopic','reject'],['restoreTopic','restore']])$$('[data-'+(action==='reject'?'reject-topic':'restore-topic')+']').forEach(b=>b.onclick=async()=>{b.disabled=true;try{await api('/api/topic-decisions','POST',{url:b.dataset[attribute],action});await renderResearch();toast(action==='reject'?'Тема отброшена. Её можно вернуть из списка отброшенных.':'Тема возвращена в поиск');}catch(e){toast(e.message,true);b.disabled=false;}});
    $$('[data-keep-topic]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{await api('/api/topic-screening','POST',{url:b.dataset.keepTopic,action:'keep'});await renderResearch();toast('Тема возвращена в поиск. Модель её больше не отсеет.');}catch(e){toast(e.message,true);b.disabled=false;}});
  }
  topics();$('#topic-filter').oninput=topics;$('#topic-list').addEventListener('click',async e=>{const b=e.target.closest('[data-read-url]');if(!b)return;b.disabled=true;try{await launchReader(()=>api('/api/reader','POST',{url:b.dataset.readUrl}));}catch(err){toast(err.message,true);}finally{b.disabled=false;}});
  $('#discover-button').onclick=async e=>{e.target.disabled=true;try{await renderResearch(await api('/api/research','POST',{full:true}));toast('Обход запущен в фоне; можно продолжать работу');}catch(error){toast(error.message,true);e.target.disabled=false;}};
  $('#research-settings').onclick=()=>showView('settings');
  $('#add-sources').onclick=()=>modal('Добавить публичные источники','<label for="new-sources">Ссылки по одной на строку</label><textarea id="new-sources" name="sources" rows="8" required placeholder="https://example.org/news/"></textarea><p>Поддерживаются RSS/Atom, страницы новостей и списки со ссылками. Закрытые и локальные адреса не читаются.</p>',async f=>{await api('/api/sources','POST',{sources:f.get('sources')});await renderResearch();},'Добавить');
  $$('[data-toggle-source]').forEach(b=>b.onchange=async()=>{try{await api('/api/sources/'+b.dataset.toggleSource,'PATCH',{enabled:b.checked});}catch(e){b.checked=!b.checked;toast(e.message,true);}});
  renderDailyPanel(await api('/api/daily'));
  if(result.worker?.running||result.translation_worker?.running||screen.running||(result.candidates||[]).some(c=>c.translation_status==='pending'))researchTimer=setTimeout(()=>{if(state.view==='research'&&!$('#modal').open&&!$('#topic-filter')?.value&&!$('.original-headline[open]'))renderResearch().catch(e=>toast(e.message,true));},4000);
}
async function launchReader(load){
 const request=++readerRequestEpoch,view=state.view,selection=state.selection,edit=state.editEpoch,dialog=dialogEpoch,language=state.lang;
 const record=await load();
 if(request!==readerRequestEpoch||view!==state.view||selection!==state.selection||edit!==state.editEpoch||dialog!==dialogEpoch||language!==state.lang||$('#modal').open)return;
 openReader(record);
}
async function readMaterialTranslation(){
 if(state.dirty){toast('Сначала сохраните правки, чтобы перевести именно эту версию',true);return;}
 if(!state.current)return;
 try{await launchReader(()=>api('/api/materials/'+state.current.id+'/translate','POST',{revision:state.current.revision,language:state.lang}));}catch(e){toast(e.message,true);}
}
function openReader(record){
 modal('Оригинал и русский перевод','<p id="reader-status" class="field-help"></p><h3 id="reader-title"></h3><p id="reader-original-title" class="field-help"></p><a id="reader-source" target="_blank" rel="noopener noreferrer">Открыть источник</a><div id="reader-panes"><section><h3>Русский перевод</h3><div id="reader-russian" class="reader-text" lang="ru"></div></section><section><h3>Сохранённый оригинал</h3><div id="reader-original" class="reader-text"></div></section></div><p id="reader-limit" class="field-help"></p><p class="field-help">Перевод выполнен локальной моделью для чтения. Имена, числа и юридически значимые фрагменты сверяйте с оригиналом. Материал библиотеки и одобрения не изменяются.</p><button id="reader-download" type="button">Скачать русский перевод</button><button id="reader-retry" type="button">Повторить перевод</button>',null);
 $('#modal').classList.add('reader-dialog');readerId=record.id;
 function update(data){
  if(readerId!==data.id||!$('#modal').open)return;
  const labels={queued:'Перевод в очереди',running:'Переводим на русский',done:'Перевод готов',failed:'Перевод прерван'};
  $('#reader-status').textContent=(labels[data.status]||'Состояние перевода')+(data.total_parts?' · частей: '+data.completed_parts+' из '+data.total_parts:'')+(data.error?' · '+russianMessage(data.error):'');
  $('#reader-title').textContent=data.title_ru||'Перевод названия готовится';
  $('#reader-original-title').textContent=data.title_original?'Оригинальное название: '+data.title_original:'';
  $('#reader-russian').textContent=data.text_ru||'Русский текст появится по мере перевода.';
  $('#reader-original').textContent=data.text_original||'Читаем исходный материал…';$('#reader-original').lang=['ru','kk','en'].includes(data.source_language)?data.source_language:'und';
  $('#reader-source').hidden=!/^https?:/.test(data.url);$('#reader-source').href=safeLink(data.url);
  $('#reader-limit').textContent=data.is_excerpt?'Переведён фрагмент: '+data.translated_characters+' из '+data.total_characters+' знаков. Полный прочитанный оригинал сохранён.':'';
  $('#reader-download').disabled=!data.text_ru;$('#reader-download').onclick=()=>downloadText({filename:'Перевод-'+data.id.slice(0,8)+'.txt',text:[data.title_ru,data.text_ru].filter(Boolean).join('\n\n')});
  $('#reader-retry').hidden=data.status!=='failed';$('#reader-retry').onclick=async()=>{try{update(await api('/api/reader/'+data.id+'/retry','POST',{}));}catch(e){toast(e.message,true);}};
  if(['queued','running'].includes(data.status)){clearTimeout(readerTimer);readerTimer=setTimeout(async()=>{if(readerId!==data.id||!$('#modal').open)return;try{update(await api('/api/reader/'+data.id));}catch(e){toast(e.message,true);}},1500);}
 }
 update(record);
}
document.addEventListener('click',async e=>{
  const b=e.target.closest('button');if(!b||b.disabled)return;
  try{
    if(b.dataset.open)await selectMaterial(b.dataset.open);
    else if(b.dataset.view)await showView(b.dataset.view);
    else if(b.dataset.tabView)await showView(b.dataset.tabView);
    else if(b.dataset.lang){capture();state.lang=b.dataset.lang;window.WordEditor.switchLanguage(state.lang);renderChrome();if(historyPanel)selectHistoryVersion(historyPanel,historyPanel.selected);}
    else if(b.dataset.rephraseMode){await startPickJob('rephrase',{mode:b.dataset.rephraseMode});toast('Переформулирую…');}
    else if(b.dataset.review)await review(b.dataset.review);
    else if(b.dataset.decisionBulk)await resolveDecision('all_opinions','opinion');
    else if(b.dataset.decisionItem)await resolveDecision(b.dataset.decisionItem,b.dataset.decisionAction);
    else if(b.dataset.editSource!==undefined)sourceDialog(Number(b.dataset.editSource));
    else if(b.dataset.editClaim!==undefined)claimDialog(Number(b.dataset.editClaim));
    else switch(b.id){
      case 'material-variants':window.releaseMaterial=state.current?.id;await showView('publishing');clearTimeout(planState.timer);$('#publishing-view').classList.remove('plan-mode');await renderPublishing();break;
      case 'new-button':case 'empty-new':await newMaterial();break;
      case 'demo-button':case 'empty-demo':await loadDemo();break;
      case 'archive-button':await setArchived(true);break;
      case 'restore-button':await setArchived(false);break;
      case 'save-button':await save();toast('Материал сохранён');break;
      case 'retry-draft':await restoreDraft(currentRecord(),state.selection,state.editEpoch);break;
      case 'discard-draft':await discardDraft();break;
      case 'load-other-draft':await loadOtherDraft();break;
      case 'evidence-button':closeHistoryPanel();capture();state.panel=!state.panel;renderEvidence();b.setAttribute('aria-expanded',state.panel);break;
      case 'close-evidence':state.panel=false;renderEvidence();break;
      case 'add-source':sourceDialog();break;
      case 'add-claim':claimDialog();break;
      case 'rephrase-button':$('#rephrase-group').innerHTML=[['simpler','Проще'],['other','Другой манерой']].map(([k,v])=>'<button data-rephrase-mode="'+k+'">'+v+'</button>').join('')+'<button id="rephrase-close" aria-label="Закрыть">✕</button>';break;
      case 'rephrase-close':$('#rephrase-group').innerHTML='<button id="rephrase-button">Переформулировать</button>';break;
      case 'arguments-button':$('#arguments-group').innerHTML='<button id="arguments-source">По источнику</button><button id="arguments-deep">Расследовать</button><button id="arguments-close" aria-label="Закрыть">✕</button>';break;
      case 'arguments-close':$('#arguments-group').innerHTML='<button id="arguments-button">Проверить доводы</button>';break;
      case 'arguments-source':await startPickJob('arguments');toast('Проверяю доводы…');break;
      case 'arguments-deep':await startPickJob('arguments',{deep:true});toast('Расследую: два прохода поиска, обычно 2–5 минут');break;
      case 'args-hide-button':{const a=state.current?.pick?.arguments;state.argsHidden=state.current.id+':'+a?.checked_at;$('#editor-args').hidden=true;break;}
      case 'args-apply-button':{if(state.job){toast('Дождитесь текущего этапа',true);break;}const m=await save();ensureCurrent(m);const fresh=await api('/api/picks/'+encodeURIComponent(m.id)+'/arguments-apply','POST',{revision:m.revision});await adoptFresh(fresh.id);toast('Исправлено. Перевод обновляется.');break;}
      case 'pick-publish-button':{const m=await save();ensureCurrent(m);await api('/api/picks/'+encodeURIComponent(m.id)+'/publish','POST',{revision:m.revision});await adoptFresh(m.id);renderDocument();toast('Опубликовано');break;}
      case 'prepare-button':await startJob('prepare');break;
      case 'check-button':await startJob('check');break;
      case 'human-check-button':modal('Подтвердить авторскую проверку','<p>Подтвердите, что вы прочитали источники, проверили их актуальность, полноту списка утверждений, обоснованность выводов и согласованность русского, казахского и английского текстов, включая юридическую терминологию.</p><p>Приложение дополнительно сверит наличие цитат и обеих редакций при сравнении. Это действие не публикует материал.</p>',()=>startJob('human_check'),'Я проверил');break;
      case 'history-button':await showHistory();break;
      case 'export-button':await exportMaterial();break;
      case 'cancel-modal':$('#modal').close();break;
    }
  }catch(error){toast(error.message,true);}
});
$('#search').addEventListener('input',renderList);$('#category-filter').addEventListener('change',renderList);
window.addEventListener('resize',sizeTitle);
window.addEventListener('beforeunload',e=>{capture();if(window.releaseDirty||[...editorRecords.values()].some(r=>otherDirty(r)||(draftDirty(r)&&!r.saver?.confirmed()))){e.preventDefault();e.returnValue='';}});
$('#today').textContent=new Date().toLocaleDateString('ru-RU',{day:'numeric',month:'long',year:'numeric',timeZone:'Asia/Almaty'});
function editorReady(){return new Promise(resolve=>{if(window.WordEditor&&window.WordDraft)return resolve();const ready=()=>{if(window.WordEditor&&window.WordDraft){window.removeEventListener('word-editor-ready',ready);window.removeEventListener('word-draft-ready',ready);resolve();}};window.addEventListener('word-editor-ready',ready);window.addEventListener('word-draft-ready',ready);});}
(async()=>{try{const token=new URLSearchParams(location.hash.slice(1)).get('access');if(token){sessionStorage.setItem('editorial_session',token);window.history.replaceState(null,'',location.pathname);await api('/api/session','POST',{token});}api('/api/config').then(c=>{if(c.author_name)$('#brand-owner').textContent=c.author_name;}).catch(()=>{});await editorReady();await refresh();await showView('picks',true);}catch(e){toast(e.message,true);}})();

