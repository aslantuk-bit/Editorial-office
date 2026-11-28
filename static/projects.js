'use strict';
let projectTimer,projectRequest=0,projectBriefRequest=0;
const projectLabels={queued:'В очереди',running:'Модель работает',awaiting_model:'Ожидает облачную модель',existing:'Материал уже в работе',ready_for_review:'Готов к одобрению',prepared:'Подготовлен: осталось решить',needs_review:'Подготовлен: осталось решить',failed:'Подготовка прервана',changed:'Нужна повторная проверка',approved:'Одобрен автором'};
async function openProjectBrief(candidate,project=null){
 const request=++projectBriefRequest,view=state.view,selection=state.selection,edit=state.editEpoch,previousDialog=dialogEpoch;
 const config=await api('/api/config');
 if(request!==projectBriefRequest||state.view!==view||state.selection!==selection||state.editEpoch!==edit||dialogEpoch!==previousDialog)return;
 const profiles=(config.providers||[]).filter(p=>p.kind==='cloud'&&['responses','anthropic'].includes(p.web_search)&&p.model&&p.base_url),searcher=(config.providers||[]).find(p=>p.id===config.roles?.search&&p.kind==='cloud'&&['responses','anthropic'].includes(p.web_search)),title=candidate.title_ru||candidate.title||project?.title||'Проект публикации';
 let ownDialog;
 modal(project?.has_draft?'Подготовить проект заново':project?'Продолжить подготовку проекта':'Проект публикации',
 '<h3>'+esc(title)+'</h3><p>'+(project?.has_draft?'Модель заново поищет материалы и напишет текст по твоим тезисам. Прежняя версия останется в «Истории». Проверить текст без перезаписи можно в самом проекте кнопкой «Проверить».':'Набросай направление, главный вопрос, свою позицию и желаемый результат. Модель сама найдёт материалы и первоисточники, подготовит три языковые версии и проверит основания.')+'</p><label for="project-instructions">Мои соображения и тезисы</label><textarea id="project-instructions" name="instructions" maxlength="4000" rows="7" required placeholder="Что важно показать? Для кого этот материал? Какую связь с реальной жизнью или ИТ разобрать?">'+esc(project?.instructions||'')+'</textarea><label for="project-provider">Модель для подготовки и проверки</label><select id="project-provider" name="provider_id">'+(profiles.length?profiles.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+' · '+esc(p.model)+'</option>').join(''):'<option value="">Пока не подключена</option>')+'</select><p id="project-cloud-info" class="field-help"></p>'+
 (!profiles.length?'<p class="field-help">Сохраним замысел и выбранную статью в проектах. Затем добавь облачное подключение с интернет-поиском в «Настройках» и продолжи подготовку. Локальная модель не подставляется.</p>':'<p class="field-help">Нажимая «Подготовить проект», ты разрешаешь передать свои тезисы и собранные для этого проекта источники выбранной модели, а для поиска — модели поиска из «Настроек». Поиск и генерация используют API твоего провайдера. Готовый проект потребует твоего финального решения.</p>'),
 async f=>{
  const provider=profiles.find(p=>p.id===f.get('provider_id')),payload={instructions:f.get('instructions'),url:candidate.url,...(provider?{provider_id:provider.id,provider_revision:provider.revision,allow_external:true}:{}),...(provider&&searcher&&searcher.id!==provider.id?{search_provider_revision:searcher.revision}:{}),...(project?{revision:project.material_revision,regenerate:!!project.has_draft}:{})};
  const controls=$$('input,textarea,select,button:not(#cancel-modal)',$('#modal-form')).map(el=>[el,el.disabled]);controls.forEach(([el])=>el.disabled=true);
  let result;try{result=await api(project?'/api/projects/'+project.material_id+'/prepare':'/api/projects','POST',payload);}finally{if(dialogEpoch===ownDialog)controls.forEach(([el,disabled])=>el.disabled=disabled);}
  if(dialogEpoch!==ownDialog||!$('#modal').open||state.view!==view||state.selection!==selection||state.editEpoch!==edit){toast('Проект сохранён в «Проектах для публикации»');return;}
  $('#modal').close();await refresh();if(state.view!==view||state.selection!==selection||state.editEpoch!==edit||state.dirty||dialogEpoch!==ownDialog||$('#modal').open){toast('Проект сохранён в «Проектах для публикации»');return;}await showView('projects',true);toast(provider?'Проект принят. Поиск, подготовка и проверка выполняются в фоне.':'Замысел сохранён. Подключи облачную модель, когда будет удобно.');
 },profiles.length?(project?.has_draft?'Подготовить заново':'Подготовить проект'):'Сохранить замысел');
 ownDialog=dialogEpoch;
 const preferred=[config.roles?.prepare,project?.provider_id].find(id=>profiles.some(p=>p.id===id));if(preferred)$('#project-provider').value=preferred;
 const describe=()=>{const p=profiles.find(p=>p.id===$('#project-provider').value);$('#project-cloud-info').textContent=p?'Передача: '+p.name+' · '+p.base_url+(p.key_present?' · ключ сохранён в macOS':' · API-ключ пока не задан')+(searcher&&searcher.id!==p.id?' · поиск: '+searcher.name:''):'';};$('#project-provider').onchange=describe;describe();$('#project-instructions').focus();
 if(project&&!profiles.length){$('#submit-modal').hidden=true;$('#modal-content').insertAdjacentHTML('beforeend','<button type="button" id="project-add-cloud">Подключить облачную модель</button>');$('#project-add-cloud').onclick=async()=>{$('#modal').close();await showView('settings');providerDialog();};}
}
async function openPublicationProject(id){
 if(!canLeave())return;
 const view=state.view,selection=state.selection,edit=state.editEpoch,dialog=dialogEpoch;
 await refresh();if(state.view!==view||state.selection!==selection||state.editEpoch!==edit||dialogEpoch!==dialog||$('#modal').open)return;
 await showView('library',true);if(state.view!=='library'||state.editEpoch!==edit||dialogEpoch!==dialog)return;await selectMaterial(id);if(state.current?.id===id){state.panel=true;renderEvidence();}
}
async function renderProjects(){
 clearTimeout(projectTimer);const request=++projectRequest;
 const projects=await api('/api/projects');if(state.view!=='projects'||request!==projectRequest)return;
 const view=$('#projects-view');
 view.innerHTML='<h1>Проекты для публикации</h1><p>Твои тезисы → поиск материалов → текст и проверка → список «Что решить» → твоё решение.</p><div class="project-list">'+(projects.length?projects.map(p=>{
  const busy=['queued','running'].includes(p.status),canPrepare=!busy&&!['ready_for_review','approved'].includes(p.status);
  const sources=(p.research||[]).flatMap(r=>r.sources||[]),unique=[...new Map(sources.map(s=>[s.url,s])).values()].slice(0,20);
  return '<article class="publication-project"><div class="project-card-heading"><h2>'+esc(p.title)+'</h2><span class="status">'+esc(projectLabels[p.status]||'Проект')+'</span></div><p class="project-message">'+esc(p.error||p.message||'')+'</p><p class="field-help">'+p.source_count+' прочитанных источников'+(p.provider_name?' · '+esc(p.provider_name):'')+'</p><details><summary>Мои соображения</summary><p class="project-brief">'+esc(p.instructions)+'</p></details>'+((p.limitations||[]).length?'<details><summary>Ограничения поиска и чтения</summary><p class="project-brief">'+esc(p.limitations.join('\n'))+'</p></details>':'')+(unique.length?'<details><summary>Ссылки из интернет-поиска</summary><ul>'+unique.map(s=>'<li><a href="'+esc(safeLink(s.url))+'" target="_blank" rel="noopener noreferrer">'+esc(s.title||s.url)+'</a></li>').join('')+'</ul><p class="field-help">Найденная ссылка не равна прочитанному основанию. Загруженные тексты и связи с утверждениями — в самом проекте.</p></details>':'')+'<div class="project-actions"><button data-open-project="'+esc(p.material_id)+'">Открыть проект</button>'+(canPrepare?'<button class="primary" data-prepare-project="'+esc(p.material_id)+'">'+(p.has_draft?'Подготовить заново':p.status==='awaiting_model'?'Подготовить проект':'Продолжить подготовку')+'</button>':'')+'</div></article>';
 }).join(''):'<div class="empty-projects"><p>Выбери тему в поиске и нажми «Взять в работу». В появившемся окне набросай свои тезисы.</p><button id="projects-find-topics" class="primary">Найти тему</button></div>')+'</div>';
 if($('#projects-find-topics'))$('#projects-find-topics').onclick=()=>showView('research');
 $$('[data-open-project]').forEach(b=>b.onclick=()=>openPublicationProject(b.dataset.openProject).catch(e=>toast(e.message,true)));
 $$('[data-prepare-project]').forEach(b=>b.onclick=async()=>{const p=projects.find(p=>p.material_id===b.dataset.prepareProject);try{await openProjectBrief({title:p.title,url:p.source_url},p);}catch(e){toast(e.message,true);}});
 if(projects.some(p=>['queued','running'].includes(p.status)))projectTimer=setTimeout(()=>{if(state.view==='projects'&&!$('#modal').open)renderProjects().catch(e=>toast(e.message,true));},1500);
}
