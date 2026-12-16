// Пересборка обложки: окно с четырьмя текстами и девятью вариантами. Одно для «Подборки» и «Личного».
const coverState={kind:null,id:null,page:0,specs:[],seq:0,timer:null,busy:false};
const coverNames=[['h1','Заголовок на обложке',2,160],['hero','Большое число (можно пусто)',0,24],['label','Подпись к числу',2,140],['line','Строка внизу',2,180]];
function coverButton(kind,id){return ' <button type="button" class="pick-cover-next" data-cover-open="'+kind+'" data-cover-id="'+esc(id)+'">Пересобрать обложку</button>';}
function coverPost(){return coverState.kind==='personal'?personalById(coverState.id):pickById(coverState.id);}
function coverUrl(action){return '/api/'+(coverState.kind==='personal'?'personal':'picks')+'/'+encodeURIComponent(coverState.id)+'/'+action;}
function coverRedraw(){return coverState.kind==='personal'?renderPersonal():renderPicks();}
function coverDialog(){
  let d=$('#cover-dialog');
  if(!d){d=document.createElement('dialog');d.id='cover-dialog';document.body.appendChild(d);d.addEventListener('close',()=>{clearTimeout(coverState.timer);coverState.seq++;coverState.id=null;});}
  return d;
}
function coverFields(){const out={};for(const f of $$('[data-cover-text]',coverDialog()))out[f.dataset.coverText]=f.value;return out;}
async function coverOpen(kind,id){
  Object.assign(coverState,{kind,id,page:0,specs:[],busy:false});
  const form=await api(coverUrl('cover-form')),d=coverDialog();
  d.innerHTML='<div class="cover-head"><h2>Пересобрать обложку</h2><button type="button" class="text-button" data-cover-close="1">Закрыть</button></div>'
    +'<div class="cover-cols"><div class="cover-form">'
    +coverNames.map(([k,label,rows,max])=>'<label>'+label+(rows?'<textarea data-cover-text="'+k+'" rows="'+rows+'" maxlength="'+max+'">'+esc(form.fields[k]||'')+'</textarea>':'<input data-cover-text="'+k+'" maxlength="'+max+'" value="'+esc(form.fields[k]||'')+'">')+'</label>').join('')
    +'<div class="field-help">Нажмите на вариант, он станет обложкой. Текст поста не меняется.</div>'
    +'<button type="button" class="primary" data-cover-more="1">Ещё варианты</button>'
    +(form.chosen?'<button type="button" data-cover-restore="1">Вернуть прежнюю обложку</button>':'')
    +'</div><div class="cover-sheet" aria-live="polite"><div class="cover-wait">Рисую варианты…</div><div class="cover-grid" role="group" aria-label="Варианты обложки">'
    +Array.from({length:9},(_,i)=>'<button type="button" class="cover-cell cover-cell-'+i+'" data-cover-pick="'+i+'" disabled></button>').join('')+'</div></div></div>';
  if(!d.open)d.showModal();
  await coverLoad();
}
async function coverLoad(){
  const d=coverDialog(),seq=++coverState.seq,wait=$('.cover-wait',d),grid=$('.cover-grid',d);
  wait.textContent='Рисую варианты…';wait.hidden=false;grid.classList.add('loading');$$('.cover-cell',d).forEach(c=>{c.disabled=true;});
  try{
    const r=await api(coverUrl('cover-options'),'POST',{fields:coverFields(),page:coverState.page});
    if(seq!==coverState.seq)return;
    coverState.specs=r.specs;wait.hidden=true;grid.classList.remove('loading');
    $$('.cover-cell',d).forEach((c,i)=>{c.style.backgroundImage='url("'+r.sheet+'")';c.disabled=false;c.title=r.names[i];c.setAttribute('aria-label','Выбрать: '+r.names[i]);});
  }catch(err){if(seq===coverState.seq)wait.textContent=err.message;}
}
document.addEventListener('input',e=>{
  if(!e.target.closest('#cover-dialog [data-cover-text]'))return;
  clearTimeout(coverState.timer);coverState.seq++;$$('.cover-cell',coverDialog()).forEach(c=>{c.disabled=true;});
  coverState.timer=setTimeout(coverLoad,700);
});
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-cover-open],[data-cover-close],[data-cover-more],[data-cover-pick],[data-cover-restore]');
  if(!b)return;
  e.preventDefault();e.stopPropagation();
  try{
    if(b.dataset.coverOpen){b.disabled=true;await coverOpen(b.dataset.coverOpen,b.dataset.coverId);b.disabled=false;return;}
    if(b.dataset.coverClose){coverDialog().close();return;}
    if(b.dataset.coverMore){clearTimeout(coverState.timer);coverState.page++;await coverLoad();return;}
    if(coverState.busy)return;
    const post=coverPost();if(!post){toast('Пост не найден, обновите страницу',true);return;}
    coverState.busy=true;
    if(b.dataset.coverRestore)await api(coverUrl('cover-restore'),'POST',{revision:post.revision});
    else{b.classList.add('picked');await api(coverUrl('cover-choose'),'POST',{revision:post.revision,spec:coverState.specs[Number(b.dataset.coverPick)]});}
    toast(b.dataset.coverRestore?'Прежняя обложка вернулась':'Обложка готова');
    const redraw=coverRedraw;await redraw();coverDialog().close();
  }catch(err){b.disabled=false;b.classList.remove('picked');toast(err.message,true);}
  finally{coverState.busy=false;}
},true);
