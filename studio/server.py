
"""Local-only JSON API and static interface."""
import json
from .morning import AI_NOTE
import mimetypes
import os
import re
import threading
import uuid
import hashlib
import hmac
import secrets
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from .store import Conflict, now
from .pipeline import Pipeline
from .model import Model
from .diagnostics import save_model_output
from .sources import read_source, public_url_shape
from .model_clients import model_client
from . import decisions
from .library_research import LibraryResearch
from .providers import Profiles
from .local_identity import local_identity
from .local_runtime import ModelLease,already_serving
WAIT_FOR_MODEL='Ждём, когда локальная модель будет загружена другой работой: ради фоновых задач она не запускается'
from contextlib import ExitStack
from contextlib import contextmanager
from datetime import datetime,timezone
from zoneinfo import ZoneInfo

STATIC=Path(__file__).resolve().parent.parent/"static"
DEFAULT_MODEL={"base_url":"","model":"","key_env":"EDITORIAL_MODEL_KEY","allow_external":False}
MODEL_FIELDS=set(DEFAULT_MODEL)
MAX_REQUEST=1_000_000
MAX_DRAFT_REQUEST=2_001_024

def allowed_origin(origin,host):
    return origin in (None,"","http://"+host)

def valid_length(value,limit=MAX_REQUEST):
    try: return 0<=int(value)<=limit
    except (ValueError,TypeError): return False

def validate_changes(changes):
    if not isinstance(changes,dict): raise ValueError("Нужен объект изменений")
    if "sources" in changes:
        sources=changes["sources"]
        if not isinstance(sources,list) or len(sources)>40: raise ValueError("Допустимо до 40 источников")
        ids=set()
        for s in sources:
            if not isinstance(s,dict) or not isinstance(s.get("id"),str) or s["id"] in ids:
                raise ValueError("Источники должны иметь уникальные идентификаторы")
            ids.add(s["id"])
            if not all(isinstance(s.get(k,""),str) for k in ("title","url","text")):
                raise ValueError("Текст и ссылка источника должны быть строками")
            if s.get("authority","unclassified") not in ("primary","secondary","unclassified"):
                raise ValueError("Неизвестный тип источника")
            if s.get("read_status") not in ("read","supplied","unread"):
                raise ValueError("Укажите способ получения источника")
    if "claims" in changes: Pipeline.validate_claims(changes["claims"])

