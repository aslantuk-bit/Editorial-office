'use strict';
// Утренняя подборка: готовые посты, автор только выбирает.
const pickState={lang:{},timer:null,editing:null,emojiOpen:false,rephrase:null,argsOpen:null,argsHidden:{}};
const pickFavorites=['🚨','⚠️','☝️','🔐','💸','🏛️','🔔','‼️','❗','❓','🤔','🙄','😷','😡','🤦','✍️','📌','👉','✅','❌','🔥','💰','📉','🇰🇿'];
let pickEmojiGroups=null;
import('/editor/emoji.js').then(m=>{pickEmojiGroups=m.EMOJI_GROUPS;}).catch(()=>{});
const pickLangs={ru:{label:'RU',body:'body',title:m=>m.title},kk:{label:'KK',body:'kk_body',title:m=>m.pick?.kk_title||m.title},en:{label:'EN',body:'en_body',title:m=>m.pick?.en_title||m.title}};
function pickText(m,lang){const l=pickLangs[lang]||pickLangs.ru;return {title:l.title(m)||'',body:m[l.body]||''};}
async function copyPost(m,lang){
  const {title,body}=pickText(m,lang);
  const note=pickState.data?.ai_note?.[lang]||'';
  const plain=title+'\n\n'+body+(note?'\n\n'+note:'');
  const html='<b>'+esc(title)+'</b><br><br>'+esc(body).replace(/\n/g,'<br>')+(note?'<br><br><i>'+esc(note)+'</i>':'');
  try{
    if(window.ClipboardItem&&navigator.clipboard?.write)await navigator.clipboard.write([new ClipboardItem({'text/plain':new Blob([plain],{type:'text/plain'}),'text/html':new Blob([html],{type:'text/html'})})]);
    else await navigator.clipboard.writeText(plain);
    return true;
  }catch{return false;}
}
const pickCovers=new Map();
function pickHasInstagram(){return (pickState.data?.targets||[]).some(t=>['instagram','telegram','facebook'].includes(t.platform));}
function pickAll(d){d=d||pickState.data||{};return [...(d.waiting||[]),...(d.chosen||[]),...(d.series||[]).flatMap(s=>s.posts||[])];}
function pickCoverKey(m){return m.id+'|'+m.title+'|'+(m.cover_style||'');}
function pickCoverSlot(m){
  if(!pickHasInstagram())return '';
  const src=pickCovers.get(pickCoverKey(m)),name=pickState.data?.covers?.[m.cover_style]||'';
  const next=m.status!=='approved'&&!m.rewriting&&!m.translating&&!m.checking&&!m.pick?.cover_file?' <button type="button" class="pick-cover-next" data-pick-cover-next="'+esc(m.id)+'">Другая обложка</button>':'';
  return '<figure class="pick-cover" data-pick-cover="'+esc(m.id)+'">'+(src?'<img src="'+esc(src)+'" alt="Обложка поста" data-pick-zoom="1">':'<span class="pick-cover-wait">Рисую обложку…</span>')+reelSlot('pick',m.id,m.reel)+'<figcaption>Обложка'+(m.pick?.cover_file?' серии':name?' «'+esc(name)+'»':'')+': Telegram, Facebook, Instagram'+(src?' · нажмите, чтобы увеличить':'')+next+'</figcaption></figure>';
}
async function loadPickCovers(){
  if(!pickHasInstagram())return;
  for(const m of pickAll()){
    const key=pickCoverKey(m);if(pickCovers.has(key))continue;
    try{
      const r=await api('/api/picks/'+encodeURIComponent(m.id)+'/cover');
      if(r.title!==m.title||(r.style&&m.cover_style&&r.style!==m.cover_style))continue;
      pickCovers.set(key,r.image);
      const slot=document.querySelector('[data-pick-cover="'+CSS.escape(m.id)+'"]');
      if(slot)slot.outerHTML=pickCoverSlot(m);
    }catch{}
  }
}
function pickLangsOf(m){const l=m.pick?.langs||pickState.data?.publish_langs||['ru'];return l.includes('kk')&&m.kk_body?['ru','kk']:['ru'];}
function pickLangToggle(m){
  const two=pickLangsOf(m).length>1,can=!!m.kk_body;
  return '<button type="button" class="pick-langs-toggle'+(two?' two':'')+'" data-pick-langs="'+esc(m.id)+'"'+(can?'':' disabled title="Казахский перевод ещё готовится"')+' title="Нажмите, чтобы переключить">'+(two?'🇷🇺+🇰🇿 RU + KK':'🇷🇺 Только RU')+'</button>';
}
function pickCard(m,chosen){
  const lang=pickState.lang[m.id]||'ru',{title,body}=pickText(m,lang);
  const tabs=Object.entries(pickLangs).map(([k,l])=>'<button type="button" class="pick-lang'+(k===lang?' active':'')+'" data-pick-lang="'+k+'" data-pick="'+esc(m.id)+'"'+(m[l.body]?'':' disabled')+'>'+l.label+'</button>').join('');
  const host=(()=>{try{return new URL(m.origin_url).hostname.replace(/^www\./,'');}catch{return '';}})();
  const checked=m.pick?.series?'':m.pick?.fixes?.length?'<span class="pick-check" title="'+esc(m.pick.fixes.join('\n'))+'">✓ Сверено с источником, поправлено: '+m.pick.fixes.length+'</span>':'<span class="pick-check">✓ Сверено с источником</span>';
  if(pickState.editing===m.id)return pickEditor(m,lang);
  if(reelEditing('pick',m.id))return reelEditor('pick',m.id,m.reel);
  const names={telegram:'Telegram',facebook:'Facebook',instagram:'Instagram'};
  const deliveries=Object.entries(m.pick?.deliveries||{});
  const marks={published:'✓',failed:'✕',unknown:'?',skipped:'—'};
  const delivery=chosen&&(deliveries.length||m.delivering)?'<div class="pick-deliveries">'+(m.delivering?'<span class="pick-busy">Публикую…</span> ':'')+deliveries.map(([k,d])=>'<span class="pick-delivery '+esc(d.status)+'" title="'+esc(d.error||d.account||'')+'">'+(marks[d.status]||'')+' '+esc(names[k]||k)+'</span>'+kkCommentMark(d)).join('')+'</div>':'';
  const retry=chosen&&!m.delivering&&deliveries.some(([,d])=>d.status==='failed'||d.comment?.status==='failed')?'<button type="button" data-pick-retry="'+esc(m.id)+'">Повторить отправку</button>':'';
  const actions=chosen
    ?'<button type="button" class="primary" data-pick-copy="'+esc(m.id)+'">Скопировать</button>'+retry
    :m.rewriting?'<span class="pick-busy">Переформулирую…</span>'
    :m.checking?'<span class="pick-busy">Проверяю доводы…</span>'
    :m.translating?'<span class="pick-busy">Обновляю перевод…</span>'
    :(!m.kk_body?'<button type="button" data-pick-translate="'+esc(m.id)+'">Перевести KK, EN</button>':'')+pickLangToggle(m)+'<button type="button" class="primary" data-pick-publish="'+esc(m.id)+'">Опубликовать</button><button type="button" data-pick-edit="'+esc(m.id)+'">Править</button>'+(pickState.rephrase===m.id?'<span class="pick-rephrase"><button type="button" data-pick-rephrase="'+esc(m.id)+'" data-mode="simpler">Проще</button><button type="button" data-pick-rephrase="'+esc(m.id)+'" data-mode="other">Другой манерой</button><button type="button" class="text-button" data-pick-rephrase-close="1">✕</button></span>':'<button type="button" data-pick-rephrase-open="'+esc(m.id)+'">Переформулировать</button>')+''+(pickState.argsOpen===m.id?'<span class="pick-rephrase"><button type="button" data-pick-arguments="'+esc(m.id)+'">По источнику</button><button type="button" data-pick-arguments="'+esc(m.id)+'" data-deep="1">Расследовать</button><button type="button" class="text-button" data-pick-args-close="1">✕</button></span>':'<button type="button" data-pick-args-open="'+esc(m.id)+'">Проверить доводы</button>')+'<button type="button" class="pick-no" data-pick-dismiss="'+esc(m.id)+'">Не то</button>';
  return '<article class="pick-card'+(chosen?' chosen':'')+'" data-pick-card="'+esc(m.id)+'">'
    +'<div class="pick-top"><span class="pick-cat">'+(m.pick?.series?'<span class="pick-when">'+esc(m.pick.series.when||'')+'</span>':esc(categories[m.category]||''))+(pickState.data?.manners?.[m.pick?.manner]?' · <span class="pick-manner">'+esc(pickState.data.manners[m.pick.manner])+'</span>':'')+'</span><div class="pick-langs">'+tabs+'</div></div>'
    +'<h2>'+esc(title)+'</h2>'+pickCoverSlot(m)+'<div class="pick-body">'+esc(body)+'</div>'+(pickState.data?.ai_note?.[lang]?'<div class="pick-ai-note">'+esc(pickState.data.ai_note[lang])+'</div>':'')
    +(m.pick?.plan_at&&!chosen?'<div class="pick-plan">🗓 Запланировано: '+esc(typeof planWhen==='function'?planWhen(m.pick.plan_at):m.pick.plan_at.replace('T',' '))+'</div>':'')
    +(m.pick?.attachment?'<div class="pick-attach">📎 К посту PDF: <button type="button" class="text-button" data-pick-attachment="'+esc(m.id)+'">'+esc(m.pick.attachment.split('/').pop())+'</button> · в Telegram и LinkedIn приложите его вручную</div>':'')
    +'<div class="pick-meta">'+(host?'<a href="'+esc(safeLink(m.origin_url))+'" target="_blank" rel="noopener">'+esc(host)+'</a> · ':'')+checked+'</div>'
    +delivery+(chosen?'':pickArguments(m))+'<div class="pick-actions">'+actions+'</div></article>';
}
function argsPanelHtml(a,applyAttr,hideAttr){
  const mark={ok:'✓ ',weak:'⚠️ ',wrong:'❌ '},bad=a.items.filter(i=>i.verdict!=='ok'),wrong=a.items.filter(i=>i.verdict==='wrong').length;
  const host=u=>{try{return new URL(u).hostname.replace(/^www\./,'');}catch(e){return u;}};
  const link=u=>'<a href="'+esc(u)+'" target="_blank" rel="noopener noreferrer">'+esc(host(u))+'</a>';
  const head=(a.mode==='deep'?'🔎 Расследование: ':'')+(bad.length?(wrong?'❌ Неверных: '+wrong+'. ':'')+'⚠️ Под вопросом: '+bad.length+' из '+a.items.length:'✅ Все доводы держатся ('+a.items.length+')');
  let h='<div class="pick-args"><div class="pick-args-head">'+head+'</div><ul>'
    +a.items.map(i=>'<li class="'+(i.verdict==='ok'?'ok':'weak')+'">'+(mark[i.verdict]||'')+esc(i.claim)+((i.verdict!=='ok'&&i.why)||i.urls?.length?'<small>'+(i.verdict!=='ok'?esc(i.why||'')+(i.fix?' Как поправить: '+esc(i.fix):''):'')+(i.urls?.length?' '+i.urls.map(link).join(', '):'')+'</small>':'')+'</li>').join('')+'</ul>';
  if(a.counter)h+='<div class="pick-args-sub">Сильнейшее возражение</div><p class="pick-args-note">'+esc(a.counter)+'</p>';
  if(a.context?.length)h+='<div class="pick-args-sub">Что ещё важно по вопросу</div><ul>'+a.context.map(c=>'<li>'+esc(c.fact)+(c.url?' <small>'+link(c.url)+'</small>':'')+'</li>').join('')+'</ul>';
  if(a.pages?.length)h+='<details class="pick-args-pages"><summary>Просмотрено страниц: '+a.pages.length+'</summary><ul>'+a.pages.map(p=>'<li><a href="'+esc(p.url)+'" target="_blank" rel="noopener noreferrer">'+esc(p.title||p.url)+'</a></li>').join('')+'</ul></details>';
  if(a.partial?.length)h+='<p class="pick-args-note">Один из двух проходов поиска не удался, итог неполный.</p>';
  return h+'<div class="pick-args-actions">'+(a.fixed?'<button type="button" class="primary" '+applyAttr+'>Исправить</button>':'')+'<button type="button" class="text-button" '+hideAttr+'>Скрыть</button></div></div>';
}
window.argsPanelHtml=argsPanelHtml;
function pickArguments(m){
  const a=m.pick?.arguments;
  if(!a||!a.items?.length||!m.arguments_fresh||pickState.argsHidden[m.id]===a.checked_at)return '';
  return argsPanelHtml(a,'data-pick-args-apply="'+esc(m.id)+'"','data-pick-args-hide="'+esc(m.id)+'"');
}
function pickEditor(m,lang){
  const {title,body}=pickText(m,lang),label=pickLangs[lang].label;
  const fav=pickFavorites.map(e=>'<button type="button" class="pick-emoji" data-pick-emoji="'+e+'">'+e+'</button>').join('');
  const more=pickState.emojiOpen&&pickEmojiGroups?'<div class="pick-emoji-all">'+pickEmojiGroups.map(g=>'<div class="pick-emoji-group"><small>'+esc(g.name)+'</small><div>'+g.items.map(e=>'<button type="button" class="pick-emoji" data-pick-emoji="'+e+'">'+e+'</button>').join('')+'</div></div>').join('')+'</div>':'';
  return '<article class="pick-card editing" data-pick-card="'+esc(m.id)+'">'
    +'<div class="pick-top"><span class="pick-cat">Правка · '+label+'</span></div>'
    +'<input class="pick-title-input" id="pick-edit-title" value="'+esc(title)+'" aria-label="Заголовок">'
    +'<div class="pick-emoji-bar">'+fav+'<button type="button" class="pick-emoji-more" data-pick-emoji-more="1">'+(pickState.emojiOpen?'Скрыть':'Ещё…')+'</button></div>'+more
    +'<textarea class="pick-body-input" id="pick-edit-body" aria-label="Текст поста">'+esc(body)+'</textarea>'
    +'<div class="pick-meta">'+(lang==='ru'?'После сохранения казахский и английский переводы обновятся сами.':'Правится только '+(lang==='kk'?'казахская':'английская')+' версия.')+'</div>'
    +'<div class="pick-actions"><button type="button" class="primary" data-pick-save="'+esc(m.id)+'">Сохранить</button><button type="button" data-pick-cancel="1">Отмена</button></div></article>';
}
let pickLastField='body';
document.addEventListener('focusin',e=>{if(e.target.id==='pick-edit-title')pickLastField='title';else if(e.target.id==='pick-edit-body')pickLastField='body';});
function insertEmoji(emoji){
  const field=$(pickLastField==='title'?'#pick-edit-title':'#pick-edit-body');if(!field)return;
  const start=field.selectionStart??field.value.length,end=field.selectionEnd??start;
  field.value=field.value.slice(0,start)+emoji+field.value.slice(end);
  const pos=start+emoji.length;field.focus();field.setSelectionRange(pos,pos);
}
function pickStatus(data){
  const run=data.run,time=data.schedule?.time||'08:00';
  if(run&&['queued','running'].includes(run.status))return '<div class="pick-status working"><span class="pick-spinner"></span>'+esc(run.message||'Готовлю подборку')+'…</div>';
  if(data.waiting.length)return '';
  if(run&&['retrying','failed'].includes(run.status))return '<div class="pick-status">'+esc(run.message)+'</div>';
  return '<div class="pick-status">Новая подборка придёт утром в '+esc(time)+'. Можно не ждать — нажмите «Подобрать ещё».</div>';
}
async function renderPicks(){
  clearTimeout(pickState.timer);
  const root=$('#picks-view');let data;
  try{data=await api('/api/picks');}catch(e){root.innerHTML='<div class="pick-status">'+esc(e.message)+'</div>';return;}
  pickState.data=data;reelCollect();
  const busy=data.run&&['queued','running'].includes(data.run.status);
  root.innerHTML='<div class="picks-head"><div><h1>Подборка</h1><p>Готовые посты. Выберите, что публиковать.</p></div><button type="button" id="picks-more"'+(busy?' disabled':'')+'>Подобрать ещё</button></div>'
    +pickStatus(data)
    +'<div class="pick-grid">'+data.waiting.map(m=>pickCard(m,false)).join('')+'</div>'
    +(data.chosen.length?'<h3 class="picks-sub">Выбрано для публикации</h3><div class="pick-grid">'+data.chosen.map(m=>pickCard(m,true)).join('')+'</div>':'')
    +(data.series||[]).map(s=>'<section class="pick-series" aria-label="'+esc(s.title)+'"><div class="pick-series-head"><h2>'+esc(s.title)+'</h2>'+(s.note?'<p>'+esc(s.note)+'</p>':'')+'<span class="pick-series-count">'+s.posts.filter(m=>m.status==='approved').length+' из '+s.posts.length+' вышли</span></div><div class="pick-grid">'+s.posts.map(m=>pickCard(m,m.status==='approved')).join('')+'</div></section>').join('');
  loadPickCovers();reelLoadPosters('pick',pickAll(data));reelMountVideo();
  if(pickState.editing){const body=$('#pick-edit-body');if(body){body.style.height=Math.max(320,body.scrollHeight+4)+'px';}}
  if(reelState.edit)reelOthersPoll();
  if(!pickState.editing&&!reelState.edit&&(busy||pickAll(data).some(m=>m.rewriting||m.translating||m.delivering||m.checking||reelBusy(m.reel))))pickState.timer=setTimeout(()=>{if(state.view==='picks'&&!$('#modal').open)renderPicks();},4000);
}
function pickById(id){return pickAll().find(m=>m.id===id);}
document.addEventListener('click',async e=>{
  const zoom=e.target.closest('[data-pick-zoom]');
  if(zoom&&state.view==='picks'){zoom.closest('.pick-cover').classList.toggle('big');return;}
  const b=e.target.closest('[data-pick-langs],[data-pick-lang],[data-pick-publish],[data-pick-simpler],[data-pick-rephrase],[data-pick-rephrase-open],[data-pick-rephrase-close],[data-pick-arguments],[data-pick-args-open],[data-pick-args-close],[data-pick-args-apply],[data-pick-args-hide],[data-pick-dismiss],[data-pick-copy],[data-pick-edit],[data-pick-save],[data-pick-cancel],[data-pick-emoji],[data-pick-emoji-more],[data-pick-retry],[data-pick-cover-next],[data-pick-translate],[data-pick-attachment],#picks-more');
  if(!b||state.view!=='picks')return;
  e.stopPropagation();
  try{
    if(b.id==='picks-more'){b.disabled=true;await api('/api/picks','POST',{});await renderPicks();return;}
    if(b.dataset.pickEmoji){e.preventDefault();insertEmoji(b.dataset.pickEmoji);return;}
    if(b.dataset.pickEmojiMore){const t=$('#pick-edit-title').value,body=$('#pick-edit-body').value;pickState.emojiOpen=!pickState.emojiOpen;await renderPicks();$('#pick-edit-title').value=t;$('#pick-edit-body').value=body;return;}
    if(b.dataset.pickEdit){pickState.editing=b.dataset.pickEdit;pickState.emojiOpen=false;pickLastField='body';await renderPicks();$('.pick-card.editing')?.scrollIntoView({behavior:'smooth',block:'start'});$('#pick-edit-body')?.focus({preventScroll:true});return;}
    if(b.dataset.pickCoverNext){const m=pickById(b.dataset.pickCoverNext);if(!m)return;b.disabled=true;await api('/api/picks/'+encodeURIComponent(m.id)+'/cover','POST',{revision:m.revision});await renderPicks();return;}
    if(b.dataset.pickCancel){pickState.editing=null;await renderPicks();return;}
    if(b.dataset.pickTranslate){const m=pickById(b.dataset.pickTranslate);if(!m)return;b.disabled=true;await api('/api/picks/'+encodeURIComponent(m.id)+'/translate','POST',{});toast('Перевожу на казахский и английский');await renderPicks();return;}
    if(b.dataset.pickAttachment){const r=await api('/api/picks/'+encodeURIComponent(b.dataset.pickAttachment)+'/attachment');const bin=atob(r.data.split(',')[1]),bytes=new Uint8Array(bin.length);for(let i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);const blob=new Blob([bytes],{type:'application/pdf'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=r.name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);return;}
    if(b.dataset.pickRephraseOpen){pickState.rephrase=b.dataset.pickRephraseOpen;await renderPicks();return;}
    if(b.dataset.pickRephraseClose){pickState.rephrase=null;await renderPicks();return;}
    if(b.dataset.pickArgsOpen){pickState.argsOpen=b.dataset.pickArgsOpen;await renderPicks();return;}
    if(b.dataset.pickArgsClose){pickState.argsOpen=null;await renderPicks();return;}
    if(b.dataset.pickArgsHide){const m=pickById(b.dataset.pickArgsHide);pickState.argsHidden[m.id]=m.pick?.arguments?.checked_at;await renderPicks();return;}
    if(b.dataset.pickSave){
      const id=b.dataset.pickSave,m=pickById(id),lang=pickState.lang[id]||'ru';b.disabled=true;
      await api('/api/picks/'+encodeURIComponent(id)+'/edit','POST',{revision:m.revision,lang,title:$('#pick-edit-title').value,body:$('#pick-edit-body').value});
      pickState.editing=null;toast(lang==='ru'?'Сохранено. Перевод обновится сам':'Сохранено');await renderPicks();return;
    }
    if(b.dataset.pickLangs){const m=pickById(b.dataset.pickLangs),two=pickLangsOf(m).length>1;b.disabled=true;await api('/api/picks/'+encodeURIComponent(m.id)+'/langs','POST',{langs:two?['ru']:['ru','kk']});toast(two?'Пост выйдет на русском':'Пост выйдет на русском и казахском');await renderPicks();return;}
    if(b.dataset.pickLang){if(pickState.editing)return;pickState.lang[b.dataset.pick]=b.dataset.pickLang;await renderPicks();return;}
    const id=b.dataset.pickPublish||b.dataset.pickRetry||b.dataset.pickSimpler||b.dataset.pickRephrase||b.dataset.pickArguments||b.dataset.pickArgsApply||b.dataset.pickDismiss||b.dataset.pickCopy,m=pickById(id);if(!m)return;
    const lang=pickState.lang[id]||'ru';
    b.disabled=true;
    if(b.dataset.pickPublish||b.dataset.pickRetry){
      const targets=(pickState.data?.targets||[]).map(t=>({telegram:'Telegram',facebook:'Facebook',instagram:'Instagram'}[t.platform]||t.platform));
      const copied=targets.length?false:await copyPost(m,lang);
      await api('/api/picks/'+encodeURIComponent(id)+'/publish','POST',{revision:m.revision});
      toast(targets.length?'Публикую: '+[...new Set(targets)].join(', '):copied?'Текст скопирован — вставьте его в Telegram':'Пост выбран. Скопировать не удалось — нажмите «Скопировать»');
    }else if(b.dataset.pickCopy){toast(await copyPost(m,lang)?'Текст скопирован — вставьте его в Telegram':'Не удалось скопировать',false);b.disabled=false;return;}
    else if(b.dataset.pickSimpler){await api('/api/picks/'+encodeURIComponent(id)+'/simpler','POST',{revision:m.revision});}
    else if(b.dataset.pickRephrase){pickState.rephrase=null;await api('/api/picks/'+encodeURIComponent(id)+'/rephrase','POST',{revision:m.revision,mode:b.dataset.mode});}
    else if(b.dataset.pickArguments){pickState.argsOpen=null;const deep=Boolean(b.dataset.deep);await api('/api/picks/'+encodeURIComponent(id)+'/arguments','POST',{revision:m.revision,deep});if(deep)toast('Расследую: два прохода поиска, обычно 2–5 минут');}
    else if(b.dataset.pickArgsApply){await api('/api/picks/'+encodeURIComponent(id)+'/arguments-apply','POST',{revision:m.revision});toast('Исправлено. Перевод обновится сам');}
    else if(b.dataset.pickDismiss){await api('/api/picks/'+encodeURIComponent(id)+'/dismiss','POST',{revision:m.revision});toast('Убрано. Похожие темы больше не предложу');}
    await renderPicks();
  }catch(error){toast(error.message,true);b.disabled=false;}
},true);

// Казахский текст первым комментарием, когда два языка не влезли в пост (Instagram, Facebook).
function kkCommentMark(d){
  const c=d.comment;if(!c)return '';
  const m={published:'✓',failed:'✕',unknown:'?',sending:'…'}[c.status]||'';
  return ' <span class="pick-delivery '+esc(c.status==='sending'?'unknown':c.status)+'" title="'+esc(c.error||'Казахский текст первым комментарием')+'">'+m+' KK комментарий</span>';
}
