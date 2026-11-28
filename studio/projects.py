"""Author-directed publication projects with durable topic decisions and bounded research."""
import copy,json,threading,uuid
from concurrent.futures import ThreadPoolExecutor
from .model_clients import research_client
from .daily import canonical_url
from .pipeline import Pipeline
from .library_research import LibraryResearch
from . import decisions
from .sources import read_source,public_url_shape
from .diagnostics import save_model_output
from .store import Conflict,now,CATEGORIES

SOURCE_LIMIT=7000
OLD_BRIEF_LABEL='СООБРАЖЕНИЯ АВТОРА (направление, не доказательство):'
BRIEF_LABEL='СООБРАЖЕНИЯ АВТОРА (позиция автора):'
AUTO_NOTE='Источники собраны автоматически по вопросам из соображений автора.'
SETTLED=('prepared','ready_for_review','needs_review','changed','approved')

def rejected_urls(store):
    with store.connect() as con:return {row[0] for row in con.execute("SELECT url FROM topic_decisions WHERE status='rejected'")}

class Projects:
    def __init__(self,store,profiles,signer):
        self.store=store;self.profiles=profiles;self.signer=signer
        self.reader=lambda url:read_source(url,prefer_article=True)
        self.model_factory=research_client;self.lock=threading.RLock()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='cloud-project');self.futures={}
    def shutdown(self):self.executor.shutdown(wait=True,cancel_futures=True)
    def _candidate(self,url):
        if not isinstance(url,str) or not public_url_shape(url):raise ValueError('Выберите публичную статью из поиска тем')
        canonical=canonical_url(url)
        bank=self.store.setting('candidate_bank',{})
        item=next((c for c in bank.values() if canonical_url(c['url'])==canonical),None)
        if item is None:raise ValueError('Тема отсутствует в банке. Обновите поиск тем.')
        return item,canonical
    def _cloud(self,data,required=False):
        pid=data.get('provider_id')
        if not pid:
            if required:raise ValueError('Выберите облачную модель с интернет-поиском')
            return None,None
        with self.profiles.lock:
            p=self.profiles.get(pid)
            if p['kind']!='cloud' or p.get('web_search') not in ('responses','anthropic'):raise ValueError('Нужно облачное подключение Responses API или Claude API с интернет-поиском')
            if data.get('allow_external') is not True:raise ValueError('Подтвердите передачу тезисов и найденных источников выбранной облачной модели')
            if data.get('provider_revision')!=self.profiles.revision(p):raise ValueError('Облачное подключение или ключ изменились. Повторно выберите модель.')
            cfg,key=self.profiles.snapshot(pid)
            return self.model_factory(cfg,key_loader=lambda key=key:key),p
    def _searcher(self,data,model,provider):
        # The search role searches and picks sources; the chosen model writes and checks the publication.
        pid=self.store.setting('roles',{}).get('search')
        if model is None or not pid or pid==provider['id']:return model
        with self.profiles.lock:
            p=self.profiles.get(pid)
            if p['kind']!='cloud' or p.get('web_search') not in ('responses','anthropic'):return model
            if data.get('search_provider_revision')!=self.profiles.revision(p):raise ValueError('Подключение для поиска изменилось. Повторно выберите модель.')
            cfg,key=self.profiles.snapshot(pid)
            return self.model_factory(cfg,key_loader=lambda key=key:key)
    @staticmethod
    def _instructions(data):
        brief=data.get('instructions','')
        if not isinstance(brief,str) or not brief.strip() or len(brief)>4000:raise ValueError('Добавьте свои соображения и направление: от 1 до 4000 знаков')
        return brief.strip()
    def _update(self,mid,**fields):
        with self.store.connect() as con:
            con.execute('BEGIN IMMEDIATE');row=con.execute('SELECT data FROM publication_projects WHERE material_id=?',(mid,)).fetchone()
            if not row:raise KeyError(mid)
            project=json.loads(row[0]);project.update(fields,updated_at=now())
            con.execute('UPDATE publication_projects SET data=? WHERE material_id=?',(json.dumps(project,ensure_ascii=False),mid))
        return project
    def get(self,mid):
        with self.store.connect() as con:row=con.execute('SELECT data FROM publication_projects WHERE material_id=?',(mid,)).fetchone()
        if not row:raise KeyError(mid)
        p=json.loads(row[0]);m=self.store.get(mid);p.update(title=m['title'],material_status=m['status'],material_revision=m['revision'],has_draft=any(m.get(k,'').strip() for k in ('body','kk_body','en_body')),source_count=len(m['sources']))
        if p.get('job_id'):
            job=self.store.job(p['job_id']);p['job']=job
            if job['status']=='failed' and p['status'] in ('queued','running'):
                p.update(status='failed',error=job.get('error'))
        p.pop('audit',None);p.pop('audit_historical',None)
        if p['status'] in SETTLED:
            if m['status']=='approved':p.update(status='approved',message='Одобрен автором.')
            else:
                left=sum(1 for item in decisions.open_items(m) if item.get('blocking'))
                if left==0 and m['status']=='ready_for_review':
                    p.update(status='ready_for_review',decisions_left=0,message='Готов к одобрению: откройте проект и нажмите «Одобрить текст».')
                elif left:
                    p.update(status='prepared',decisions_left=left,message='Подготовлен. Осталось решить: %d. Откройте проект — список «Что решить» справа.'%left)
                else:
                    p.update(status='prepared',decisions_left=0,message='Текст изменён после проверки. Откройте проект и нажмите «Проверить».')
        return p
    def list(self):
        # A material removed from the library leaves the project list too; it comes back with the material.
        with self.store.connect() as con:ids=[r[0] for r in con.execute("SELECT p.material_id FROM publication_projects p JOIN materials m ON m.id=p.material_id WHERE json_extract(m.data,'$.archived_at') IS NULL ORDER BY p.rowid DESC")]
        return [self.get(mid) for mid in ids]
    def is_project(self,mid):
        with self.store.connect() as con:return con.execute('SELECT 1 FROM publication_projects WHERE material_id=?',(mid,)).fetchone() is not None
    def start(self,data):
        brief=self._instructions(data);item,url=self._candidate(data.get('url'))
        with self.lock:
            with self.store.connect() as con:existing=con.execute('SELECT material_id FROM publication_projects WHERE source_url=?',(url,)).fetchone()
            if existing:return self.get(existing[0])
            model,provider=self._cloud(data);searcher=self._searcher(data,model,provider)
            with self.store.connect() as con:
                con.execute('BEGIN IMMEDIATE')
                existing=con.execute('SELECT material_id FROM publication_projects WHERE source_url=?',(url,)).fetchone()
                if existing:return self.get(existing[0])
                materials=[json.loads(r[0]) for r in con.execute('SELECT data FROM materials')]
                m=next((m for m in materials if m.get('origin_url') and canonical_url(m['origin_url'])==url),None)
                stamp=now();jid=uuid.uuid4().hex
                if m:
                    status='existing';job=None
                else:
                    m=self.store.new_material(item['title'],item.get('stream') if item.get('stream') in CATEGORIES else 'technology',origin_url=url,created_by=jid)
                    m.update(angle=brief[:600],notes=BRIEF_LABEL+'\n'+brief)
                    self.store._save(con,m,'created');status='queued'
                    job=dict(id=jid,material_id=m['id'],revision=m['revision'],task='project',status='queued',stage='queued',message='Проект в очереди',created_at=stamp,error=None)
                    con.execute('INSERT INTO jobs VALUES(?,?)',(jid,json.dumps(job,ensure_ascii=False)))
                project=dict(material_id=m['id'],source_url=url,original_title=item['title'],instructions=brief,provider_id=provider['id'] if provider else None,provider_name=provider['name'] if provider else None,status=status,job_id=jid if job else None,created_at=stamp,updated_at=stamp,research=[],audit=None,limitations=[],error=None)
                con.execute('INSERT INTO publication_projects VALUES(?,?,?)',(m['id'],url,json.dumps(project,ensure_ascii=False)))
                con.execute('INSERT OR REPLACE INTO topic_decisions VALUES(?,?,?,?)',(url,'selected',m['id'],stamp))
            if job:self.futures[jid]=self.executor.submit(self._run,project,m['revision'],model,searcher)
            return self.get(m['id'])
    def prepare(self,mid,data):
        with self.lock:
            m=self.store.get(mid)
            if m.get('archived_at'):raise ValueError('Материал в архиве')
            p=self.get(mid)
            if p['status'] in ('queued','running'):return p
            has_text=any(m.get(k,'').strip() for k in ('body','kk_body','en_body'))
            check_only=data.get('check_only') is True;regenerate=data.get('regenerate') is True and not check_only
            if has_text and not (check_only or regenerate):raise Conflict('В проекте уже есть текст. Его можно подготовить заново (прежняя версия останется в «Истории») или проверить без перезаписи.')
            model,provider=self._cloud(data,required=True);searcher=self._searcher(data,model,provider)
            brief=self._instructions(data) if 'instructions' in data else p['instructions']
            if data.get('revision',m['revision'])!=m['revision']:raise Conflict('Проект изменился. Обновите его перед запуском.')
            if regenerate and m['status']=='approved':raise Conflict('Проект одобрен. Чтобы подготовить его заново, сначала отправьте его на доработку.')
            jid=uuid.uuid4().hex;job=dict(id=jid,material_id=mid,revision=m['revision'],task='project',check_only=check_only,regenerate=regenerate and has_text,status='queued',stage='queued',message='Проект в очереди',created_at=now(),error=None)
            self.store.reserve_job(mid,job);p=self._update(mid,instructions=brief,provider_id=provider['id'],provider_name=provider['name'],job_id=jid,status='queued',error=None,audit=None,verified_revision=None,research=[],limitations=[])
            self.futures[jid]=self.executor.submit(self._run,p,m['revision'],model,searcher)
            return self.get(mid)
    def decision(self,url,action):
        if action not in ('reject','restore'):raise ValueError('Неизвестное решение по теме')
        if not isinstance(url,str) or not public_url_shape(url):raise ValueError('Нужна публичная ссылка темы')
        canonical=canonical_url(url)
        item,_=self._candidate(url) if action=='reject' else ({},canonical)
        with self.store.connect() as con:
            con.execute('BEGIN IMMEDIATE');old=con.execute('SELECT status FROM topic_decisions WHERE url=?',(canonical,)).fetchone()
            if old and old[0]=='selected':raise Conflict('Тема уже в проекте. Откройте его в проектах для публикации.')
            if action=='reject':
                con.execute('INSERT OR REPLACE INTO topic_decisions VALUES(?,?,NULL,?)',(canonical,'rejected',now()))
                con.execute('INSERT OR REPLACE INTO rejected_topics VALUES(?,?)',(canonical,json.dumps(item,ensure_ascii=False)))
            else:
                row=con.execute('SELECT data FROM rejected_topics WHERE url=?',(canonical,)).fetchone()
                if row:
                    snapshot=json.loads(row[0]);bank_row=con.execute("SELECT data FROM settings WHERE key='candidate_bank'").fetchone();bank=json.loads(bank_row[0]) if bank_row else {}
                    if not any(canonical_url(c['url'])==canonical for c in bank.values()):
                        bank[snapshot['url']]=snapshot
                        con.execute("INSERT OR REPLACE INTO settings VALUES('candidate_bank',?)",(json.dumps(bank,ensure_ascii=False),))
                con.execute("DELETE FROM topic_decisions WHERE url=? AND status='rejected'",(canonical,))
                con.execute('DELETE FROM rejected_topics WHERE url=?',(canonical,))
        return {'url':canonical,'status':'rejected' if action=='reject' else 'available'}
    def filter_research(self,candidates):
        with self.store.connect() as con:
            decisions=dict(con.execute('SELECT url,status FROM topic_decisions'))
            snapshots=[json.loads(r[0]) for r in con.execute("SELECT r.data FROM rejected_topics r JOIN topic_decisions d ON r.url=d.url WHERE d.status='rejected'")]
        active=[];rejected=[];seen=set()
        for c in list(candidates)+snapshots:
            url=canonical_url(c['url'])
            if url in seen:continue
            seen.add(url);status=decisions.get(url)
            if status=='rejected':rejected.append(c)
            elif status!='selected':active.append(c)
        return active,rejected
    def _read(self,url):
        if not public_url_shape(url):raise ValueError('Нужна публичная ссылка источника')
        raw=copy.deepcopy(self.reader(url));text=raw.get('text','')
        if not isinstance(text,str) or not text.strip():raise ValueError('В источнике нет доступного текста')
        source={k:raw[k] for k in ('id','url','title','fetched_at','published_at') if k in raw}
        if not isinstance(source.get('id'),str) or not source['id']:raise ValueError('Не подтверждён идентификатор прочитанного источника')
        source.update(text=text[:SOURCE_LIMIT],read_status='read',provenance='direct',authority='unclassified')
        if len(text)>SOURCE_LIMIT:source.update(is_excerpt=True,original_characters=len(text))
        source['receipt']=self.signer(source)
        links=[l for l in raw.get('links',[]) if isinstance(l,dict) and isinstance(l.get('url'),str) and public_url_shape(l['url'])][:12]
        return source,links
    def _run(self,p,revision,model,searcher=None):
        searcher=searcher or model
        mid,jid=p['material_id'],p['job_id'];job=self.store.job(jid);limitations=[];research=[];sources=[];previous=None
        def progress(stage,message):
            job.update(status='running',stage=stage,message=message,updated_at=now());self.store.job(jid,job)
            self._update(mid,status='running',message=message,limitations=list(limitations),research=list(research))
        try:
            progress('reading','Читаем выбранную статью и сохраняем ваши соображения')
            m=self.store.get(mid)
            if m['revision']!=revision:raise Conflict('Проект изменён автором. Автоматическая подготовка остановлена.')
            sources=copy.deepcopy(m['sources']);links=[];check_only=job.get('check_only',False)
            if not any(canonical_url(s.get('url',''))==p['source_url'] for s in sources):
                try:
                    source,links=self._read(p['source_url']);sources.append(source)
                    m=self.store.revise(mid,revision,{'sources':sources},preserve_draft=True);revision=m['revision']
                except Conflict:raise
                except Exception:limitations.append('Выбранная статья не отдала полный доступный текст; ищем другие основания.')
            if model is None:
                if not sources:raise ValueError('Не удалось прочитать выбранную статью. Замысел сохранён; повторите подготовку после подключения облачной модели.')
                job.update(status='done',stage='awaiting_model',message='Замысел и источник сохранены. Подключите облачную модель с интернет-поиском.')
                self.store.job(jid,job);self._update(mid,status='awaiting_model',message=job['message'],limitations=limitations);return
            if job.get('regenerate'):
                # Search afresh: keep the topic article and the author's own sources, drop what earlier runs found.
                kept=[s for s in sources if s.get('provenance')!='direct' or canonical_url(s.get('url',''))==p['source_url']]
                if kept!=m['sources']:m=self.store.revise(mid,revision,{'sources':kept},preserve_draft=True);revision=m['revision'];sources=m['sources']
            if not check_only:
                gathered=LibraryResearch(self.reader,self.signer,progress,searcher=searcher)
                m,found,missed=gathered.gather(self.store,m,searcher,p['instructions'])
                research.extend(found);limitations.extend(missed);revision=m['revision'];sources=m['sources'];self._update(mid,research=research,limitations=list(limitations))
            if not sources:raise ValueError('Нет прочитанных оснований. Проект сохранён без выдуманного текста.')
            notes=m['notes'].replace(OLD_BRIEF_LABEL,BRIEF_LABEL)
            if AUTO_NOTE not in notes:notes+='\n\n'+AUTO_NOTE
            if notes!=m['notes']:m=self.store.revise(mid,revision,{'notes':notes},preserve_draft=True);revision=m['revision']
            if job.get('regenerate'):
                # The old text stays in the history and comes back if the model fails.
                previous={k:copy.deepcopy(m[k]) for k in ('body','kk_body','en_body','claims')}
                m=self.store.revise(mid,revision,{'body':'','kk_body':'','en_body':'','claims':[]},preserve_draft=True);revision=m['revision']
            progress('preparing','Проверяем текст проекта и его основания' if check_only else 'Готовим проект по вашим тезисам на русском, казахском и английском')
            m=Pipeline(self.store,model,model,progress=progress,author_instructions=p['instructions'],library=True).run(mid,revision,'check' if check_only else 'prepare')
            self._update(mid,status='prepared',message='',audit=None,verified_revision=m['revision'],limitations=limitations,research=research)
            message=self.get(mid)['message']
            job.update(status='done',stage='finished',message=message,result_revision=m['revision']);self.store.job(jid,job)
        except Exception as e:
            save_model_output(self.store,e)
            if previous is not None:
                try:
                    current=self.store.get(mid)
                    if not any(current[k].strip() for k in ('body','kk_body','en_body')):self.store.revise(mid,current['revision'],previous,preserve_draft=True)
                except Exception:pass
            error=str(e) if isinstance(e,(ValueError,Conflict)) else 'Подготовка проекта прервана. Соображения, источники и полученный текст сохранены.'
            job.update(status='failed',stage='failed',error=error,message=error);self.store.job(jid,job)
            self._update(mid,status='failed',error=error,message=error,limitations=limitations,research=research)