class Application:
    def __init__(self,store):
        self.store=store
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="editorial")
        self.pick_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="pick-rewrite")
        self.investigate_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="pick-investigate")
        # Ролики (сценарий, сборка, образцы голоса, отправка видео с ожиданием Instagram) идут отдельно: посты их не ждут.
        self.reel_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="reels")
        self.store.interrupt_jobs()
        self.profiles=Profiles(store)
        from .translations import Translations
        self.translations=Translations(store)
        self.translation_lock=threading.RLock()
        self.translation_future=None
        self.reader_futures={}
        if self.store.setting('translation_worker',{}).get('running'):self.store.set_setting('translation_worker',{'running':False,'message':'Прежний перевод прерван; оригиналы сохранены'})
        from .source_registry import SourceRegistry
        from .research import RegistryResearch
        self.sources=SourceRegistry(store)
        self.sources.install_catalog()
        self.research=RegistryResearch(store)
        self.research_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='source-refresh')
        self.research_lock=threading.Lock()
        self.research_future=None
        if self.store.setting('research_worker',{}).get('running'):
            self.store.set_setting('research_worker',{'running':False,'error':'Прежний обход прерван перезапуском; банк тем сохранён'})
        from .topic_screening import TopicScreening
        self.screening=TopicScreening(store)
        self.screen_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='topic-screening')
        self.screen_lock=threading.Lock();self.screen_future=None
        if self.store.setting('screen_worker',{}).get('running'):self.store.set_setting('screen_worker',{'running':False,'message':'Прежний отбор прерван перезапуском'})
        from .native import NativeConnections
        from .distribution import Distribution
        from .scheduler import Scheduler
        self.accounts=NativeConnections(store)
        self.distribution=Distribution(store,self.accounts)
        if not self.store.setting('native_delivery_migrated',False):
            with self.store.connect() as con:
                con.execute("UPDATE publication_deliveries SET status='blocked',error=?,updated_at=? WHERE target_id!='manual' AND status IN ('planned','queued')",('Прежнее подключение Postiz отключено. Выберите встроенный аккаунт и согласуйте новую отправку.',now()))
                con.execute("INSERT OR REPLACE INTO settings VALUES('native_delivery_migrated','true')")
        self.scheduler=Scheduler(self)
        from .plan import Plan
        self.plan=Plan(self)
        from .personal import PersonalPosts
        self.personal=PersonalPosts(store)
        from .reels.service import Reels
        self.reels=Reels(self)
        self.auth_token=secrets.token_urlsafe(32)
        self.receipt_key=self.store.setting('receipt_key')
        if not self.receipt_key:
            self.receipt_key=secrets.token_hex(32);self.store.set_setting('receipt_key',self.receipt_key)
        from .projects import Projects
        self.projects=Projects(store,self.profiles,self.source_receipt)
    def source_receipt(self,source):
        packet=json.dumps({k:source.get(k) for k in ('id','url','text','fetched_at')},sort_keys=True,ensure_ascii=False).encode()
        return hmac.new(bytes.fromhex(self.receipt_key),packet,hashlib.sha256).hexdigest()
    def normalize_sources(self,sources,current):
        originals={s['id']:s for s in current['sources']}
        for source in sources:
            receipt=source.get('receipt','')
            if isinstance(receipt,str) and hmac.compare_digest(receipt,self.source_receipt(source)):
                source.update(provenance='direct',read_status='read')
            elif source.get('id') in originals and originals[source['id']].get('provenance')=='synthetic' and source.get('text')==originals[source['id']].get('text'):
                source.update(provenance='synthetic',read_status='supplied')
            else:
                was_direct=source.get('provenance')=='direct' or originals.get(source.get('id'),{}).get('provenance')=='direct'
                source.update(provenance='user',read_status='supplied');source.pop('receipt',None);source.pop('found_by',None)
                # Authority a reviewer gave to a direct copy does not survive losing the receipt; the author's own marking does.
                if was_direct and source.get('authority')=='primary':source['authority']='unclassified'
    def config(self):
        saved=self.store.setting("model",DEFAULT_MODEL)
        model={k:saved.get(k,v) for k,v in DEFAULT_MODEL.items()}
        profiles=self.profiles.list();roles=self.store.setting('roles',{})
        selected=next((p for p in profiles if p['id']==roles.get('prepare')),model)
        legacy_key=os.environ.get(model['key_env'],'')
        private_key_version=hmac.new(bytes.fromhex(self.receipt_key),legacy_key.encode(),hashlib.sha256).hexdigest()
        return {"model":model,"feeds":[s["url"] for s in self.sources.list() if s["enabled"]],"timezone":"Asia/Almaty",
                "providers":profiles,"roles":roles,"author_name":local_identity()['author_name'],
                "model_configured":bool(selected.get("base_url") and selected.get("model")),
                "key_present":bool(legacy_key),"model_revision":hashlib.sha256((json.dumps(model,sort_keys=True)+private_key_version).encode()).hexdigest()}
    def _configured(self,role,allow_external,cloud_consent,research=False):
        roles=self.store.setting('roles',{})
        pid=roles.get(role) or roles.get('prepare')
        if pid:
            metadata=self.profiles.get(pid);cfg=self.profiles.config(pid);revision=self.profiles.revision(metadata)
        else:
            current=self.config();cfg=current['model'];revision=current['model_revision']
        if cfg.get('allow_external') and allow_external is not True:
            raise ValueError('Передача этого материала в облако требует вашего подтверждения')
        if cfg.get('allow_external') and (not isinstance(cloud_consent,dict) or cloud_consent.get(pid or 'legacy')!=revision):
            raise ValueError('Облачное подключение или его ключ изменились. Повторите подтверждение для текущего адреса и модели.')
        if pid:cfg,key=self.profiles.snapshot(pid)
        else:key=os.environ.get(cfg['key_env'],'')
        return model_client(cfg,key_loader=lambda key=key:key,research=research)
    def model_pair(self,task,allow_external,cloud_consent=None,library=False):
        if task=='human_check':return None,None
        if task=='reels':
            with self.profiles.lock:provider=self._configured('reels',allow_external,cloud_consent)
            return provider,provider
        searching=library and task in ('prepare','research')
        with self.profiles.lock:
            provider=self._configured('prepare' if task=='prepare' or searching else 'review',allow_external,cloud_consent,research=searching)
            reviewer=self._configured('review',allow_external,cloud_consent) if task=='prepare' or searching else provider
        return provider,reviewer
    def reel_models(self,allow_external=None,cloud_consent=None):
        # Reel scripts use the «reels» role, or the prepare role when it is empty; cloud consent is the one given for the morning schedule.
        consent=cloud_consent if cloud_consent is not None else self.schedule_consent()
        allow=bool(consent) if allow_external is None else allow_external
        with self.profiles.lock:return [self._configured('reels',allow,consent)]
    def search_model(self,allow_external,cloud_consent=None,research=True):
        # Web search, picking sources and the daily topic; the publication itself is written and checked by the prepare and review roles.
        with self.profiles.lock:return self._configured('search',allow_external,cloud_consent,research=research)
    def network_ready(self):
        # Waking from sleep, the scheduler runs before Wi-Fi is back; no name resolves then.
        from .sources import _resolve
        hosts=[urlsplit(s['url']).hostname for s in self.sources.list() if s.get('enabled')][:1]+['api.anthropic.com']
        for host in dict.fromkeys(h for h in hosts if h):
            try:
                if _resolve(host,443):return True
            except Exception:continue
        return False
    @contextmanager
    def model_lease(self,provider,reviewer,progress=None,searcher=None):
        configs=[m.config for m in (provider,reviewer,searcher) if m is not None and m.config.get('local_runtime')]
        if len({cfg['model'] for cfg in configs})>1:raise ValueError('Выберите одну локальную модель или облачную проверку')
        with ExitStack() as leases:
            if configs:leases.enter_context(ModelLease(configs[0],progress=progress))
            yield
    def start_daily(self,allow_external=False,force=False,cloud_consent=None,day=None):
        """Утренняя подборка: три коротких поста, автор только выбирает."""
        from .morning import MorningPicks
        if not isinstance(force,bool):raise ValueError('Неверный режим повторного поиска')
        day=day or datetime.now(ZoneInfo('Asia/Almaty')).date().isoformat()
        previous=self.store.daily_run(day)
        if previous and (previous['status'] in ('queued','running') or previous.get('material_id') or (previous['status']=='done' and not force)):
            return previous
        if not any(r['enabled'] for r in self.sources.list()) and not self.store.setting('candidate_bank',{}):raise ValueError('Включите публичные источники перед подготовкой выпуска')
        provider,reviewer=self.model_pair('prepare',allow_external,cloud_consent)
        selector=self.search_model(allow_external,cloud_consent,research=False)
        job,fresh=self.store.reserve_daily(day,uuid.uuid4().hex,force=force)
        if not fresh:return job
        def progress(stage,message):
            job.update(stage=stage,message=message,updated_at=now());self.store.update_daily(job)
        def execute():
            job['status']='running';self.store.update_daily(job);service=None
            try:
                service=MorningPicks(self.store,provider,reviewer,selector,discoverer=lambda:self.research.run(),signer=self.source_receipt,progress=progress,
                                     lease_factory=lambda:self.model_lease(provider,reviewer,progress,searcher=selector))
                result=service.run(day.split('+')[0],job['id'])
                job.update(result,status='done',stage='finished',updated_at=now())
            except Exception as e:
                job.update(status='failed',stage='failed',error=str(e) if isinstance(e,ValueError) else 'Подборка прервана. Готовые посты сохранены.',updated_at=now())
                save_model_output(self.store,e)
            errors=getattr(service,'errors',None)
            if isinstance(errors,list) and errors:job['attempt_errors']=[str(x) for x in errors[-12:]]
            self.store.update_daily(job)
        self.executor.submit(execute)
        return job
    def schedule_consent(self):
        # The author already allowed these cloud models for the morning schedule; the same consent covers «Подобрать ещё».
        schedule=self.store.setting('daily_schedule',{}) or {}
        return schedule.get('cloud_consent') or {}
    def start_more_picks(self):
        today=datetime.now(ZoneInfo('Asia/Almaty')).date().isoformat()
        with self.store.connect() as con:
            rows=[json.loads(r[0]) for r in con.execute("SELECT data FROM daily_runs WHERE day=? OR day LIKE ?",(today,today+'+%'))]
        running=next((r for r in rows if r['status'] in ('queued','running')),None)
        if running:return running
        consent=self.schedule_consent()
        day=today if not any(r['day']==today for r in rows) else today+'+'+datetime.now(timezone.utc).strftime('%H%M%S')
        return self.start_daily(allow_external=bool(consent),cloud_consent=consent,day=day)
    def picks_view(self):
        today=datetime.now(ZoneInfo('Asia/Almaty')).date().isoformat()
        materials=[m for m in self.store.list() if m.get('pick') and not m.get('archived_at')]
        from .series import is_series,group
        series=[m for m in materials if is_series(m)]
        materials=[m for m in materials if not is_series(m)]
        waiting=sorted([m for m in materials if m['status']!='approved'],key=lambda m:m['created_at'],reverse=True)
        def still_here(m):
            # Опубликованный пост уходит из «Подборки» (он в «Библиотеке» → «Опубликованные» и в календаре);
            # остаётся, пока отправка идёт или на какой-то площадке не удалась.
            p=m['pick'];ds=(p.get('deliveries') or {}).values()
            return not p.get('published_at') or (self.store.active_job(m['id']) or {}).get('task')=='deliver_pick' or any(d.get('status') in ('failed','unknown') for d in ds)
        chosen=sorted([m for m in materials if m['status']=='approved' and still_here(m)],key=lambda m:m['pick'].get('published_at',''),reverse=True)[:6]
        with self.store.connect() as con:
            runs=[json.loads(r[0]) for r in con.execute("SELECT data FROM daily_runs WHERE day=? OR day LIKE ?",(today,today+'+%'))]
        runs.sort(key=lambda r:r.get('created_at',''))
        run=runs[-1] if runs else None
        if run and run['status']=='failed':
            # Сбои не вываливаются на автора: он видит, что подборка повторится сама.
            retries=self.store.setting('morning_retries',{}).get(today,0)
            auto=retries<3 and run['day']==today and self.scheduler.status()['schedule']['enabled']
            run={'status':'retrying' if auto else 'failed','day':run['day'],'message':'Подборка задержалась, повторим сама' if auto else 'Не получилось. Нажмите «Подобрать ещё» ещё раз чуть позже.'}
        busy={m['id']:(self.store.active_job(m['id']) or {}).get('task') for m in materials+series}
        from .cover import style_of,STYLES
        from .series import own_style
        from .posters import LAYOUTS
        from .morning import MANNERS
        import hashlib
        def arguments_fresh(m):
            a=(m.get('pick') or {}).get('arguments') or {}
            return bool(a) and a.get('body_sha')==hashlib.sha256(m['body'].encode()).hexdigest()
        view=lambda m:{k:m.get(k) for k in ('id','revision','title','body','kk_body','en_body','origin_url','category','status','created_at','pick')}|{'cover_style':own_style(m) or style_of(m),'rewriting':busy[m['id']] in ('simpler','rephrase'),'checking':busy[m['id']]=='arguments','arguments_fresh':arguments_fresh(m),'reel':self.reels.list_view('pick',m['id']),'translating':busy[m['id']]=='translate_pick','delivering':busy[m['id']]=='deliver_pick'}
        targets=[{'platform':a['platform'],'name':a.get('remote_name') or a['name']} for a in self.pick_targets()]
        blocks=[{**b,'posts':[view(m) for m in b['posts']]} for b in group(series)]
        return {'waiting':[view(m) for m in waiting],'chosen':[view(m) for m in chosen],'series':blocks,'run':run,'schedule':self.scheduler.status()['schedule'],'targets':targets,'ai_note':AI_NOTE,'publish_langs':self.store.setting('publish_langs',['ru']),
                'manners':{k:v[0] for k,v in MANNERS.items()},'covers':{**STYLES,**LAYOUTS}}
    def _cover_pick(self,id):
        m=self.store.get(id)
        if not m.get('pick'):raise ValueError('Это не пост подборки')
        if m['status']=='approved':raise ValueError('Пост уже выбран для публикации')
        return m
    def pick_cover_form(self,id):
        from .posters import form
        m=self.store.get(id);spec=(m.get('pick') or {}).get('cover_spec')
        return {'fields':form(m['title'],spec),'chosen':bool(spec)}
    def choose_pick_cover(self,id,revision,spec):
        """«Пересобрать обложку»: выбранный вариант становится своей обложкой поста; текст поста не меняется."""
        from .posters import chosen
        m=self._cover_pick(id)
        if self.store.active_job(id):raise Conflict('Дождитесь, пока закончится текущее действие')
        if revision!=m['revision']:raise Conflict('Пост изменился в другом окне, обновите страницу')
        return self.store.update_pick(id,revision,{'pick':{**m['pick'],**chosen(self.store,id,m['pick'],m['title'],spec)}})
    def restore_pick_cover(self,id,revision):
        m=self._cover_pick(id);pick=dict(m['pick'])
        if self.store.active_job(id):raise Conflict('Дождитесь, пока закончится текущее действие')
        if not pick.pop('cover_spec',None):raise ValueError('Обложку этого поста не пересобирали')
        before=pick.pop('cover_before',None);pick.pop('cover_file',None);pick.pop('cover_title',None)
        if before:pick['cover_file']=before
        return self.store.update_pick(id,revision,{'pick':pick})
    def start_simpler(self,id,revision):
        return self.start_rephrase(id,revision,'simpler')
    def _pick_job(self,id,revision,task,message):
        material=self.store.get(id)
        if not material.get('pick'):raise ValueError('Это не пост подборки')
        if material.get('archived_at'):raise ValueError('Материал в архиве')
        if material['revision']!=revision:raise Conflict('Пост изменился. Обновите страницу.')
        consent=self.schedule_consent()
        provider,reviewer=self.model_pair('prepare',bool(consent),consent)
        job=dict(id=uuid.uuid4().hex,material_id=id,task=task,status='queued',message=message,created_at=now(),error=None)
        self.store.reserve_job(id,job)
        return material,provider,reviewer,job
    def start_rephrase(self,id,revision,mode):
        """«Переформулировать»: проще, короче или другой манерой. Перевод и сверка фактов делаются заново."""
        from .morning import MorningPicks,REPHRASE,REPHRASE_NAMES
        if mode not in REPHRASE:raise ValueError('Неизвестный вариант переформулировки')
        material,provider,reviewer,job=self._pick_job(id,revision,'rephrase','Переформулирую: '+REPHRASE_NAMES[mode].lower())
        def execute():
            job['status']='running';self.store.job(job['id'],job)
            try:
                service=MorningPicks(self.store,provider,reviewer,None,signer=self.source_receipt)
                post,fixes,langs,manner=service.rephrase(material,mode)
                pick={k:v for k,v in material['pick'].items() if k!='arguments'}
                pick.update(kk_title=langs['kk_title'],en_title=langs['en_title'],fixes=fixes,rewrites=material['pick'].get('rewrites',0)+1)
                if manner:pick['manner']=manner
                self.store.update_pick(id,revision,{'title':post['title'],'body':post['body'],'kk_body':langs['kk_body'],'en_body':langs['en_body'],'pick':pick})
                job.update(status='done',message='Готово')
            except Exception as e:
                job.update(status='failed',error=str(e) if isinstance(e,ValueError) else 'Не получилось переформулировать')
                save_model_output(self.store,e)
            self.store.job(job['id'],job)
        self.pick_executor.submit(execute)
        return job
    def start_arguments(self,id,revision,deep=False):
        """«Проверить доводы»: по источнику или «Расследовать» с глубоким веб-поиском. Итог виден, пока текст не изменился."""
        from .morning import MorningPicks
        import hashlib
        if not isinstance(deep,bool):raise ValueError('Неверный режим проверки')
        material,provider,reviewer,job=self._pick_job(id,revision,'arguments','Расследую: ищу по вопросу в сети' if deep else 'Проверяю доводы')
        searcher=self.search_model(True,self.schedule_consent()) if deep else None
        def execute():
            job['status']='running';self.store.job(job['id'],job)
            try:
                service=MorningPicks(self.store,provider,reviewer,None,signer=self.source_receipt)
                result=service.investigate(material,searcher) if deep else service.check_arguments(material)
                result.update(body_sha=hashlib.sha256(material['body'].encode()).hexdigest(),checked_at=now())
                self.store.update_pick(id,revision,{'pick':{**material['pick'],'arguments':result}})
                job.update(status='done',message='Готово')
            except Exception as e:
                job.update(status='failed',error=str(e) if isinstance(e,ValueError) else 'Не получилось проверить доводы')
                save_model_output(self.store,e)
            self.store.job(job['id'],job)
        # Расследование идёт минутами: отдельная очередь, чтобы не держать переводы и публикацию других постов.
        (self.investigate_executor if deep else self.pick_executor).submit(execute)
        return job
    def apply_arguments(self,id,revision):
        """«Исправить»: подставляет исправленный проверкой вариант и обновляет перевод."""
        material=self.store.get(id)
        if not material.get('pick'):raise ValueError('Это не пост подборки')
        if self.store.active_job(id):raise Conflict('Дождитесь, пока закончится текущее действие')
        args=material['pick'].get('arguments') or {}
        fixed=args.get('fixed')
        if not fixed:raise ValueError('Исправлять нечего')
        import hashlib
        if args.get('body_sha')!=hashlib.sha256(material['body'].encode()).hexdigest():raise Conflict('Текст изменился после проверки. Проверьте доводы заново.')
        pick={**material['pick'],'arguments':{**args,'fixed':None,'applied_at':now()}}
        result=self.store.update_pick(id,revision,{'title':fixed['title'],'body':fixed['body'],'pick':pick})
        self.start_pick_translation(id)
        return result
    def edit_pick(self,id,revision,lang,title,body):
        """Правка автора в карточке. Русскую правку переводим сами; факты не перепроверяем: это текст автора."""
        if lang not in ('ru','kk','en'):raise ValueError('Неизвестный язык')
        if not isinstance(title,str) or not isinstance(body,str) or not title.strip() or not body.strip():raise ValueError('Заголовок и текст не могут быть пустыми')
        if len(title)>300 or len(body)>20000:raise ValueError('Слишком длинный текст')
        material=self.store.get(id)
        if not material.get('pick'):raise ValueError('Это не пост подборки')
        if self.store.active_job(id):raise Conflict('Дождитесь, пока закончится перевод или переписывание')
        title=title.strip();body=body.strip()
        if lang=='ru':
            changed=title!=material['title'] or body!=material['body']
            result=self.store.update_pick(id,revision,{'title':title,'body':body,'pick':{**material['pick'],'edited_by_author':True}})
            if changed:self.start_pick_translation(id)
            return result
        field,key=('kk_body','kk_title') if lang=='kk' else ('en_body','en_title')
        return self.store.update_pick(id,revision,{field:body,'pick':{**material['pick'],key:title}})
    def translate_pick(self,id):
        """«Перевести»: казахский и английский по русскому тексту (посты серии приходят без перевода)."""
        material=self.store.get(id)
        if not material.get('pick'):raise ValueError('Это не пост подборки')
        if material['status']=='approved':raise ValueError('Пост уже выбран для публикации')
        if self.store.active_job(id):raise Conflict('Дождитесь, пока закончится текущее действие')
        return self.start_pick_translation(id)
    def start_pick_translation(self,id):
        from .morning import MorningPicks
        consent=self.schedule_consent()
        provider,reviewer=self.model_pair('prepare',bool(consent),consent)
        job=dict(id=uuid.uuid4().hex,material_id=id,task='translate_pick',status='queued',message='Обновляю перевод',created_at=now(),error=None)
        self.store.reserve_job(id,job)
        def execute():
            job['status']='running';self.store.job(job['id'],job)
            try:
                service=MorningPicks(self.store,provider,reviewer,None)
                for _ in range(3):
                    m=self.store.get(id)
                    langs=service.translate({'title':m['title'],'body':m['body']})
                    if not langs['kk_body'] or not langs['en_body']:raise ValueError('Перевод не получился')
                    try:
                        self.store.update_pick(id,m['revision'],{'kk_body':langs['kk_body'],'en_body':langs['en_body'],'pick':{**m['pick'],'kk_title':langs['kk_title'],'en_title':langs['en_title']}})
                        break
                    except Conflict:continue
                job.update(status='done',message='Готово')
            except Exception as e:
                job.update(status='failed',error=str(e) if isinstance(e,ValueError) else 'Перевод не обновился')
            self.store.job(job['id'],job)
        self.pick_executor.submit(execute)
        return job
    PICK_PLATFORMS=('telegram','facebook','instagram')
    def pick_targets(self):
        return [a for a in self.accounts.public()['accounts'] if a['platform'] in self.PICK_PLATFORMS and a.get('verified') and a.get('key_present')]
    def publish_pick(self,id,revision):
        material=self.store.get(id)
        if material['status']!='approved':material=self.store.publish_pick(id,revision)
        if self.pick_targets() and not self.store.active_job(id):self.start_pick_delivery(id)
        return material
    def pick_cover(self,id):
        """Instagram cover preview: exactly the picture start_pick_delivery will render for this title."""
        import base64
        from .cover import render_cover,style_of
        from .series import cover_jpeg,own_style
        m=self.store.get(id)
        if not m.get('pick'):raise KeyError(id)
        own=cover_jpeg(self.store,m)
        if own is not None:return {'id':id,'title':m['title'],'style':own_style(m),'image':'data:image/jpeg;base64,'+base64.b64encode(own).decode()}
        title=m['title'];style=style_of(m);key=(title,style);cache=self.__dict__.setdefault('_cover_cache',{})
        if key not in cache:
            if len(cache)>=24:cache.pop(next(iter(cache)))
            cache[key]='data:image/jpeg;base64,'+base64.b64encode(render_cover(title,style=style)).decode()
        return {'id':id,'title':title,'style':style,'image':cache[key]}
    def start_pick_delivery(self,id,load=None,record=None,platforms=None):
        """Отправка на подключённые площадки. load/record/platforms нужны «Личному»: его пост не материал,
        он приходит в виде материала (PersonalPosts.as_material) и уходит только на отмеченные площадки."""
        load=load or self.store.get;record=record or self.store.set_pick_delivery
        job=dict(id=uuid.uuid4().hex,material_id=id,task='deliver_pick',status='queued',message='Публикую',created_at=now(),error=None)
        self.store.reserve_job(id,job)
        def execute():
            import time as _time
            from .delivery import DeliveryUnknown
            job['status']='running';self.store.job(job['id'],job)
            try:
                client=self.accounts.client();cover={}
                def cover_media(m):
                    # One cover per job, hosted on the author's page; every platform gets the same picture.
                    from .cover import style_of
                    title=m['title'];style=style_of(m)
                    if title not in cover and not title.strip() and not (m.get('pick') or {}).get('cover_file'):
                        cover[title]=ValueError('Для Instagram нужна обложка: дайте посту заголовок')
                    if title not in cover:
                        page=next((a for a in client.accounts if a['platform']=='facebook' and a.get('verified')),None)
                        if not page:cover[title]=ValueError('Для обложки подключите Facebook-страницу')
                        else:
                            try:
                                from .cover import render_cover,host_on_facebook_page,clean_title
                                from .series import cover_jpeg
                                jpeg=cover_jpeg(self.store,m) or render_cover(title,style=style)
                                cover[title]={'kind':'image','url':host_on_facebook_page(page['target'],page['token'],jpeg),'alt_text':clean_title(title)}
                            except Exception as e:cover[title]=e if isinstance(e,ValueError) else ValueError('Обложка не получилась')
                    return cover[title]
                for account in self.pick_targets():
                    platform=account['platform']
                    if platforms is not None and platform not in platforms:continue
                    m=load(id)
                    done=(m['pick'].get('deliveries') or {}).get(platform,{})
                    if done.get('status')=='published' and (done.get('comment') or {}).get('status')=='failed' and done.get('post_id'):
                        # пост уже вышел, не дошёл только казахский комментарий: повторяем его одного
                        record(id,platform,{**done,'comment':self._kk_comment(client,account,platform,done['post_id'],m,done['comment'].get('ids'))});continue
                    if done.get('status') in ('published','unknown'):continue   # never post twice
                    from .compose import compose,langs_of,LIMITS
                    langs=langs_of(m,self.store.setting('publish_langs',['ru']));note=None;kk_after=False
                    content,footer=compose(m,langs)
                    if langs!=['ru'] and len(content)+len(footer)+2>LIMITS.get(platform,63206):
                        # Два языка не влезли. Instagram и Facebook: русский — постом, казахский — первым комментарием
                        # (решение автора 13.12.2026). Telegram: как раньше, уходит русский.
                        content,footer=compose(m,['ru'])
                        if platform in ('instagram','facebook'):kk_after=True;note='Казахский текст — первым комментарием'
                        else:note='Два языка не поместились в лимит площадки — ушёл русский'
                    if m.get('no_ai_note'):footer=None   # свой пост автора из «Личного»: без строки об ИИ
                    if not m['title'].strip():content=content.lstrip()
                    media=cover_media(m)
                    if isinstance(media,Exception):
                        if platform=='instagram':
                            record(id,platform,{'status':'skipped' if 'подключите' in str(media) else 'failed','error':str(media)});continue
                        media=None   # Telegram and Facebook still get the text
                    try:
                        result=client.create_post(account['id'],platform,content,media,footer=footer)
                        for _ in range(10):
                            if not (isinstance(result,dict) and result.get('pending')):break
                            _time.sleep(30);result=client.create_post(account['id'],platform,content,media,pending=result,footer=footer)
                        post_id=result.get('post_id') if isinstance(result,dict) else None
                        entry={'status':'published' if post_id else 'unknown','post_id':post_id,'account':account.get('remote_name') or account['name'],'langs':langs,**({'note':note} if note else {})}
                        if kk_after and post_id:
                            record(id,platform,{**entry,'comment':{'status':'sending'}})
                            entry['comment']=self._kk_comment(client,account,platform,post_id,m)
                        elif kk_after:entry.update(langs=['ru'],note='Пост не подтверждён — казахский комментарий не отправлялся')
                        if not kk_after and note:entry['langs']=['ru']
                        record(id,platform,entry)
                    except DeliveryUnknown as e:
                        record(id,platform,{'status':'unknown','error':str(e)})
                    except Exception as e:
                        record(id,platform,{'status':'failed','error':str(e) if isinstance(e,ValueError) else 'Площадка не ответила'})
                job.update(status='done',message='Готово')
            except Exception as e:
                job.update(status='failed',error=str(e) if isinstance(e,ValueError) else 'Публикация прервана')
            self.store.job(job['id'],job)
        self.pick_executor.submit(execute)
        return job
    def _kk_comment(self,client,account,platform,post_id,m,sent=None):
        """Казахский текст комментарием к уже вышедшему посту. sent — части, ушедшие в прошлый раз: их не повторяем."""
        from .compose import kk_comment
        from .delivery import DeliveryUnknown
        parts=kk_comment(m,platform,ai_note=not m.get('no_ai_note'));ids=list(sent or [])
        if not parts:return {'status':'failed','error':'Нет казахского текста','ids':ids}
        try:
            for part in parts[len(ids):]:ids.append(client.add_comment(account['id'],platform,post_id,part))
            return {'status':'published','ids':ids}
        except DeliveryUnknown as e:return {'status':'unknown','error':str(e),'ids':ids}
        except Exception as e:return {'status':'failed','error':str(e) if isinstance(e,ValueError) else 'Площадка не ответила','ids':ids}
    def start_personal_translation(self,id):
        """Казахский перевод поста «Личного» по русскому тексту: тот же переводчик и модель, что в «Подборке»."""
        from .morning import MorningPicks
        self.personal.get(id)
        consent=self.schedule_consent()
        provider,reviewer=self.model_pair('prepare',bool(consent),consent)
        job=dict(id=uuid.uuid4().hex,material_id=id,task='translate_personal',status='queued',message='Обновляю перевод',created_at=now(),error=None)
        self.store.reserve_job(id,job)
        def execute():
            job['status']='running';self.store.job(job['id'],job)
            try:
                service=MorningPicks(self.store,provider,reviewer,None)
                for _ in range(3):
                    post=self.personal.get(id);source=(post.get('title') or '',post['body'])
                    langs=service.translate({'title':source[0],'body':source[1]})
                    if not langs['kk_body']:raise ValueError('Перевод не получился: модель не ответила')
                    try:self.personal.set_translation(id,source,langs['kk_title'] if source[0] else '',langs['kk_body']);break
                    except Conflict:continue
                job.update(status='done',message='Готово')
            except Exception as e:
                error=str(e) if isinstance(e,ValueError) else 'Перевод не обновился'
                job.update(status='failed',error=error)
                try:self.personal.set_translation_error(id,error)
                except Exception:pass
            self.store.job(job['id'],job)
        self.pick_executor.submit(execute)
        return job
    def deliver_personal(self,id,platforms):
        """«Опубликовать на площадках» из «Личного»: сразу, вне графика, только на отмеченные площадки."""
        self.personal.get(id)
        names={a['platform'] for a in self.pick_targets()}
        if not isinstance(platforms,list) or not platforms or not all(isinstance(p,str) for p in platforms):raise ValueError('Отметьте, куда отправить пост')
        missing=[p for p in platforms if p not in names]
        if missing:raise ValueError('Площадка не подключена: '+', '.join(missing))
        return self.start_pick_delivery(id,load=self.personal.as_material,record=self.personal.set_delivery,platforms=platforms)
    def dismiss_pick(self,id,revision):
        material=self.store.get(id)
        if not material.get('pick'):raise ValueError('Это не пост подборки')
        result=self.store.archive(id,revision,True)
        url=material.get('origin_url')
        if url:
            # «Не то» учит отбор: тема больше не предлагается.
            with self.store.connect() as con:
                con.execute('INSERT OR REPLACE INTO topic_decisions VALUES(?,?,NULL,?)',(url,'rejected',now()))
                con.execute('INSERT OR REPLACE INTO rejected_topics VALUES(?,?)',(url,json.dumps({'url':url,'title':material['pick'].get('source_title') or material['title']},ensure_ascii=False)))
        return result
    def start_research(self,full=False):
        if type(full) is not bool:raise ValueError('Неверный режим обхода')
        with self.research_lock:
            if self.research_future is None or self.research_future.done():
                self.store.set_setting('research_worker',{'running':True,'started_at':now(),'message':'Проверяем публичные источники'})
                def execute():
                    try:self.research.run(full=full)
                    except Exception:self.store.set_setting('research_worker',{'running':False,'finished_at':now(),'error':'Обход прерван; сохранённые темы доступны'})
                self.research_future=self.research_executor.submit(execute)
        return self.research_result()
    def research_result(self):
        from .research import filter_candidates,topic_eligible
        result=self.store.setting('research',{'candidates':[],'coverage':[]})
        current={c['url'] for c in result['candidates']}
        bank=self.store.setting('candidate_bank',{})
        items=[{**c,'cached':c['url'] not in current} for c in bank.values() if topic_eligible(c)]
        # Explicitly retain older saved topics as evergreen, without representing them as fresh news.
        fresh=filter_candidates(items,datetime.now(timezone.utc));seen={c['url'] for c in fresh}
        result['candidates']=fresh+[{**c,'freshness':'archive','cached':True} for c in items if c['url'] not in seen]
        result['worker']=self.store.setting('research_worker',{})
        result['sources']=self.sources.list()
        result['candidates']=self.translations.enrich(result['candidates'])
        result['translation_worker']=self.store.setting('translation_worker',{})
        result['candidates'],result['rejected_candidates']=self.projects.filter_research(result['candidates'])
        result['candidates'],result['screened_out']=self.screening.split(result['candidates'])
        result['screen_worker']=self.store.setting('screen_worker',{})
        result['screen_enabled']=bool(self.store.setting('roles',{}).get('screen'))
        result['rejected_candidates']=self.translations.enrich(result['rejected_candidates'])
        result['history_count']=len(self.store.setting('research_runs',[]))
        return result
    @staticmethod
    def variant_view(variant):
        if variant.get('format')=='markdown':
            from .formatting import markdown_to_telegram_html
            return {**variant,'preview_html':markdown_to_telegram_html(variant['content'])}
        return variant

    def material_view(self,m):
        view=self.translations.enrich([{'title':m['title'],'url':'material:'+m['id']}])[0]
        try:items=decisions.open_items(m)
        except Exception:items=[]
        out={**m,**{k:view[k] for k in ('title_original','title_ru','translation_status')},'decision_items':items,'project':self.projects.is_project(m['id'])}
        if m.get('pick'):out['reel']=self.reels.list_view('pick',m['id'])
        return out
    def translation_model(self):
        # Automatic reading copies stay on this Mac; cloud profiles are never a fallback.
        with self.profiles.lock:
            entries=self.profiles.list();preferred=self.store.setting('roles',{}).get('prepare')
            local=[p for p in entries if p.get('kind')=='local' and p.get('base_url') and p.get('model')]
            chosen=next((p for p in local if p['id']==preferred),None) or next(iter(local),None)
            if chosen:cfg,key=self.profiles.snapshot(chosen['id'])
            else:
                cfg=self.config()['model'];key=os.environ.get(cfg['key_env'],'')
            if cfg.get('allow_external') or urlsplit(cfg.get('base_url','')).hostname not in ('localhost','127.0.0.1','::1'):
                raise ValueError('Для перевода подключите локальную модель в настройках. Автоматической передачи в облако нет.')
            return Model(cfg,key_loader=lambda key=key:key)
    def screen_model(self):
        # Topic screening runs in the background; a cloud model needs the consent given when it was chosen.
        with self.profiles.lock:
            pid=self.store.setting('roles',{}).get('screen')
            if not pid:return None
            p=self.profiles.get(pid);consent=self.store.setting('topic_screening',{})
            if p['kind']=='cloud' and (consent.get('provider_id')!=pid or consent.get('consent')!=self.profiles.revision(p)):
                raise ValueError('Подключение для отбора тем изменилось. Выберите его заново в «Моделях и настройках».')
            cfg,key=self.profiles.snapshot(pid)
            return model_client(cfg,key_loader=lambda key=key:key)
    def background_model_ready(self,model,key):
        """Фоновой задаче можно идти, если модель облачная или локальная (Flash-Next, oMLX) уже загружена."""
        if model is None or already_serving(getattr(model,'config',{}) or {}):return True
        if self.store.setting(key,{}).get('message')!=WAIT_FOR_MODEL:
            self.store.set_setting(key,{'running':False,'message':WAIT_FOR_MODEL})
        return False
    def start_screening(self):
        with self.screen_lock:
            if self.screen_future and not self.screen_future.done():return
            state=self.store.setting('screen_worker',{})
            if state.get('retry_after') and datetime.fromisoformat(state['retry_after'])>datetime.now(timezone.utc):return
            if not self.store.setting('roles',{}).get('screen'):return
            bank=self.projects.filter_research(list(self.store.setting('candidate_bank',{}).values()))[0]
            pending=self.screening.pending(bank)
            if not pending:return
            try:model=self.screen_model()
            except ValueError as e:
                self.store.set_setting('screen_worker',{'running':False,'error':str(e)})
                return
            if not self.background_model_ready(model,'screen_worker'):return
            def work():
                from datetime import timedelta
                self.store.set_setting('screen_worker',{'running':True,'message':'Отбираем темы по вашему профилю','started_at':now()})
                try:
                    with self.model_lease(model,model):stored=self.screening.screen(model,pending)
                    left=len(self.screening.pending(bank,limit=len(bank)))
                    status={'running':False,'finished_at':now(),'screened':stored,'left':left,'message':'Отобрано тем: '+str(stored)}
                    if not stored:status.update(error='Модель не разметила темы; повтор через 10 минут',retry_after=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat())
                    self.store.set_setting('screen_worker',status)
                except Exception as e:
                    save_model_output(self.store,e)
                    self.store.set_setting('screen_worker',{'running':False,'error':'Отбор тем временно недоступен; темы показаны без отбора, повтор через 10 минут','retry_after':(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()})
            self.screen_future=self.screen_executor.submit(work)
    def start_translations(self):
        with self.translation_lock:
            if self.translation_future and not self.translation_future.done():return
            state=self.store.setting('translation_worker',{})
            if state.get('retry_after') and datetime.fromisoformat(state['retry_after'])>datetime.now(timezone.utc):return
            from .topic_screening import screened_out
            from .daily import canonical_url
            hidden=screened_out(self.store)
            bank=[{'title':m['title'],'url':'material:'+m['id']} for m in self.store.list()]+[c for c in self.store.setting('candidate_bank',{}).values() if canonical_url(c['url']) not in hidden]
            pending=self.translations.needs_headlines(bank,limit=40)
            if not pending:return
            try:model=self.translation_model()
            except ValueError:
                self.store.set_setting('translation_worker',{'running':False,'error':'Для русского перевода заголовков подключите локальную модель в настройках'})
                return
            if not self.background_model_ready(model,'translation_worker'):return
            def work():
                self.store.set_setting('translation_worker',{'running':True,'message':'Переводим названия на русский','started_at':now()})
                try:
                    with self.model_lease(model,model):result=self.translations.translate_headlines(model,pending)
                    done=sum(x['translation_status']=='done' for x in result)
                    status={'running':False,'finished_at':now(),'translated':done,'failed':len(result)-done,'message':'Переведено названий: '+str(done)}
                    if done<len(result):status['error']='Часть названий пока не переведена; оригиналы сохранены, повтор будет позже'
                    self.store.set_setting('translation_worker',status)
                except Exception:
                    from datetime import timedelta
                    self.store.set_setting('translation_worker',{'running':False,'error':'Локальный перевод временно недоступен; оригиналы сохранены','retry_after':(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()})
            self.translation_future=self.executor.submit(work)
    def read_for_translation(self,url):
        source=read_source(url,prefer_article=True)
        candidate=self.store.setting('candidate_bank',{}).get(url,{})
        if candidate.get('source_language'):source['source_language']=candidate['source_language']
        return source
    def _reader_submit(self,record,model):
        with self.translation_lock:
            active=self.reader_futures.get(record['id'])
            if record['status']=='done' or active and not active.done():return record
            def work():
                try:
                    with self.model_lease(model,model):self.translations.translate_article(model,record['id'],reader=self.read_for_translation)
                except Exception:self.translations.fail_article(record['id'],'Локальный перевод не выполнен. Оригинал сохранён; повторите попытку.')
            self.reader_futures[record['id']]=self.executor.submit(work)
        return record
    def reader_view(self,id):
        record=self.translations.article(id);future=self.reader_futures.get(id)
        if future and not future.done() and record['status'] in ('done','failed'):
            return {**record,'status':'running','error':None}
        return record
    def existing_reader(self,url):
        with self.store.connect() as con:row=con.execute('SELECT id FROM reading_articles WHERE url=? ORDER BY rowid DESC LIMIT 1',(url,)).fetchone()
        return self.reader_view(row[0]) if row else None
    def start_reader(self,url,force=False):
        if not isinstance(url,str) or not public_url_shape(url):raise ValueError('Нужна публичная ссылка на статью')
        if type(force) is not bool:raise ValueError('Неверный режим перевода')
        with self.translation_lock:
            existing=self.existing_reader(url)
            if existing and (existing['status']=='running' or not force and (existing['status']=='done' or existing.get('text_original'))):return existing
            model=self.translation_model();record=self.translations.queue_article(url,force=force)
            return self._reader_submit(record,model)
    def start_material_reader(self,id,revision,language):
        fields={'ru':'body','kk':'kk_body','en':'en_body'}
        if language not in fields:raise ValueError('Выберите язык исходного текста')
        m=self.store.get(id)
        if m['revision']!=revision:raise Conflict('Материал изменился. Сохраните правки и повторите перевод.')
        if not m.get(fields[language],'').strip():raise ValueError('В этой языковой версии пока нет текста для перевода')
        source_id=id+':'+str(revision)+':'+language
        with self.translation_lock:
            existing=self.existing_reader('material:'+source_id)
            if existing and (existing['status'] in ('running','done') or existing.get('text_original')):return existing
            model=self.translation_model()
            record=self.translations.queue_text(source_id,m['title'],m.get(fields[language],''),language if language!='ru' else '')
            return self._reader_submit(record,model)
    def retry_reader(self,id):
        with self.translation_lock:
            old=self.reader_view(id)
            if old['status'] in ('running','done'):return old
            model=self.translation_model()
            if old['url'].startswith('material:'):
                record=self.translations.queue_text(old['url'][9:],old['title_original'],old['text_original'],old.get('source_language',''))
            else:record=self.translations.queue_article(old['url'])
            return self._reader_submit(record,model)
    def ensure_idle(self,id):
        if self.store.active_job(id): raise Conflict("Дождитесь окончания работы модели")
    def start_job(self,id,revision,task,allow_external=False,cloud_consent=None,item=None):
        if task not in ("prepare","check","human_check","research"): raise ValueError("Неизвестный этап")
        if task=="research" and not (isinstance(item,str) and item.startswith(("claim:","remark:"))): raise ValueError("Укажите пункт для поиска источника")
        current=self.store.get(id)
        if current.get("archived_at"): raise ValueError("Материал в архиве")
        self.ensure_idle(id)
        if current["revision"]!=revision: raise Conflict("Материал уже изменён")
        if task=="prepare" and self.projects.is_project(id):return self._prepare_project(current,allow_external,cloud_consent)
        provider,reviewer=self.model_pair(task,allow_external,cloud_consent,library=True)
        searcher=self.search_model(allow_external,cloud_consent) if task in ('prepare','research') else None
        jid=uuid.uuid4().hex
        job=dict(id=jid,material_id=id,revision=revision,task=task,status="queued",created_at=now(),error=None)
        self.store.reserve_job(id,job)
        def progress(stage,message):
            job.update(stage=stage,message=message,updated_at=now());self.store.job(jid,job)
        def execute():
            job["status"]="running";self.store.job(jid,job)
            try:
                if task not in ('human_check','prepare') and not any(s.get('text','').strip() for s in current['sources']):raise ValueError('Сначала добавьте текст источника')
                with self.model_lease(provider,reviewer,searcher=searcher):
                    if task in ('prepare','research'):
                        research=LibraryResearch(lambda u:read_source(u,prefer_article=True),self.source_receipt,progress,searcher=searcher)
                    if task=='prepare':
                        result=Pipeline(self.store,provider,reviewer,progress=progress,research=research,library=True).run(id,revision,task)
                    elif task=='research':
                        found=research.find_more(self.store,self.store.get(id),provider,item,revision)
                        result=Pipeline(self.store,provider,reviewer,progress=progress,library=True).run(id,found["revision"],"check")
                    else:
                        result=Pipeline(self.store,provider,reviewer,progress=progress,library=True).run(id,revision,task)
                job.update(status="done",result_revision=result["revision"])
            except Exception as e:
                job.update(status="failed",error=str(e) if isinstance(e,(ValueError,KeyError)) else "Не удалось завершить этап. Материал сохранён.")
                save_model_output(self.store,e)
            self.store.job(jid,job)
        self.executor.submit(execute)
        return job
    def _prepare_project(self,material,allow_external,cloud_consent):
        # Inside a publication project the main button prepares it anew from the author's theses (search, then text).
        roles=self.store.setting('roles',{});pid=roles.get('prepare');sid=roles.get('search')
        consent=cloud_consent if isinstance(cloud_consent,dict) else {}
        if not pid:raise ValueError('Выберите облачную модель подготовки в «Настройках»')
        data={'provider_id':pid,'provider_revision':consent.get(pid),'allow_external':allow_external is True,'revision':material['revision'],
              'regenerate':any(material.get(k,'').strip() for k in ('body','kk_body','en_body'))}
        if sid and sid!=pid:data['search_provider_revision']=consent.get(sid)
        return self.store.job(self.projects.prepare(material['id'],data)['job_id'])
    def dispatch(self,method,path,data):
        try:
            parts=path.strip("/").split("/")
            if method=="GET" and path=="/api/health": return 200,{"ok":True,"app":"editorial-studio"}
            if path=='/api/projects' and method=='GET':return 200,self.projects.list()
            if path=='/api/projects' and method=='POST':return 202,self.projects.start(data)
            if len(parts)==3 and parts[:2]==['api','projects'] and method=='GET':return 200,self.projects.get(parts[2])
            if len(parts)==4 and parts[:2]==['api','projects'] and parts[3]=='prepare' and method=='POST':return 202,self.projects.prepare(parts[2],data)
            if path=='/api/topic-decisions' and method=='POST':return 200,self.projects.decision(data.get('url'),data.get('action'))
            if path=='/api/topic-screening' and method=='POST':
                if data.get('action')!='keep':raise ValueError('Неизвестное решение по отбору')
                if not isinstance(data.get('url'),str) or not public_url_shape(data['url']):raise ValueError('Нужна публичная ссылка темы')
                return 200,self.screening.keep(data['url'])
            if path=='/api/reader' and method=='POST':return 202,self.start_reader(data.get('url'),data.get('force',False))
            if len(parts)==3 and parts[:2]==['api','reader'] and method=='GET':return 200,self.reader_view(parts[2])
            if len(parts)==4 and parts[:2]==['api','reader'] and parts[3]=='retry' and method=='POST':return 202,self.retry_reader(parts[2])
            if path=='/api/dashboard' and method=='GET':
                from .editorial import dashboard
                return 200,dashboard(self.store)
            if path=='/api/sources':
                if method=='GET':return 200,self.sources.list()
                if method=='POST':return 200,self.sources.import_inputs(data.get('sources',[]))
            if len(parts)==3 and parts[:2]==['api','sources'] and method=='PATCH':
                return 200,self.sources.update(parts[2],data)
            if path=='/api/editorial':
                from .editorial import validate_policy
                if method=='GET':return 200,validate_policy(self.store.setting('editorial_policy',{}))
                if method=='POST':
                    policy=validate_policy(data);self.store.set_setting('editorial_policy',policy);return 200,policy
            if path=='/api/schedule':
                if method=='GET':return 200,self.scheduler.status()
                if method=='POST':return 200,self.scheduler.save(data)
            if path.startswith('/api/postiz'):return 410,{'error':'Подключение Postiz отключено. Используйте встроенные аккаунты площадок.'}
            if path=='/api/accounts':
                if method=='GET':return 200,self.accounts.public()
                if method=='POST':return 200,self.accounts.save(data)
            if path=='/api/accounts/cleanup' and method=='POST':return 200,self.accounts.cleanup()
            if path=='/api/accounts/integrations' and method=='POST':
                revision=data.get('connection_revision')
                if not isinstance(revision,str) or not revision:raise ValueError('Обновите подключения перед выбором аккаунта')
                client=self.accounts.client(expected_revision=revision)
                return 200,{'revision':revision,'integrations':client.integrations()}
            if len(parts)>=3 and parts[:2]==['api','accounts']:
                if len(parts)==3 and method=='DELETE':return 200,self.accounts.remove_key(parts[2],delete=True)
                if len(parts)==4:
                    if parts[3]=='key' and method=='DELETE':return 200,self.accounts.remove_key(parts[2])
                    if parts[3]=='test' and method=='POST':return 200,self.accounts.test(parts[2],data.get('revision'))
            if path=='/api/variants' and method=='GET':return 200,self.distribution.variants()
            if len(parts)>=3 and parts[:2]==['api','variants']:
                vid=parts[2]
                if len(parts)==3:
                    if method=='GET':return 200,self.variant_view(self.distribution.get_variant(vid))
                    if method=='PATCH':
                        from .publication_media import UNSET
                        return 200,self.variant_view(self.distribution.edit_variant(vid,data.get('revision'),data.get('content'),data.get('media',UNSET)))
                if len(parts)==4:
                    if parts[3]=='approve' and method=='POST':return 200,self.variant_view(self.distribution.approve_variant(vid,data.get('revision')))
                    if parts[3]=='export' and method=='GET':return 200,self.distribution.variant_export(vid)
                    if parts[3]=='schedule' and method=='POST':
                        stamp=data.get('scheduled_at')
                        if isinstance(stamp,str):
                            date=datetime.fromisoformat(stamp)
                            if date.tzinfo is None:date=date.replace(tzinfo=ZoneInfo('Asia/Almaty'))
                            stamp=date.isoformat()
                        return 201,self.distribution.schedule(vid,data.get('revision'),data.get('target_id'),stamp,data.get('connection_revision',''),data.get('armed',False))
            if path=='/api/deliveries' and method=='GET':return 200,self.distribution.deliveries()
            if len(parts)==4 and parts[:2]==['api','deliveries'] and method=='POST':
                if parts[3]=='cancel':return 200,self.distribution.cancel_delivery(parts[2])
                if parts[3]=='confirm':return 200,self.distribution.confirm_published(parts[2],data.get('url'),data.get('note',''))
            if path=='/api/plan' and method=='GET':return 200,self.plan.view()
            if len(parts)==4 and parts[:3]==['api','plan','week'] and method=='GET':return 200,self.plan.view(parts[3])
            if path=='/api/plan/template' and method=='POST':return 200,{'template':self.plan.save_template(data)}
            if path=='/api/plan/langs' and method=='POST':
                from .compose import validate_langs
                langs=validate_langs(data.get('langs'));self.store.set_setting('publish_langs',langs);return 200,{'langs':langs}
            if parts[:2]==['api','reels']:
                found=self.reels.route(method,parts,data)
                if found:return found
            if path=='/api/personal':
                if method=='GET':
                    from .cover import STYLES as COVER_STYLES
                    from .posters import LAYOUTS
                    targets=[{'platform':x['platform'],'name':x.get('remote_name') or x['name']} for x in self.pick_targets()]
                    listed=self.personal.list(lambda pid:(self.store.active_job(pid) or {}).get('task'))
                    self.reels.lists('personal',listed['drafts']+listed['published']+[p for b in listed['series'] for p in b['posts']])
                    return 200,listed|{'covers':{**COVER_STYLES,**LAYOUTS},'targets':targets,'publish_langs':self.store.setting('publish_langs',['ru'])}
                if method=='POST':return 200,self.personal.create(data.get('body',data.get('text')),data.get('title',''))
            if len(parts)==4 and parts[:2]==['api','personal'] and method=='GET':
                if parts[3]=='cover':return 200,self.personal.cover(parts[2])
                if parts[3]=='attachment':return 200,self.personal.attachment(parts[2])
                if parts[3]=='cover-params':return 200,self.personal.cover_params(parts[2])
                if parts[3]=='cover-form':return 200,self.personal.cover_form(parts[2])
            if len(parts)==4 and parts[:2]==['api','personal'] and method=='POST':
                revision=data.get('revision')
                if parts[3]=='edit':
                    if self.store.active_job(parts[2]):raise Conflict('Дождитесь, пока закончится перевод или отправка')
                    post=self.personal.edit(parts[2],revision,data.get('fields'))
                    if post.pop('needs_translation'):
                        try:self.start_personal_translation(parts[2]);post['translation_started']=True
                        except (ValueError,Conflict) as e:
                            post=self.personal.set_translation_error(parts[2],str(e))|{'translation_error':str(e)}
                    return 200,post
                if parts[3]=='translate':
                    if self.store.active_job(parts[2]):raise Conflict('Дождитесь, пока закончится текущее действие')
                    return 202,self.start_personal_translation(parts[2])
                if parts[3]=='langs':return 200,self.personal.set_langs(parts[2],data.get('langs'))
                if parts[3]=='published':return 200,self.personal.mark_published(parts[2],revision,data.get('url'))
                if parts[3]=='draft':return 200,self.personal.back_to_draft(parts[2],revision)
                if parts[3]=='delete':return 200,self.personal.delete(parts[2],revision)
                if parts[3]=='deliver':return 202,self.deliver_personal(parts[2],data.get('platforms'))
                if parts[3]=='retry':
                    self.personal.retry_delivery(parts[2],data.get('platform'));return 202,self.deliver_personal(parts[2],[data.get('platform')])
                if parts[3]=='cover':return 200,self.personal.rebuild_cover(parts[2],data.get('changes'))
                if parts[3]=='cover-options':return 200,self.personal.cover_options(parts[2],data)
                if parts[3] in ('cover-choose','cover-restore'):
                    if self.store.active_job(parts[2]):raise Conflict('Дождитесь, пока закончится перевод или отправка')
                    return 200,self.personal.choose_cover(parts[2],revision,data.get('spec')) if parts[3]=='cover-choose' else self.personal.restore_cover(parts[2],revision)
            if path=='/api/picks':
                if method=='GET':return 200,self.picks_view()
                if method=='POST':return 202,self.start_more_picks()
            if len(parts)==4 and parts[:2]==['api','picks'] and parts[3]=='cover' and method=='GET':return 200,self.pick_cover(parts[2])
            if len(parts)==4 and parts[:2]==['api','picks'] and parts[3]=='cover-form' and method=='GET':return 200,self.pick_cover_form(parts[2])
            if len(parts)==4 and parts[:2]==['api','picks'] and parts[3]=='attachment' and method=='GET':
                from .series import attachment
                return 200,attachment(self.store,self.store.get(parts[2]))
            if len(parts)==4 and parts[:2]==['api','picks'] and method=='POST':
                revision=data.get('revision')
                if parts[3]=='publish':return 200,self.publish_pick(parts[2],revision)
                if parts[3]=='plan':return 200,self.plan.schedule(parts[2],data.get('at'))
                if parts[3]=='langs':
                    from .compose import validate_langs
                    return 200,self.store.set_pick_langs(parts[2],validate_langs(data.get('langs')))
                if parts[3]=='simpler':return 202,self.start_simpler(parts[2],revision)
                if parts[3]=='rephrase':return 202,self.start_rephrase(parts[2],revision,data.get('mode'))
                if parts[3]=='arguments':return 202,self.start_arguments(parts[2],revision,data.get('deep',False))
                if parts[3]=='arguments-apply':return 200,self.apply_arguments(parts[2],revision)
                if parts[3]=='dismiss':return 200,self.dismiss_pick(parts[2],revision)
                if parts[3]=='cover-options':
                    from .posters import options
                    self._cover_pick(parts[2]);return 200,options(self.store,parts[2],data)
                if parts[3]=='cover-choose':return 200,self.choose_pick_cover(parts[2],revision,data.get('spec'))
                if parts[3]=='cover-restore':return 200,self.restore_pick_cover(parts[2],revision)
                if parts[3]=='translate':return 202,self.translate_pick(parts[2])
                if parts[3]=='edit':return 200,self.edit_pick(parts[2],revision,data.get('lang','ru'),data.get('title'),data.get('body'))
            if path=='/api/daily':
                if method=='POST':return 202,self.start_daily(data.get('allow_external',False),data.get('force',False),data.get('cloud_consent'))
                if method=='GET':
                    day=datetime.now(ZoneInfo('Asia/Almaty')).date().isoformat()
                    record=self.store.daily_run(day) or {'day':day,'status':'idle','material_id':None}
                    if record['status']=='failed' and record.get('material_id'):
                        material=self.store.get(record['material_id'])
                        with self.store.connect() as con:
                            recovered=con.execute("SELECT 1 FROM jobs WHERE json_extract(data,'$.material_id')=? AND json_extract(data,'$.status')='done' AND json_extract(data,'$.task')='prepare' LIMIT 1",(material['id'],)).fetchone()
                        if recovered and material.get('report') and all(material.get(f) for f in ('body','kk_body','en_body')):
                            record={**record,'status':'done','recovered':True,'previous_error':record.get('error'),'error':None,'outcome':'ready_for_review' if material['status']=='ready_for_review' else 'needs_review','message':'Черновик сохранён после повторной подготовки. Проверьте тексты и замечания.'}
                    return 200,record
            if path=='/api/providers':
                if method=='GET':return 200,self.profiles.list()
                if method=='POST':return 200,self.profiles.save(data)
            if len(parts)==3 and parts[:2]==['api','providers'] and method=='DELETE':
                self.profiles.delete(parts[2]);return 200,{'ok':True}
            if len(parts)==4 and parts[:2]==['api','providers'] and parts[3]=='key' and method=='DELETE':
                self.profiles.remove_key(parts[2]);return 200,{'ok':True}
            if path=="/api/config":
                if method=="GET": return 200,self.config()
                if method=="POST":
                    model=data.get("model",{})
                    if not isinstance(model,dict) or set(model)-MODEL_FIELDS: raise ValueError("Недопустимые настройки модели")
                    values={**self.config()["model"],**model}
                    if not all(isinstance(values[k],str) for k in ("base_url","model","key_env")) or not isinstance(values["allow_external"],bool):
                        raise ValueError("Неверный формат настроек")
                    if not re.fullmatch("[A-Z_][A-Z0-9_]{0,80}",values["key_env"]): raise ValueError("Неверное имя переменной ключа")
                    if values["base_url"] and values["model"]: Model(values)
                    feeds=data.get("feeds",self.config()["feeds"])
                    from .source_registry import normalize_source_inputs
                    normalize_source_inputs(feeds)
                    self.sources.import_inputs(feeds,replace=True)
                    self.store.set_setting("model",values);self.store.set_setting("feeds",feeds)
                    if 'roles' in data:
                        roles=data['roles']
                        if not isinstance(roles,dict) or set(roles)-{'prepare','review','search','screen','reels'}:raise ValueError('Неверные роли моделей')
                        for pid in roles.values():
                            if pid:self.profiles.get(pid)
                        self.store.set_setting('roles',roles)
                        # Choosing a model for topic screening is the consent to send it public headlines in the background.
                        screen=roles.get('screen')
                        self.store.set_setting('topic_screening',{'provider_id':screen,'consent':self.profiles.revision(self.profiles.get(screen))} if screen else {})
                    return 200,self.config()
            if path=="/api/materials":
                if method=="GET": return 200,[self.material_view(m) for m in self.store.list()]
                if method=="POST": return 201,self.store.create(data.get("title",""),data.get("category","life"),data.get("body",""))
            if path=="/api/source" and method=="POST":
                if not isinstance(data.get("url"),str): raise ValueError("Укажите ссылку")
                source=read_source(data["url"]);source['receipt']=self.source_receipt(source)
                return 200,source
            if path=='/api/candidates/import' and method=='POST':
                url=data.get('url','')
                if not isinstance(url,str) or not public_url_shape(url): raise ValueError('Нужна публичная ссылка кандидата')
                return 200,self.material_view(self.store.create(data.get('title',''),data.get('category','technology'),origin_url=url))
            if path=="/api/research" and method=="POST":return 202,self.start_research(data.get('full',False))
            if path=="/api/research" and method=="GET":return 200,self.research_result()
            if path=="/api/demo" and method=="POST":
                from .demo import create_demo
                return 201,create_demo(self.store)
            if len(parts)==3 and parts[:2]==["api","jobs"] and method=="GET":
                return 200,self.store.job(parts[2])
            if len(parts)>=3 and parts[:2]==["api","materials"]:
                id=parts[2]
                if len(parts)==3:
                    if method=="GET": return 200,self.material_view(self.store.get(id))
                    if method=="PATCH":
                        changes=data.get("changes")
                        validate_changes(changes)
                        if 'sources' in changes: self.normalize_sources(changes['sources'],self.store.get(id))
                        return 200,self.material_view(self.store.revise(id,data.get("revision"),changes))
                if len(parts)==4:
                    if parts[3]=='draft':
                        if method=='GET':
                            draft=self.store.get_draft(id)
                            return (200,draft) if draft else (404,{"error":"Черновика нет"})
                        if method=='PUT':
                            return 200,self.store.put_draft(id,data.get('base_revision'),data.get('data'),data.get('client_id'))
                        if method=='DELETE':
                            return 200,self.store.delete_draft(id,data.get('seen'))
                    if parts[3]=='translate' and method=='POST':return 202,self.start_material_reader(id,data.get('revision'),data.get('language','ru'))
                    if parts[3]=='variants':
                        if method=='GET':return 200,self.distribution.variants(id)
                        if method=='POST':return 201,self.distribution.create_variant(id,data.get('language'),data.get('platform'))
                    if parts[3]=="archive" and method=="POST":
                        return 200,self.material_view(self.store.archive(id,data.get("revision"),data.get("archived")))
                    if parts[3]=="history" and method=="GET": return 200,self.store.history(id)
                    if parts[3]=="review" and method=="POST":
                        note=data.get("note","")
                        if not isinstance(note,str): raise ValueError("Замечание должно быть текстом")
                        if data.get('action')=='approve':
                            current=self.store.get(id)
                            status,findings=decisions.material_status(current)
                            if status=='blocked':raise ValueError('Повторите проверку оснований: '+(findings[0]['message'] if findings else 'решите пункты списка «Что решить»'))
                        return 200,self.material_view(self.store.review(id,data.get("revision"),data.get("action"),note))
                    if parts[3]=="resolve" and method=="POST":
                        item,action=data.get("item"),data.get("action")
                        if not isinstance(item,str) or not isinstance(action,str): raise ValueError("Укажите пункт и решение")
                        return 200,self.material_view(self.store.resolve(id,data.get("revision"),item,action))
                    if parts[3]=="jobs" and method=="POST":
                        return 202,self.start_job(id,data.get("revision"),data.get("task"),data.get('allow_external',False),data.get('cloud_consent'),data.get('item'))
                    if parts[3]=="export" and method=="GET":
                        from .export import export_markdown
                        return 200,{"filename":"material-"+id[:8]+".md","text":export_markdown(self.store.get(id),self.store.history(id))}
            return 404,{"error":"Страница не найдена"}
        except Conflict as e: return 409,{"error":str(e)}
        except KeyError: return 404,{"error":"Материал или запуск не найден"}
        except (ValueError,TypeError) as e: return 422,{"error":str(e)}
        except Exception: return 500,{"error":"Не удалось выполнить действие. Сохранённые материалы доступны."}

def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version="HTTP/1.0"
        def setup(self):
            super().setup()
            self.connection.settimeout(30)
        def log_message(self,*args): pass
        def send(self,status,content,content_type="application/json; charset=utf-8",cookie=None,extra=None):
            if not isinstance(content,bytes): content=json.dumps(content,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type",content_type)
            self.send_header("Content-Length",str(len(content)))
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Cache-Control","no-store")
            if cookie:self.send_header('Set-Cookie',cookie)
            for k,v in (extra or {}).items():self.send_header(k,v)
            self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers();self.wfile.write(content)
        def handle_request(self):
            host=self.headers.get("Host","")
            valid_hosts={f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
            if host not in valid_hosts: return self.send(403,{"error":"Недопустимый адрес приложения"})
            path=urlsplit(self.path).path
            if path.startswith(("/vendor/","/editor/")):
                import re
                m=re.fullmatch(r"/(vendor|editor)/([a-z0-9-]+)\.(js|css)",path)
                if self.command!="GET" or not m or (m.group(3)=="css" and m.group(1)!="vendor"):
                    return self.send(404,{"error":"Файл не найден"})
                base=STATIC.resolve()
                file=(base/m.group(1)/(m.group(2)+"."+m.group(3))).resolve()
                if not file.is_relative_to(base) or not file.is_file():
                    return self.send(404,{"error":"Файл не найден"})
                ctype="text/javascript; charset=utf-8" if m.group(3)=="js" else "text/css; charset=utf-8"
                return self.send(200,file.read_bytes(),ctype)
            if self.command=="GET" and path in ("/","/app.js","/projects.js","/release.js","/decisions.js","/picks.js","/plan.js","/personal.js","/covers.js","/reels.js","/style.css"):
                filename={" /":"index.html"}.get(" "+path) if path=="/" else path[1:]
                file=STATIC/filename
                if not file.exists(): return self.send(404,{"error":"Файл не найден"})
                return self.send(200,file.read_bytes(),mimetypes.guess_type(file.name)[0]+"; charset=utf-8")
            data={}
            if self.command in ("POST","PATCH","PUT","DELETE"):
                if not allowed_origin(self.headers.get("Origin"),host) or self.headers.get("Sec-Fetch-Site")=="cross-site":
                    return self.send(403,{"error":"Запрос из другого сайта отклонён"})
                if self.headers.get("Content-Type","").split(";")[0]!="application/json":
                    return self.send(415,{"error":"Нужен JSON"})
                length=self.headers.get("Content-Length")
                import re as _re
                limit=MAX_DRAFT_REQUEST if self.command=="PUT" and _re.fullmatch(r"/api/materials/[^/]+/draft",path) else MAX_REQUEST
                if not valid_length(length,limit): return self.send(413,{"error":"Слишком большой запрос"})
                try:
                    data=json.loads(self.rfile.read(int(length)))
                    if not isinstance(data,dict): raise ValueError()
                except (ValueError,UnicodeError): return self.send(400,{"error":"Некорректный JSON"})
            if path=='/api/session' and self.command=='POST':
                token=data.get('token','')
                if not isinstance(token,str) or not hmac.compare_digest(token,app.auth_token):
                    return self.send(401,{'error':'Доступ не подтверждён'})
                return self.send(200,{'ok':True})
            if path.startswith('/api/') and path!='/api/health':
                token=self.headers.get('X-Editorial-Session','')
                if not token.isascii() or not hmac.compare_digest(token,app.auth_token):
                    return self.send(401,{'error':'Откройте редакцию через локальный ярлык «Открыть редакцию.command»'})
            if self.command=='GET' and self.headers.get('Range'):data={'range':self.headers['Range']}
            status,result=app.dispatch(self.command,path,data)
            from .reels.service import Served
            if isinstance(result,Served):return self.send(status,result.body,result.ctype,extra=result.headers)
            self.send(status,result)
        do_GET=handle_request
        do_POST=handle_request
        do_PATCH=handle_request
        do_DELETE=handle_request
        do_PUT=handle_request
    return Handler

def serve(store,port=6420,open_browser=False):
    from .lifecycle import WorkspaceLock
    with WorkspaceLock(Path(store.path).parent):
        _serve_locked(store,port,open_browser)

def _serve_locked(store,port=6420,open_browser=False):
    app=Application(store)
    server=ThreadingHTTPServer(("127.0.0.1",port),make_handler(app))
    server.daemon_threads=False
    app.distribution.recover()
    data=Path(store.path).parent
    data.mkdir(parents=True,exist_ok=True);os.chmod(data,0o700)
    session_file=data/'session.key'
    temp=data/('session-'+uuid.uuid4().hex+'.tmp')
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f:f.write(app.auth_token)
    os.replace(temp,session_file)
    print(f"Редакция: http://127.0.0.1:{port}",flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(f'http://127.0.0.1:{port}/#access='+app.auth_token)
    app.scheduler.start()
    try: server.serve_forever()
    finally:
        app.scheduler.stop()
        if hasattr(app,'projects'):app.projects.shutdown()
        server.server_close();app.executor.shutdown(wait=True,cancel_futures=True);getattr(app,'research_executor',app.executor).shutdown(wait=True,cancel_futures=True);getattr(app,'screen_executor',app.executor).shutdown(wait=True,cancel_futures=True)

