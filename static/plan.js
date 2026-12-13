'use strict';
// План публикаций: неделя по дням, окна публикаций, очередь постов, перетаскивание.
const planState={start:null,data:null,timer:null,editSlots:false,open:null};
const planDays=['Пн','Вт','Ср','Чт','Пт','Сб','Вс'];
const planCatColors={life:'#f07b3f',technology:'#7b61ff',workflow:'#0aa5a1',institutions:'#e2467f',other:'#8a9bab'};
const planPlatforms={telegram:{label:'Telegram',icon:'✈'},facebook:{label:'Facebook',icon:'f'},instagram:{label:'Instagram',icon:'◎'}};
const planMonths=['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'];
function planDate(iso){const d=new Date(iso+'T00:00:00');return d.getDate()+' '+planMonths[d.getMonth()];}
function planWhen(at){const d=new Date(at+':00');return planDays[(d.getDay()+6)%7]+', '+d.getDate()+' '+planMonths[d.getMonth()]+', '+at.slice(11,16);}
function planShift(iso,days){const d=new Date(iso+'T00:00:00');d.setDate(d.getDate()+days);return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');}
function planNowLocal(){const d=new Date();return {date:planShift(d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0'),0),time:String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0')};}
function planColor(c){return planCatColors[c]||planCatColors.other;}

function planReel(c){
  const names={planned:'Запланирован',waiting_date:'Ждёт новой даты',failed:'Не вышел',published:'Вышел'};
  const warn=c.conflict||c.state==='waiting_date'?'<span class="plan-badge miss" title="В этот день уже выходит пост">Тот же день, что пост</span>':'';
  return '<article class="plan-card reel '+esc(c.state)+'" data-plan-reel="'+esc(c.owner_kind+':'+c.id)+'"><div class="plan-card-top"><span class="plan-time-fixed">'+esc(c.at.slice(11,16))+'</span><span class="plan-cat">🎬 Reels</span><span class="plan-badge '+(c.state==='published'?'ok':c.state==='planned'?'plan':'miss')+'">'+esc(names[c.state]||c.state)+'</span>'+warn+'</div>'
    +'<div class="plan-title">🎬 '+esc(c.title)+'</div>'+(c.state==='failed'&&c.error?'<div class="plan-meta">'+esc(c.error)+'</div>':'')+'</article>';
}
function planCard(c,where){
  if(c.kind==='reel')return planReel(c);
  const color=planColor(c.category),state=c.state||'waiting';
  const deliveries=Object.entries(c.deliveries||{});
  const marks={published:'✓',failed:'✕',unknown:'?',skipped:'–'};
  const chips=state==='published'?'<div class="plan-chips">'+(c.delivering?'<span class="plan-chip busy">отправляю…</span>':'')+deliveries.map(([k,d])=>'<span class="plan-chip '+esc(d.status)+'" title="'+esc(d.error||'')+'">'+esc(planPlatforms[k]?.icon||k)+' '+(marks[d.status]||'')+'</span>').join('')+'</div>':'';
  const time=where==='day'?(state==='planned'?'<input type="time" class="plan-time" value="'+esc(c.at.slice(11,16))+'" data-plan-retime="'+esc(c.id)+'" data-plan-date="'+esc(c.at.slice(0,10))+'" aria-label="Время публикации">':'<span class="plan-time-fixed">'+esc(c.at.slice(11,16))+'</span>'):'';
  const sent=deliveries.filter(([,d])=>d.status==='published').length,failed=deliveries.filter(([,d])=>d.status==='failed').length;
  const badge=state==='published'?(c.delivering?'<span class="plan-badge plan">Отправляю</span>':failed&&!sent?'<span class="plan-badge miss" title="Ни одна площадка не приняла пост">Не вышел</span>':failed?'<span class="plan-badge part">Вышел частично</span>':'<span class="plan-badge ok">Вышел</span>'):state==='missed'||c.missed_at?'<span class="plan-badge miss">Пропущено'+(c.missed_at?' '+esc(planWhen(c.missed_at)):'')+'</span>':state==='planned'?'<span class="plan-badge plan">По плану</span>':'';
  const actions=state==='published'&&failed&&!c.delivering?'<div class="plan-card-actions"><button type="button" data-plan-resend="'+esc(c.id)+'" data-plan-rev="'+esc(c.revision)+'" title="Отправить на площадки, где не вышел">↻ Отправить снова</button></div>':state==='planned'?'<div class="plan-card-actions"><button type="button" data-plan-now="'+esc(c.id)+'" title="Опубликовать сейчас">▶ Сейчас</button><button type="button" data-plan-unplan="'+esc(c.id)+'" title="Вернуть в очередь" aria-label="Вернуть в очередь">↩</button></div>':'';
  const open=planState.open===c.id?'<div class="plan-preview">'+esc(c.body)+(c.chars>400?'…':'')+'</div>':'';
  return '<article class="plan-card '+esc(state)+'" style="--cat:'+color+'" '+(state==='published'?'':'draggable="true" ')+'data-plan-card="'+esc(c.id)+'">'
    +'<div class="plan-card-top">'+time+'<span class="plan-cat">'+esc(categories[c.category]||'Пост')+'</span>'+badge+'</div>'
    +'<button type="button" class="plan-title" data-plan-open="'+esc(c.id)+'">'+esc(c.title)+'</button>'
    +'<div class="plan-meta">'+c.chars+' знаков · '+(((c.langs||planState.data?.publish_langs||['ru']).includes('kk')&&c.has_kk)?'RU + KK':'RU')+'</div>'+open+chips+actions+'</article>';
}
function planDay(day){
  const now=planNowLocal();
  const items=day.items.slice();
  const slotHtml=day.slots.map(t=>{
    const here=items.filter(i=>i.at.slice(11,16)===t);
    here.forEach(i=>items.splice(items.indexOf(i),1));
    const past=day.date<now.date||(day.date===now.date&&t<=now.time);
    return '<div class="plan-slot'+(past?' past':'')+(here.length?' filled':'')+'" '+(past?'':'data-plan-drop="'+esc(day.date+'T'+t)+'"')+'><span class="plan-slot-time">'+esc(t)+'</span>'+(here.length?here.map(i=>planCard(i,'day')).join(''):'<span class="plan-slot-empty">'+(past?'—':'свободно')+'</span>')+'</div>';
  }).join('');
  const extra=items.map(i=>'<div class="plan-slot extra filled">'+planCard(i,'day')+'</div>').join('');
  const edit=planState.editSlots?'<div class="plan-slot-edit">'+day.slots.map(t=>'<span class="plan-slot-pill">'+esc(t)+'<button type="button" data-plan-slot-del="'+day.weekday+'|'+esc(t)+'" aria-label="Убрать окно">×</button></span>').join('')+'<span class="plan-slot-add"><input type="time" id="plan-slot-new-'+day.weekday+'" value="10:00" aria-label="Новое окно"><button type="button" data-plan-slot-add="'+day.weekday+'">+</button></span></div>':'';
  const count=day.items.length;
  return '<section class="plan-day'+(day.today?' today':'')+(day.past?' past':'')+'" '+(day.past?'':'data-plan-daydrop="'+esc(day.date)+'"')+'>'
    +'<header><span class="plan-dow">'+planDays[day.weekday]+'</span><span class="plan-date">'+esc(planDate(day.date))+'</span>'+(day.today?'<span class="plan-today">сегодня</span>':'')+(count?'<span class="plan-count">'+count+'</span>':'')+'</header>'
    +edit+'<div class="plan-slots">'+slotHtml+extra+(!day.past&&!day.slots.length&&!count?'<div class="plan-slot-empty free">Перетащите пост сюда</div>':'')+'</div></section>';
}
function planStats(d){
  const s=d.stats,next=s.next;
  const cats=Object.entries(s.by_category).map(([k,n])=>'<span class="plan-legend-item" style="--cat:'+planColor(k)+'"><i></i>'+esc(categories[k]||'Другое')+' · '+n+'</span>').join('');
  const targets=d.targets.length?d.targets.map(t=>'<span class="plan-target '+esc(t.platform)+'">'+esc(planPlatforms[t.platform]?.icon||'')+' '+esc(planPlatforms[t.platform]?.label||t.platform)+'</span>').join(''):'<span class="plan-target none">Площадки не подключены</span>';
  return '<div class="plan-stats">'
    +'<div class="plan-stat s1"><b>'+s.published+'</b><span>опубликовано на этой неделе</span></div>'
    +'<div class="plan-stat s2"><b>'+s.planned+'</b><span>запланировано</span></div>'
    +'<div class="plan-stat s3"><b>'+s.free_slots+'</b><span>свободных окон впереди</span></div>'
    +'<div class="plan-stat s4"><b>'+s.queue+'</b><span>постов ждут в очереди</span></div>'
    +'<div class="plan-stat s5 wide"><span>Следующая публикация</span><strong>'+(next?esc(next.title):'Пока ничего не запланировано')+'</strong>'+(next?'<em>'+esc(planWhen(next.at))+'</em>':'')+'</div>'
    +'</div><div class="plan-strip"><div class="plan-targets">'+targets+'</div><div class="plan-legend">'+(cats||'<span class="plan-legend-empty">На этой неделе постов пока нет</span>')+'</div></div>';
}
async function renderPlan(){
  clearTimeout(planState.timer);
  const root=$('#publishing-view');root.classList.add('plan-mode');
  let d;
  try{d=await api(planState.start?'/api/plan/week/'+planState.start:'/api/plan');}catch(e){root.innerHTML='<div class="pick-status">'+esc(e.message)+'</div>';return;}
  if(state.view!=='publishing')return;
  planState.data=d;planState.start=d.week_start;
  const end=planShift(d.week_start,6);
  const queue=d.queue.length?d.queue.map(c=>planCard(c,'queue')).join(''):'<p class="plan-queue-empty">Очередь пуста. Новые посты придут в «Подборку» — они появятся здесь.</p>';
  root.innerHTML='<div class="plan-head"><div><h1>План публикаций</h1><p>Перетащите пост из очереди на день и время — в назначенный час он сам уйдёт на все площадки.</p></div>'
    +'<div class="plan-nav"><button type="button" data-plan-week="-7" aria-label="Прошлая неделя">‹</button><span>'+esc(planDate(d.week_start))+' — '+esc(planDate(end))+'</span><button type="button" data-plan-week="7" aria-label="Следующая неделя">›</button><button type="button" data-plan-week="0">Сегодня</button><button type="button" class="plan-langs-default" data-plan-langs="1" title="Язык новых постов по умолчанию">'+((d.publish_langs||['ru']).includes('kk')?'🇷🇺+🇰🇿 По умолчанию RU + KK':'🇷🇺 По умолчанию RU')+'</button>'+'<button type="button" class="'+(planState.editSlots?'primary':'')+'" data-plan-slots="1">'+(planState.editSlots?'Сохранить окна':'Окна недели')+'</button></div></div>'
    +planStats(d)
    +'<div class="plan-board"><aside class="plan-queue" data-plan-queue="1"><h2>Очередь <span>'+d.queue.length+'</span></h2><p>Тяните карточку на день. Сюда же — чтобы снять с плана.</p>'+queue+'</aside>'
    +'<div class="plan-week">'+d.days.map(planDay).join('')+'</div></div>'
    +'<details class="plan-legacy"><summary>Версии и история отправок (текстовый режим)</summary><button type="button" id="plan-legacy-open">Открыть текстовый режим</button></details>';
  const busy=d.days.some(day=>day.items.some(i=>i.delivering));
  planState.timer=setTimeout(()=>{if(state.view==='publishing'&&$('#publishing-view').classList.contains('plan-mode')&&!document.querySelector('.plan-card.dragging')&&!document.activeElement?.matches?.('.plan-time,.plan-slot-add input'))renderPlan();},busy?5000:30000);
}
async function planMove(id,at){
  try{const got=await api('/api/picks/'+encodeURIComponent(id)+'/plan','POST',{at});toast(got&&got.reel_same_day?(got.reel_same_day.published?'В этот день по этому посту уже вышел ролик в Instagram — пост лучше перенести':'В этот день уже стоит ролик по этому посту — перенесите ролик'):at?'Запланировано: '+planWhen(at):'Пост вернулся в очередь');}catch(e){toast(e.message,true);}
  await renderPlan();
}
function planDropAtDay(date){
  // На день без конкретного окна: первое свободное будущее окно, иначе ближайший целый час.
  const day=planState.data.days.find(d=>d.date===date),now=planNowLocal();
  const taken=new Set(day.items.map(i=>i.at.slice(11,16)));
  const slot=day.slots.find(t=>!taken.has(t)&&(date>now.date||t>now.time));
  if(slot)return date+'T'+slot;
  if(date>now.date)return date+'T10:00';
  const h=Math.min(23,Number(now.time.slice(0,2))+1);return date+'T'+String(h).padStart(2,'0')+':00';
}
document.addEventListener('dragstart',e=>{const c=e.target.closest?.('[data-plan-card]');if(!c||state.view!=='publishing')return;e.dataTransfer.setData('text/plain',c.dataset.planCard);e.dataTransfer.effectAllowed='move';c.classList.add('dragging');document.body.classList.add('plan-dragging');});
document.addEventListener('dragend',e=>{document.querySelectorAll('.plan-card.dragging,.plan-over').forEach(n=>n.classList.remove('dragging','plan-over'));document.body.classList.remove('plan-dragging');});
document.addEventListener('dragover',e=>{if(state.view!=='publishing')return;const z=e.target.closest?.('[data-plan-drop],[data-plan-daydrop],[data-plan-queue]');if(!z)return;e.preventDefault();document.querySelectorAll('.plan-over').forEach(n=>n!==z&&n.classList.remove('plan-over'));z.classList.add('plan-over');});
document.addEventListener('drop',e=>{
  if(state.view!=='publishing')return;
  const id=e.dataTransfer.getData('text/plain');if(!id)return;
  const slot=e.target.closest('[data-plan-drop]'),day=e.target.closest('[data-plan-daydrop]'),queue=e.target.closest('[data-plan-queue]');
  if(!slot&&!day&&!queue)return;e.preventDefault();
  if(queue){const c=planState.data.queue.find(q=>q.id===id);if(c&&!c.missed_at)return;planMove(id,null);return;}
  planMove(id,slot?slot.dataset.planDrop:planDropAtDay(day.dataset.planDaydrop));
});
document.addEventListener('change',e=>{const t=e.target.closest?.('[data-plan-retime]');if(!t||!t.value)return;planMove(t.dataset.planRetime,t.dataset.planDate+'T'+t.value);});
document.addEventListener('click',async e=>{
  if(state.view!=='publishing')return;
  const b=e.target.closest('[data-plan-langs],[data-plan-week],[data-plan-slots],[data-plan-slot-del],[data-plan-slot-add],[data-plan-open],[data-plan-unplan],[data-plan-now],[data-plan-resend],#plan-legacy-open');if(!b)return;
  try{
    if(b.dataset.planLangs){const two=(planState.data.publish_langs||['ru']).includes('kk');await api('/api/plan/langs','POST',{langs:two?['ru']:['ru','kk']});toast(two?'По умолчанию посты выходят на русском':'По умолчанию посты выходят на русском и казахском');await renderPlan();return;}
        if(b.id==='plan-legacy-open'){clearTimeout(planState.timer);$('#publishing-view').classList.remove('plan-mode');await renderPublishing();return;}
    if(b.dataset.planWeek!==undefined){const n=Number(b.dataset.planWeek);planState.start=n?planShift(planState.start,n):null;await renderPlan();return;}
    if(b.dataset.planOpen){planState.open=planState.open===b.dataset.planOpen?null:b.dataset.planOpen;await renderPlan();return;}
    if(b.dataset.planSlots){if(planState.editSlots){await api('/api/plan/template','POST',{slots:planState.data.template});toast('Окна недели сохранены');}planState.editSlots=!planState.editSlots;await renderPlan();return;}
    if(b.dataset.planSlotDel){const [d,t]=b.dataset.planSlotDel.split('|');const slots={...planState.data.template};slots[d]=(slots[d]||[]).filter(x=>x!==t);await api('/api/plan/template','POST',{slots});await renderPlan();return;}
    if(b.dataset.planSlotAdd!==undefined){const d=b.dataset.planSlotAdd,v=$('#plan-slot-new-'+d).value;if(!v)return;const slots={...planState.data.template};slots[d]=[...(slots[d]||[]),v];await api('/api/plan/template','POST',{slots});await renderPlan();return;}
    if(b.dataset.planUnplan){await planMove(b.dataset.planUnplan,null);return;}
    if(b.dataset.planResend){b.disabled=true;await api('/api/picks/'+encodeURIComponent(b.dataset.planResend)+'/publish','POST',{revision:Number(b.dataset.planRev)});toast('Отправляю снова');await renderPlan();return;}
    if(b.dataset.planNow){b.disabled=true;await api('/api/picks/'+encodeURIComponent(b.dataset.planNow)+'/plan','POST',{at:'now'});toast('Публикую сейчас');await renderPlan();return;}
  }catch(err){toast(err.message,true);await renderPlan();}
});
