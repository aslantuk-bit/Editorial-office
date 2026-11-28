// «Что решить»: renders the server's decision_items. No decisions are computed here.
(()=>{
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const LABELS={opinion:'Это моё мнение',keep:'Оставляю под свою ответственность',responsibility:'Моё утверждение, под мою ответственность',research:'Искать источник ещё раз',accept:'Принять казахский и английский перевод'};
  const ACCEPT_RU='Принять замену в русском тексте';
  function replaceLabel(material,item){
    if(item.kind==='remark_translation')return 'Исправить перевод';
    const id=item.id.startsWith('remark:')?item.id.slice(7):null;
    const remarks=Array.isArray(material.report?.remarks)?material.report.remarks:[];
    const remark=remarks.find(r=>r.id===id);
    const entry=(remark?.suggestion||[]).find(s=>s.language===remark.language);
    const to=entry?String(entry.to):'';
    if(!to)return 'Заменить';
    return 'Заменить на: '+(to.length>80?to.slice(0,80)+'…':to);
  }
  function label(material,item,action){
    if(action==='keep'&&item.kind==='remark_risk')return 'Понимаю, оставляю';
    if(action==='accept'&&item.kind==='russian')return ACCEPT_RU;
    if(action==='accept'&&item.kind==='model_text')return 'Принять текст на трёх языках';
    return action==='replace'?replaceLabel(material,item):LABELS[action]||action;
  }
  function render(container,material){
    const items=Array.isArray(material?.decision_items)?material.decision_items:[];
    container.hidden=!items.length;
    if(!items.length){container.innerHTML='';return;}
    const left=items.filter(i=>i.blocking).length;
    const readOnly=material?.status==='approved';
    const opinions=readOnly?0:items.filter(i=>(i.actions||[]).includes('opinion')).length;
    container.innerHTML='<details class="decisions-box" open><summary><h3>Что решить</h3><span class="decisions-count">Осталось решить: '+left+'</span></summary>'+
      (opinions>=2?'<button type="button" class="decision-bulk" data-decision-bulk="1">Всё это моё мнение</button>':'')+
      items.map(i=>'<article class="decision-item'+(i.blocking?' blocking':'')+'"><strong>'+esc(i.text)+'</strong>'+(i.detail?'<small>'+esc(i.detail)+'</small>':'')+
        (readOnly?'':'<div class="decision-actions">'+(i.actions||[]).map(a=>'<button type="button" data-decision-item="'+esc(i.id)+'" data-decision-action="'+esc(a)+'">'+esc(label(material,i,a))+'</button>').join('')+'</div>')+'</article>').join('')+'</details>';
  }
  window.Decisions={render};
})();
