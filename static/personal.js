// «Личное»: свои посты. В личный профиль Facebook — полуавтоматом (Graph API туда не публикует):
// «В личный Facebook» копирует текст и открывает Facebook, автор публикует сам и возвращает ссылку.
// На подключённые площадки (Telegram, страница Facebook, Instagram) — только по кнопке «На площадки»,
// сразу, вне графика, и только туда, куда автор отметил. Сами по себе посты отсюда никуда не уходят.
const personalState={data:null,editing:null,editLang:'ru',titles:{},sent:null,confirmDelete:null,lang:{},send:null,coverEdit:null,coverParams:{},coverBusy:null,timer:null,newSeq:0};
const personalCovers=new Map();
const FACEBOOK_URL='https://www.facebook.com/';
const personalNames={telegram:'Telegram',facebook:'Страница Facebook',instagram:'Instagram'};
function personalWhen(iso){try{return new Date(iso).toLocaleString('ru-RU',{day:'numeric',month:'long',hour:'2-digit',minute:'2-digit'});}catch{return iso||'';}}
function personalAll(d){d=d||personalState.data||{};return [...(d.drafts||[]),...(d.published||[]),...(d.series||[]).flatMap(s=>s.posts||[])];}
function personalById(id){return personalAll().find(p=>p.id===id);}
function personalLang(p){return p.kk_text&&personalState.lang[p.id]==='kk'?'kk':'ru';}
function personalText(p){return personalLang(p)==='kk'?p.kk_text:p.text;}
// Своя обложка (файл) меняется вместе с ревизией, нарисованная — с заголовком и раскладкой.
function personalCoverKey(p){return p.cover?p.id+'|'+p.revision:p.id+'|'+p.title+'|'+p.cover_style;}
function personalCover(p){
  if(!p.cover&&!p.cover_style)return '<figure class="pick-cover" data-personal-cover="'+esc(p.id)+'">'+reelSlot('personal',p.id,p.reel)+'</figure>';
  const src=personalCovers.get(personalCoverKey(p)),name=p.cover?'':personalState.data?.covers?.[p.cover_style]||'';
  const edit=p.cover_editable?' · <button type="button" class="text-button" data-personal-cover-edit="'+esc(p.id)+'">Изменить обложку</button>'
    :p.cover_style&&p.status==='draft'&&!p.delivering&&!p.translating?' <button type="button" class="pick-cover-next" data-personal-cover-next="'+esc(p.id)+'">Другая обложка</button>':'';
  return '<figure class="pick-cover" data-personal-cover="'+esc(p.id)+'">'+(src?'<img src="'+esc(src)+'" alt="Обложка поста" data-personal-zoom="1">':'<span class="pick-cover-wait">'+(p.cover?'Загружаю':'Рисую')+' обложку…</span>')+reelSlot('personal',p.id,p.reel)+'<figcaption>Обложка'+(name?' «'+esc(name)+'»':'')+' · <button type="button" class="text-button" data-personal-cover-save="'+esc(p.id)+'">Скачать</button>'+edit+'</figcaption></figure>';
}
function personalCoverForm(p){
  if(personalState.coverEdit!==p.id)return '';
  const c=personalState.coverParams[p.id];
  if(!c)return '<div class="personal-panel"><span class="pick-busy">Читаю параметры обложки…</span></div>';
  const busy=personalState.coverBusy===p.id;
  const field=(k,label,area)=>k in c||k==='line'?'<label>'+label+(area?'<textarea class="personal-cover-field" data-cover-field="'+k+'" rows="2">'+esc(c[k]||'')+'</textarea>':'<input class="personal-cover-field" data-cover-field="'+k+'" value="'+esc(c[k]||'')+'">')+'</label>':'';
  const size=(k,label,lo,hi)=>k in c?'<label>'+label+' <input type="number" class="personal-cover-field" data-cover-field="'+k+'" min="'+lo+'" max="'+hi+'" value="'+esc(c[k])+'"></label>':'';
  const accents=[['hot','оранжевый'],['blue','голубой'],['white','белый']].map(([k,l])=>'<option value="'+k+'"'+(c.accent===k?' selected':'')+'>'+l+'</option>').join('');
  return '<div class="personal-panel personal-cover-form"><strong>Обложка</strong>'
    +field('h1','Заголовок (перенос строки — Enter)',true)+field('hero','Большое число',false)+field('label','Подпись под числом',true)+field('line','Строка внизу',true)
    +'<div class="personal-row">'+size('h1size','Размер заголовка',60,200)+size('hsize','Размер числа',100,420)+'<label>Цвет акцента <select class="personal-cover-field" data-cover-field="accent">'+accents+'</select></label></div>'
    +'<div class="pick-actions"><button type="button" class="primary" data-personal-cover-build="'+esc(p.id)+'"'+(busy?' disabled':'')+'>'+(busy?'Собираю…':'Пересобрать обложку')+'</button><button type="button" data-personal-cover-close="1">Закрыть</button></div>'
    +'<div class="field-help">Прежняя обложка сохраняется рядом. Правки запоминаются и в файлах серии.</div></div>';
}
async function loadPersonalCovers(){
  for(const p of personalAll()){
    const key=personalCoverKey(p);
    if((!p.cover&&!p.cover_style)||personalCovers.has(key))continue;
    try{const r=await api('/api/personal/'+encodeURIComponent(p.id)+'/cover');
      if(!p.cover&&(r.title!==p.title||r.style!==p.cover_style))continue;   // пост успели поправить: перечитает следующая отрисовка
      personalCovers.set(key,r.image);
      const slot=$('[data-personal-cover="'+CSS.escape(p.id)+'"]');if(slot&&state.view==='personal')slot.outerHTML=personalCover(p);}catch{}
  }
}
function personalDownload(dataUrl,name,type){
  const bin=atob(dataUrl.split(',')[1]),bytes=new Uint8Array(bin.length);for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);
  const url=URL.createObjectURL(new Blob([bytes],{type}));const a=document.createElement('a');a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);
}
function personalTranslation(p){
  if(p.translating)return '<div class="pick-deliveries"><span class="pick-busy">Обновляю казахский перевод…</span></div>';
  const t=p.translation;
  if(t?.status==='failed')return '<div class="pick-deliveries"><span class="pick-delivery failed">✕ Казахский перевод не обновился: '+esc(t.error||'')+'</span> <button type="button" class="text-button" data-personal-translate="'+esc(p.id)+'">Повторить</button></div>';
  return '';
}
function personalDeliveries(p){
  const list=Object.entries(p.deliveries||{});
  if(!list.length&&!p.delivering)return '';
  const marks={published:'✓',failed:'✕',unknown:'?',skipped:'—'};
  return '<div class="pick-deliveries">'+(p.delivering?'<span class="pick-busy">Публикую…</span> ':'')+list.map(([k,d])=>'<span class="pick-delivery '+esc(d.status)+'" title="'+esc(d.error||d.account||'')+'">'+(marks[d.status]||'')+' '+esc(personalNames[k]||k)+'</span>'+kkCommentMark(d)+((d.status==='failed'||d.comment?.status==='failed')&&!p.delivering?' <button type="button" class="text-button" data-personal-retry="'+esc(p.id)+'" data-platform="'+esc(k)+'">повторить</button>':'')).join(' ')+'</div>';
}
function personalSendPanel(p){
  if(personalState.send!==p.id)return '';
  const targets=personalState.data?.targets||[];
  if(!targets.length)return '<div class="personal-panel">Площадки не подключены: «Настройки» → «Расписание и площадки».</div>';
  const done=p.deliveries||{};
  const boxes=targets.map(t=>{const d=done[t.platform]?.status,sent=d==='published'||d==='unknown';
    return '<label class="check-label"><input type="checkbox" data-personal-target="'+esc(t.platform)+'"'+(sent?' disabled':' checked')+'> '+esc(personalNames[t.platform]||t.platform)+' · '+esc(t.name)+(sent?' (уже отправлен)':'')+(t.platform==='instagram'&&!p.cover&&!p.title?' (нужен заголовок для обложки)':'')+'</label>';}).join('');
  const kk=p.kk_body?'<div class="personal-row"><span>Язык:</span><label class="check-label"><input type="radio" name="personal-langs-'+esc(p.id)+'" value="ru"'+((p.langs||['ru']).includes('kk')?'':' checked')+'> только русский</label><label class="check-label"><input type="radio" name="personal-langs-'+esc(p.id)+'" value="ru,kk"'+((p.langs||[]).includes('kk')?' checked':'')+'> русский и казахский</label></div>':'';
  return '<div class="personal-panel"><strong>Отправить сейчас, вне графика</strong>'+boxes+kk
    +'<div class="pick-actions"><button type="button" class="primary" data-personal-deliver="'+esc(p.id)+'">Опубликовать</button><button type="button" data-personal-send-close="1">Отмена</button></div>'
    +'<div class="field-help">Уйдёт тем же путём, что и посты «Подборки»: с обложкой'+(p.ai_note?' и строкой об ИИ':'')+'. Повторно на ту же площадку пост не отправляется.</div></div>';
}
// Правка — тем же редактором, что в «Библиотеке» (оформление, эмодзи, отмена, история правок).
function personalEditorDoc(p){return {id:'personal:'+(p?p.id:'new-'+personalState.newSeq),revision:p?p.revision:0,body:p?.body||'',kk_body:p?.kk_body||'',en_body:'',review_base:null};}
function personalEditor(p){
  const kk=personalState.editLang==='kk',t=personalState.titles;
  const tabs=[['ru','RU'],['kk','KK']].map(([k,l])=>'<button type="button" class="pick-lang'+(k===personalState.editLang?' active':'')+'" data-personal-edit-lang="'+k+'">'+l+'</button>').join('');
  return '<article class="pick-card personal-card editing personal-editing" data-personal-card="'+esc(p?p.id:'new')+'"><div class="pick-top"><span class="pick-cat">'+(p?'Правка':'Новый пост')+'</span><div class="pick-langs">'+tabs+'</div></div>'
    +'<input class="pick-title-input" id="personal-edit-title" value="'+esc((kk?t.kk:t.ru)||'')+'" placeholder="'+(kk?'Заголовок на казахском':'Заголовок (можно без него)')+'" aria-label="Заголовок">'
    +'<div id="personal-word-editor" class="personal-word-editor"></div>'
    +(p?.ai_note?'<div class="pick-meta">Строка «При подготовке публикации использован ИИ» добавляется при отправке сама.</div>':'')
    +'<div class="pick-meta">Поправите русский текст — казахский перевод после сохранения обновится сам. Правку на вкладке KK перевод не перезаписывает.</div>'
    +'<div class="pick-meta">Оформление (жирный, списки) видно здесь; в Facebook, Telegram и Instagram пост уходит обычным текстом, эмодзи сохраняются.</div>'
    +'<div class="pick-actions"><button type="button" class="primary" data-personal-save="'+esc(p?p.id:'new')+'">Сохранить</button><button type="button" data-personal-cancel="1">Отмена</button></div></article>';
}
async function personalMountEditor(p){
  if(typeof editorReady==='function')await editorReady();
  const host=$('#personal-word-editor');if(!host||!window.WordEditor)return;
  if(typeof renderedMaterialId!=='undefined')renderedMaterialId=null;   // «Библиотека» смонтирует редактор у себя заново
  window.WordEditor.mount(host,{onChange:()=>{}});
  window.WordEditor.setReadOnly(false);
  window.WordEditor.open(personalEditorDoc(p),personalState.editLang);
}
function personalStartEdit(p){
  personalState.editing=p?p.id:'new';personalState.editLang=p?personalLang(p):'ru';
  if(!p)personalState.newSeq++;
  personalState.titles={ru:p?.title||'',kk:p?.kk_title||''};personalState.sent=null;personalState.send=null;
}
function personalKeepTitle(){const f=$('#personal-edit-title');if(f)personalState.titles[personalState.editLang]=f.value;}
function personalCard(p){
  if(personalState.editing===p.id)return personalEditor(p);
  if(reelEditing('personal',p.id))return reelEditor('personal',p.id,p.reel);
  const id=esc(p.id),published=p.status==='published',busy=p.delivering||p.translating;
  const meta='Личный Facebook: '+(published?'опубликовано '+esc(personalWhen(p.published_at))+(p.url?' · <a href="'+esc(p.url)+'" target="_blank" rel="noopener">пост</a>':' · ссылки нет'):'не опубликовано');
  let actions;
  if(personalState.confirmDelete===p.id)actions='<span class="personal-ask">Удалить пост из редакции?</span><button type="button" class="danger" data-personal-delete="'+id+'">Удалить</button><button type="button" data-personal-delete-cancel="1">Нет</button>';
  else if(personalState.sent===p.id)actions='<span class="personal-ask">Текст скопирован. Вставьте его в Facebook (⌘V)'+(p.cover||p.cover_style?', приложите скачанную обложку':'')+' и опубликуйте, затем вставьте сюда ссылку на пост.</span><input type="url" class="personal-link" data-personal-link="'+id+'" placeholder="https://www.facebook.com/…"><button type="button" class="primary" data-personal-done="'+id+'">Опубликовано</button><button type="button" data-personal-fb="'+id+'">Скопировать ещё раз</button><button type="button" class="text-button" data-personal-sent-close="1">Пока не публикую</button>';
  else{
    const send=busy?'':'<button type="button" data-personal-send="'+id+'">На площадки…</button>';
    const tr=busy?'':'<button type="button" data-personal-translate="'+id+'">'+(p.kk_body?'Обновить перевод KK':'Перевести на казахский')+'</button>';
    actions=published
      ?(p.url?'':'<input type="url" class="personal-link" data-personal-link="'+id+'" placeholder="Ссылка на пост в Facebook"><button type="button" data-personal-done="'+id+'">Сохранить ссылку</button>')+send+'<button type="button" data-personal-draft="'+id+'">Вернуть в черновики</button><button type="button" class="pick-no" data-personal-ask-delete="'+id+'">Удалить</button>'
      :p.translating?'<span class="pick-busy">Обновляю казахский перевод…</span>'
      :'<button type="button" class="primary" data-personal-fb="'+id+'">В личный Facebook</button>'+send+'<button type="button" data-personal-edit="'+id+'">Править</button>'+tr+'<button type="button" class="pick-no" data-personal-ask-delete="'+id+'">Удалить</button>';
  }
  const lang=personalLang(p);
  const top=p.group||p.kk_text?'<div class="pick-top"><span class="pick-cat">'+(p.group?'<span class="pick-when">'+esc(p.group.when||'')+'</span>':'')+'</span>'+(p.kk_text?'<div class="pick-langs">'+[['ru','RU'],['kk','KK']].map(([k,l])=>'<button type="button" class="pick-lang'+(k===lang?' active':'')+'" data-personal-lang="'+k+'" data-personal="'+id+'">'+l+'</button>').join('')+'</div>':'')+'</div>':'';
  const attach=p.attachment?'<div class="pick-attach">📎 К посту PDF: <button type="button" class="text-button" data-personal-attachment="'+id+'">'+esc(p.attachment.split('/').pop())+'</button></div>':'';
  return '<article class="pick-card personal-card'+(published?' chosen':'')+'" data-personal-card="'+id+'">'+top+personalCover(p)+personalCoverForm(p)+'<div class="pick-body">'+esc(personalText(p))+'</div>'+attach
    +'<div class="pick-meta">'+meta+'</div>'+personalTranslation(p)+personalDeliveries(p)+personalSendPanel(p)+'<div class="pick-actions">'+actions+'</div></article>';
}
async function renderPersonal(){
  const root=$('#personal-view');if(!root)return;
  clearTimeout(personalState.timer);
  personalKeepTitle();
  personalState.data=await api('/api/personal');
  if(state.view!=='personal')return;
  const d=personalState.data;reelCollect();
  const editingNew=personalState.editing==='new';
  root.innerHTML='<div class="picks-head"><div><h1>Личное</h1><p>Ваши посты. В личный профиль Facebook — кнопкой «В личный Facebook». В Telegram, на страницу Facebook и в Instagram — только кнопкой «На площадки…», сразу и вне графика.</p></div><button type="button" class="primary" id="personal-new"'+(personalState.editing?' disabled':'')+'>＋ Новый пост</button></div>'
    +(editingNew?'<div class="personal-new">'+personalEditor(null)+'</div>':'')
    +(d.drafts.length?'<h3 class="picks-sub">Черновики</h3><div class="pick-grid">'+d.drafts.map(personalCard).join('')+'</div>':'')
    +(d.published.length?'<h3 class="picks-sub">Опубликовано в личном Facebook</h3><div class="pick-grid">'+d.published.map(personalCard).join('')+'</div>':'')
    +(d.series||[]).map(s=>'<section class="pick-series" aria-label="'+esc(s.title)+'"><div class="pick-series-head"><h2>'+esc(s.title)+'</h2>'+(s.note?'<p>'+esc(s.note)+'</p>':'')+'<span class="pick-series-count">'+s.posts.filter(p=>p.status==='published').length+' из '+s.posts.length+' в личном Facebook</span></div><div class="pick-grid">'+s.posts.map(personalCard).join('')+'</div></section>').join('');
  loadPersonalCovers();reelLoadPosters('personal',personalAll(d));reelMountVideo();
  if(personalState.editing)await personalMountEditor(editingNew?null:personalById(personalState.editing));
  if(reelState.edit)reelOthersPoll();
  if(personalAll(d).some(p=>p.delivering||p.translating||reelBusy(p.reel)))personalState.timer=setTimeout(()=>{if(state.view==='personal'&&!personalState.editing&&!reelState.edit&&!$('#modal').open)renderPersonal();},4000);
}
function personalCopyFallback(text){
  const t=document.createElement('textarea');t.value=text;t.style.position='fixed';t.style.opacity='0';document.body.appendChild(t);t.select();
  let ok=false;try{ok=document.execCommand('copy');}catch{}t.remove();return ok;
}
function personalUrl(id,action){return '/api/personal/'+encodeURIComponent(id)+'/'+action;}
document.addEventListener('click',async e=>{
  const b=e.target.closest('#personal-new,[data-personal-edit-lang],[data-personal-fb],[data-personal-done],[data-personal-edit],[data-personal-save],[data-personal-cancel],[data-personal-draft],[data-personal-ask-delete],[data-personal-delete],[data-personal-delete-cancel],[data-personal-sent-close],[data-personal-lang],[data-personal-zoom],[data-personal-cover-save],[data-personal-attachment],[data-personal-send],[data-personal-send-close],[data-personal-deliver],[data-personal-retry],[data-personal-translate],[data-personal-cover-edit],[data-personal-cover-close],[data-personal-cover-build],[data-personal-cover-next]');
  if(!b||state.view!=='personal')return;
  e.stopPropagation();
  try{
    if(b.id==='personal-new'){personalStartEdit(null);await renderPersonal();$('#personal-edit-title')?.focus();return;}
    if(b.dataset.personalEditLang){personalKeepTitle();personalState.editLang=b.dataset.personalEditLang;window.WordEditor?.switchLanguage(personalState.editLang);
      $$('[data-personal-edit-lang]').forEach(x=>x.classList.toggle('active',x.dataset.personalEditLang===personalState.editLang));
      const f=$('#personal-edit-title');if(f){f.value=personalState.titles[personalState.editLang]||'';f.placeholder=personalState.editLang==='kk'?'Заголовок на казахском':'Заголовок (можно без него)';}return;}
    if(b.dataset.personalZoom){b.closest('.pick-cover').classList.toggle('big');return;}
    if(b.dataset.personalLang){personalState.lang[b.dataset.personal]=b.dataset.personalLang;if(personalState.sent===b.dataset.personal)personalState.sent=null;await renderPersonal();return;}
    if(b.dataset.personalCoverSave){const r=await api(personalUrl(b.dataset.personalCoverSave,'cover'));personalDownload(r.image,r.name,'image/jpeg');return;}
    if(b.dataset.personalCoverNext){const p=personalById(b.dataset.personalCoverNext);if(!p)return;b.disabled=true;await api(personalUrl(p.id,'next-cover'),'POST',{revision:p.revision});await renderPersonal();return;}
    if(b.dataset.personalAttachment){const r=await api(personalUrl(b.dataset.personalAttachment,'attachment'));personalDownload(r.data,r.name,'application/pdf');return;}
    if(b.dataset.personalSentClose){personalState.sent=null;await renderPersonal();return;}
    if(b.dataset.personalSendClose){personalState.send=null;await renderPersonal();return;}
    if(b.dataset.personalCoverClose){personalState.coverEdit=null;await renderPersonal();return;}
    if(b.dataset.personalCancel){personalState.editing=null;await renderPersonal();return;}
    if(b.dataset.personalDeleteCancel){personalState.confirmDelete=null;await renderPersonal();return;}
    if(b.dataset.personalAskDelete){personalState.confirmDelete=b.dataset.personalAskDelete;await renderPersonal();return;}
    if(b.dataset.personalEdit){personalStartEdit(personalById(b.dataset.personalEdit));await renderPersonal();$('[data-personal-card].personal-editing')?.scrollIntoView({behavior:'smooth',block:'start'});return;}
    if(b.dataset.personalSend){personalState.send=b.dataset.personalSend;personalState.sent=null;await renderPersonal();return;}
    if(b.dataset.personalCoverEdit){
      const id=b.dataset.personalCoverEdit;personalState.coverEdit=id;await renderPersonal();
      if(!personalState.coverParams[id]){personalState.coverParams[id]=await api(personalUrl(id,'cover-params'));await renderPersonal();}
      return;
    }
    if(b.dataset.personalSave){
      personalKeepTitle();const texts=window.WordEditor.getTexts(),t=personalState.titles;
      if(!texts.body.trim()){toast('Напишите текст поста на русском',true);return;}
      b.disabled=true;
      if(b.dataset.personalSave==='new'){
        const made=await api('/api/personal','POST',{title:t.ru||'',body:texts.body});
        if(texts.kk_body.trim()||(t.kk||'').trim()){await api(personalUrl(made.id,'edit'),'POST',{revision:made.revision,fields:{kk_title:t.kk||'',kk_body:texts.kk_body}});toast('Пост сохранён в черновиках');}
        else{try{await api(personalUrl(made.id,'translate'),'POST',{});toast('Пост сохранён, перевожу на казахский');}catch(err){toast('Пост сохранён. Перевод не запустился: '+err.message,true);}}
      }else{
        const p=personalById(b.dataset.personalSave);if(!p)return;
        const r=await api(personalUrl(p.id,'edit'),'POST',{revision:p.revision,fields:{title:t.ru||'',body:texts.body,kk_title:t.kk||'',kk_body:texts.kk_body}});
        if(r.translation_started)toast('Сохранено, обновляю казахский перевод');else if(r.translation_error)toast('Сохранено. Перевод не запустился: '+r.translation_error,true);else toast('Сохранено');
      }
      personalState.editing=null;await renderPersonal();return;
    }
    const id=b.dataset.personalFb||b.dataset.personalDone||b.dataset.personalDraft||b.dataset.personalDelete||b.dataset.personalDeliver||b.dataset.personalRetry||b.dataset.personalTranslate||b.dataset.personalCoverBuild;
    const p=personalById(id);if(!p)return;
    if(b.dataset.personalFb){
      // Копируем, пока окно редакции в фокусе, и открываем Facebook в том же жесте пользователя:
      // после await Safari может заблокировать новое окно.
      const text=personalText(p);
      let copied=navigator.clipboard?.writeText?navigator.clipboard.writeText(text).then(()=>true,()=>personalCopyFallback(text)):Promise.resolve(personalCopyFallback(text));
      window.open(FACEBOOK_URL,'_blank','noopener');
      const ok=await copied;
      personalState.sent=p.id;toast(ok?'Текст скопирован, открываю Facebook':'Не удалось скопировать: выделите текст вручную',!ok);await renderPersonal();return;
    }
    if(b.dataset.personalDone){const url=$('[data-personal-link="'+CSS.escape(id)+'"]')?.value.trim()||'';b.disabled=true;await api(personalUrl(id,'published'),'POST',{revision:p.revision,url});personalState.sent=null;toast(url?'Отмечено: опубликовано в личном Facebook':'Отмечено опубликованным, ссылку можно добавить позже');await renderPersonal();return;}
    if(b.dataset.personalDraft){await api(personalUrl(id,'draft'),'POST',{revision:p.revision});toast('Пост снова в черновиках');await renderPersonal();return;}
    if(b.dataset.personalDelete){await api(personalUrl(id,'delete'),'POST',{revision:p.revision});personalState.confirmDelete=null;toast('Пост удалён из редакции');await renderPersonal();return;}
    if(b.dataset.personalDeliver){
      const card=b.closest('[data-personal-card]');
      const platforms=$$('[data-personal-target]',card).filter(x=>x.checked&&!x.disabled).map(x=>x.dataset.personalTarget);
      if(!platforms.length){toast('Отметьте, куда отправить пост',true);return;}
      const choice=$('input[name="personal-langs-'+CSS.escape(id)+'"]:checked',card);
      b.disabled=true;
      if(choice)await api(personalUrl(id,'langs'),'POST',{langs:choice.value.split(',')});
      await api(personalUrl(id,'deliver'),'POST',{platforms});
      personalState.send=null;toast('Отправляю: '+platforms.map(x=>personalNames[x]||x).join(', '));await renderPersonal();return;
    }
    if(b.dataset.personalTranslate){b.disabled=true;await api(personalUrl(id,'translate'),'POST',{});toast('Обновляю казахский перевод');await renderPersonal();return;}
    if(b.dataset.personalRetry){b.disabled=true;await api(personalUrl(id,'retry'),'POST',{platform:b.dataset.platform});toast('Отправляю ещё раз');await renderPersonal();return;}
    if(b.dataset.personalCoverBuild){
      const form=b.closest('.personal-cover-form'),changes={};
      const was=personalState.coverParams[id]||{};
      for(const f of $$('[data-cover-field]',form)){const k=f.dataset.coverField,v=f.type==='number'?Number(f.value):f.value;if(String(v)!==String(was[k]??''))changes[k]=v;}
      if(!Object.keys(changes).length){toast('Ничего не изменено');return;}
      personalState.coverBusy=id;await renderPersonal();
      for(const f of $$('[data-cover-field]',$('[data-personal-card="'+CSS.escape(id)+'"] .personal-cover-form')||document.createElement('div'))){const k=f.dataset.coverField;if(k in changes)f.value=changes[k];}
      try{personalState.coverParams[id]=await api(personalUrl(id,'cover'),'POST',{changes});toast('Обложка пересобрана');}
      finally{personalState.coverBusy=null;}
      await renderPersonal();return;
    }
  }catch(err){b.disabled=false;toast(err.message,true);if(personalState.coverBusy){personalState.coverBusy=null;renderPersonal();}}
});
