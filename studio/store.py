
"""SQLite persistence. Each mutation saves an immutable revision atomically."""
import copy
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import decisions
from .publication_lock import ordered

CATEGORIES = {"life", "technology", "workflow", "institutions"}
BODY_LANGUAGES = {"body": "русский", "kk_body": "казахский", "en_body": "английский"}
EDITABLE = {"title", "category", "angle", "sources", "claims", "notes", "review_base", *BODY_LANGUAGES}
class Conflict(ValueError): pass

def now():
    return datetime.now(timezone.utc).isoformat()

def _validate_review_base(base):
    if base is not None and (
        not isinstance(base, dict) or base.keys() - BODY_LANGUAGES.keys()
        or not all(isinstance(text, str) for text in base.values())
    ):
        raise ValueError("Неверная основа правок")

def _same_editable_value(value, current):
    if value != current:
        return False
    if isinstance(value, list):
        # Python equality treats values such as True and 1 as equal.
        return json.dumps(value, sort_keys=True) == json.dumps(current, sort_keys=True)
    return True

def review_only_since(con, material_id, base_revision, revision):
    """Require every revision in the range and allow only review changes after the base."""
    if type(base_revision) is not int or type(revision) is not int or not 1 <= base_revision <= revision:
        return False
    count, = con.execute("""
        SELECT COUNT(*)
        FROM revisions WHERE material_id = ? AND revision BETWEEN ? AND ?
        AND (revision = ? OR action IN ('review','archived','restored'))
    """, (material_id, base_revision, revision, base_revision)).fetchone()
    return count == revision - base_revision + 1

def approved_review_since(con, material_id, approved_revision, revision):
    if type(approved_revision) is not int:
        return False
    anchor = approved_revision + 1
    row = con.execute('SELECT action FROM revisions WHERE material_id=? AND revision=?', (material_id, anchor)).fetchone()
    return bool(row and row[0] == 'approve' and review_only_since(con, material_id, anchor, revision))

class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS materials(id TEXT PRIMARY KEY, revision INTEGER, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS revisions(material_id TEXT, revision INTEGER, data TEXT, action TEXT, created_at TEXT,
                    PRIMARY KEY(material_id, revision));
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS daily_runs(day TEXT PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS rejected_topics(url TEXT PRIMARY KEY,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS topic_decisions(url TEXT PRIMARY KEY,status TEXT NOT NULL,material_id TEXT,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS publication_projects(material_id TEXT PRIMARY KEY,source_url TEXT UNIQUE NOT NULL,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS drafts(material_id TEXT PRIMARY KEY, base_revision INTEGER NOT NULL, data TEXT NOT NULL, client_id TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS material_origin ON materials(json_extract(data,'$.origin_url')) WHERE json_extract(data,'$.origin_url') IS NOT NULL;
            """)
        self._upgrade_languages()
    @staticmethod
    def _hydrate(data):
        data.setdefault('kk_body','')
        data.setdefault('review_base',None)
        data.setdefault('archived_at',None)
        data.setdefault('author_decisions',[])
        return data
    def _upgrade_languages(self):
        # Preserve old snapshots; invalidate only current readiness/approval without Kazakh.
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            for id,encoded in con.execute('SELECT id,data FROM materials').fetchall():
                m=json.loads(encoded)
                if m.get('status') in ('approved','ready_for_review') and not m.get('kk_body','').strip():
                    m=self._hydrate(m)
                    m.update(status='draft',report=None,approved_revision=None,revision=m['revision']+1,updated_at=now())
                    reason='Добавлена обязательная казахская версия. Подготовьте её и повторите проверку трёх языков.'
                    m['review_note']='\n'.join(x for x in (m.get('review_note',''),reason) if x)
                    self._save(con,m,'languages_updated')
    @contextmanager
    def connect(self):
        con=sqlite3.connect(self.path, timeout=15)
        try:
            with con:
                yield con
        finally:
            con.close()
    def close(self): pass
    def _save(self, con, m, action):
        encoded=json.dumps(m, ensure_ascii=False)
        con.execute("INSERT INTO materials VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data",
                    (m["id"], m["revision"], encoded))
        con.execute("INSERT INTO revisions VALUES(?,?,?,?,?)",
                    (m["id"], m["revision"], encoded, action, m["updated_at"]))
        return m
    @staticmethod
    def new_material(title, category, body="", origin_url=None,created_by=None):
        if category not in CATEGORIES or not isinstance(title,str) or not title.strip():
            raise ValueError("Укажите заголовок и направление материала")
        if not isinstance(body,str): raise ValueError("Текст должен быть строкой")
        m=dict(id=uuid.uuid4().hex, revision=1, title=title.strip(), category=category,
               body=body, kk_body="", en_body="", angle="", sources=[], claims=[], notes="",
               status="draft", report=None, approved_revision=None, review_base=None,
               created_at=now(), updated_at=now(), review_note="",origin_url=origin_url,created_by=created_by)
        return m
    def create(self,title,category,body="",origin_url=None,created_by=None):
        m=self.new_material(title,category,body,origin_url,created_by)
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if origin_url:
                row=con.execute("SELECT data FROM materials WHERE json_extract(data,'$.origin_url')=?",(origin_url,)).fetchone()
                if row:
                    existing=self._hydrate(json.loads(row[0]));self._bind_daily(con,existing,created_by)
                    return existing
            result=self._save(con,m,"created")
            self._bind_daily(con,m,created_by)
            return result
    # ---- утренняя подборка: посты, которые автор только выбирает ----
    PICK_FIELDS = ("kk_body", "en_body", "sources", "angle", "notes", "pick")
    def create_pick(self,fields,run_id=None):
        m=self.new_material(fields["title"],fields["category"],fields["body"],fields["origin_url"],run_id)
        m.update({k:copy.deepcopy(fields[k]) for k in self.PICK_FIELDS if k in fields})
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM materials WHERE json_extract(data,'$.origin_url')=?",(m["origin_url"],)).fetchone():
                return None
            return self._save(con,m,"picked")
    def update_pick(self,id,expected_revision,changes):
        allowed={"title","body","kk_body","en_body","notes","pick"}
        if not isinstance(changes,dict) or set(changes)-allowed: raise ValueError("Недопустимые поля поста")
        def mutate(_con,m):
            if not m.get("pick"): raise ValueError("Это не пост подборки")
            if m["status"]=="approved": raise ValueError("Пост уже выбран для публикации")
            m.update(copy.deepcopy(changes))
        return self._change(id,expected_revision,mutate,"rewritten")
    def publish_pick(self,id,expected_revision):
        def mutate(_con,m):
            if not m.get("pick"): raise ValueError("Это не пост подборки")
            if m["status"]=="approved": return "approve"
            m["pick"]={**m["pick"],"published_at":now()}
            m.update(status="approved",approved_revision=m["revision"],review_note="Выбран в утренней подборке")
            return "approve"
        return self._change(id,expected_revision,mutate,"approve")
    def set_pick_plan(self,id,at):
        """Put an unpublished pick on the publication plan (local ISO minute) or take it off (None)."""
        for _ in range(5):
            m=self.get(id)
            def mutate(_con,current):
                if not current.get("pick"): raise ValueError("Это не пост подборки")
                if current["status"]=="approved": raise ValueError("Пост уже опубликован")
                pick=dict(current["pick"])
                if at:pick["plan_at"]=at
                else:pick.pop("plan_at",None)
                pick.pop("plan_missed",None);current["pick"]=pick
            try:return self._change(id,m["revision"],mutate,"planned",False)
            except Conflict:continue
        raise Conflict("Не удалось сохранить план")
    def set_pick_langs(self,id,langs):
        """Languages the unpublished pick goes out in (validated by the caller)."""
        for _ in range(5):
            m=self.get(id)
            def mutate(_con,current):
                if not current.get("pick"): raise ValueError("Это не пост подборки")
                if current["status"]=="approved": raise ValueError("Пост уже опубликован")
                current["pick"]={**current["pick"],"langs":list(langs)}
            try:return self._change(id,m["revision"],mutate,"langs",False)
            except Conflict:continue
        raise Conflict("Не удалось сохранить язык поста")
    def set_pick_delivery(self,id,platform,record):
        """Итог отправки на одну площадку; пишется и после выбора поста, ничего другого не меняет."""
        for _ in range(5):
            m=self.get(id)
            def mutate(_con,current):
                pick=dict(current.get("pick") or {});deliveries=dict(pick.get("deliveries") or {})
                deliveries[platform]={**record,"at":now()};pick["deliveries"]=deliveries;current["pick"]=pick
            try:return self._change(id,m["revision"],mutate,"delivered",False)
            except Conflict:continue
        raise Conflict("Не удалось записать итог отправки")
    def _bind_daily(self,con,material,run_id):
        if not run_id:return
        row=con.execute("SELECT day,data FROM daily_runs WHERE json_extract(data,'$.id')=?",(run_id,)).fetchone()
        if not row:return
        record=json.loads(row[1]);record.update(material_id=material['id'],updated_at=now())
        encoded=json.dumps(record,ensure_ascii=False)
        con.execute('UPDATE daily_runs SET data=? WHERE day=?',(encoded,row[0]))
        con.execute('INSERT OR REPLACE INTO jobs VALUES(?,?)',(run_id,encoded))

    def record_research(self,result):
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            def read(key,default):
                row=con.execute('SELECT data FROM settings WHERE key=?',(key,)).fetchone()
                return json.loads(row[0]) if row else default
            runs=read('research_runs',[])
            bank=read('candidate_bank',{})
            for c in result['candidates']:
                previous=bank.get(c['url'])
                c['seen_before']=bool(previous)
                c['first_seen']=previous.get('first_seen',result['checked_at']) if previous else result['checked_at']
                bank[c['url']]={**c,'last_seen':result['checked_at']}
            runs.append(result)
            # Retain up to 50 per publisher, so high-volume feeds cannot evict every small outlet.
            retained={};counts={}
            for url,c in sorted(bank.items(),key=lambda pair:pair[1].get('last_seen',''),reverse=True):
                publisher=c.get('source_id') or c.get('feed') or url
                if counts.get(publisher,0)>=50:continue
                retained[url]=c;counts[publisher]=counts.get(publisher,0)+1
                if len(retained)>=10000:break
            bank=retained
            for key,value in (('research',result),('research_runs',runs[-30:]),('candidate_bank',bank)):
                con.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)))
        return result
    def get(self, id):
        with self.connect() as con:
            row=con.execute("SELECT data FROM materials WHERE id=?",(id,)).fetchone()
        if not row: raise KeyError(id)
        return self._hydrate(json.loads(row[0]))
    def legacy_missing_kazakh(self,id):
        with self.connect() as con:
            row=con.execute("SELECT json_type(data,'$.kk_body') FROM materials WHERE id=?",(id,)).fetchone()
        return bool(row and row[0] is None)
    def list(self):
        with self.connect() as con:
            rows=con.execute("SELECT data FROM materials ORDER BY json_extract(data,'$.updated_at') DESC").fetchall()
        return [self._hydrate(json.loads(r[0])) for r in rows]
    @ordered
    def _change(self, id, expected_revision, mutate, action, clear_draft=None, allow_archived=False):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row=con.execute("SELECT data FROM materials WHERE id=?",(id,)).fetchone()
            if not row: raise KeyError(id)
            m=self._hydrate(json.loads(row[0]))
            if expected_revision != m["revision"]:
                raise Conflict("Материал изменён в другом окне. Обновите его перед сохранением.")
            if m.get("archived_at") and not allow_archived:
                raise ValueError("Материал в архиве")
            action=mutate(con,m) or action
            m["revision"]+=1
            m["updated_at"]=now()
            result=self._save(con,m,action)
            if (action=="edited" if clear_draft is None else clear_draft):
                con.execute("DELETE FROM drafts WHERE material_id=?",(id,))
            return result
    def revise(self, id, expected_revision, changes, *, preserve_draft=False):
        if not isinstance(changes,dict) or set(changes)-EDITABLE:
            raise ValueError("Недопустимые поля материала")
        for field in ("title","category","body","kk_body","en_body","angle","notes"):
            if field in changes and not isinstance(changes[field],str): raise ValueError("Текстовые поля должны быть строками")
        if "title" in changes and not changes["title"].strip(): raise ValueError("Заголовок не может быть пустым")
        if "category" in changes and changes["category"] not in CATEGORIES: raise ValueError("Неизвестное направление")
        for field in ("sources","claims"):
            if field in changes and (not isinstance(changes[field],list) or not all(isinstance(x,dict) for x in changes[field])):
                raise ValueError("Источники и утверждения должны быть списками объектов")
        _validate_review_base(changes.get("review_base"))
        def mutate(_con,m):
            if "review_base" in changes and all(
                _same_editable_value(value, m[field]) for field, value in changes.items() if field != "review_base"
            ):
                m["review_base"] = copy.deepcopy(changes["review_base"])
                return "review"
            m.update(copy.deepcopy(changes))
            m.update(status="draft",report=None,approved_revision=None)
            for claim in m["claims"]:
                if not (claim.get("kind")=="opinion" and claim.get("verdict")=="human_confirmed"): claim["verdict"]="unchecked"
        return self._change(id,expected_revision,mutate,"edited",not preserve_draft)
    def resolve(self,id,expected_revision,item,action):
        def mutate(con,m):
            if m["status"]=="approved": raise ValueError("Материал одобрен. Чтобы изменить решения, верните его на доработку.")
            if con.execute("SELECT 1 FROM jobs WHERE json_extract(data,'$.material_id')=? AND json_extract(data,'$.status') IN ('queued','running') LIMIT 1",(id,)).fetchone():
                raise Conflict("Дождитесь окончания работы модели")
            m["author_decisions"].extend(decisions.apply_resolution(m,item,action))
            status,findings=decisions.material_status(m)
            old=m.get("report") or {}
            findings=findings+[f for f in decisions.carried_findings(old) if f not in findings]
            if findings: status="blocked"
            m["report"]={**{k:old[k] for k in ("method","review_notes","remarks") if k in old},"findings":findings,"status":status}
            m.update(status=status,approved_revision=None)
        return self._change(id,expected_revision,mutate,"resolved")
    def save_result(self,id,expected_revision,changes,report,*,project_audit=False):
        if not isinstance(changes,dict) or set(changes)-EDITABLE: raise ValueError("Недопустимый результат")
        _validate_review_base(changes.get("review_base"))
        changes = {field: value for field, value in changes.items() if field != "review_base"}
        def mutate(con,m):
            effective=copy.deepcopy(report)
            if m["review_base"] is None:
                base = {
                    field: m[field] for field in BODY_LANGUAGES
                    if isinstance(changes.get(field), str) and changes[field] != m[field]
                }
                if base:
                    m["review_base"] = base
            else:
                base = dict(m["review_base"])
                for field in BODY_LANGUAGES:
                    if (field not in base and isinstance(changes.get(field), str)
                            and changes[field] != m[field]):
                        base[field] = m[field]
                m["review_base"] = base
            m.update(copy.deepcopy(changes))
            m.update(report=effective,status=effective["status"],approved_revision=None)
        return self._change(id,expected_revision,mutate,"checked")
    def archive(self,id,expected_revision,archived):
        if type(archived) is not bool: raise ValueError("Укажите, убрать материал в архив или вернуть")
        def mutate(con,m):
            if archived:
                if m.get("archived_at"): raise ValueError("Материал уже в архиве")
                deliveries=con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_deliveries'").fetchone() and con.execute(
                    "SELECT 1 FROM publication_deliveries WHERE material_id=? AND status IN ('queued','processing','dispatching') LIMIT 1",(id,)).fetchone()
                if deliveries: raise ValueError("Сначала отмените запланированную публикацию")
                if con.execute("SELECT 1 FROM jobs WHERE json_extract(data,'$.material_id')=? AND json_extract(data,'$.status') IN ('queued','running') LIMIT 1",(id,)).fetchone():
                    raise ValueError("Дождитесь окончания работы модели")
                m["archived_at"]=now()
                return "archived"
            if not m.get("archived_at"): raise ValueError("Материал не в архиве")
            m["archived_at"]=None
            return "restored"
        return self._change(id,expected_revision,mutate,"archived" if archived else "restored",False,allow_archived=True)
    def review(self,id,expected_revision,action,note=""):
        statuses={"approve":"approved","revise":"needs_revision","defer":"deferred","reject":"rejected"}
        if action not in statuses: raise ValueError("Неизвестное действие")
        def mutate(con,m):
            if action=='approve':
                base = m["review_base"]
                if base is not None:
                    pending = [language for field, language in BODY_LANGUAGES.items()
                               if field in base and base[field] != m[field]]
                    if pending:
                        raise ValueError("Примите или отклоните правки: " + ", ".join(pending))
                if m["status"]!="ready_for_review":
                    raise ValueError("Сначала завершите проверку текста и его оснований")
            m.update(status=statuses[action],review_note=note,
                     approved_revision=m["revision"] if action=="approve" else None)
        return self._change(id,expected_revision,mutate,action)
    def get_draft(self,id):
        with self.connect() as con:
            row=con.execute("SELECT material_id,base_revision,data,client_id,updated_at FROM drafts WHERE material_id=?",(id,)).fetchone()
        if not row: return None
        return dict(material_id=row[0],base_revision=row[1],data=json.loads(row[2]),client_id=row[3],updated_at=row[4])
    def put_draft(self,id,base_revision,data,client_id):
        import re
        keys={"title","angle","category","review_base",*BODY_LANGUAGES}
        if not isinstance(client_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",client_id,re.ASCII):
            raise ValueError("Некорректный идентификатор окна")
        if type(base_revision) is not int or base_revision<1:
            raise ValueError("Некорректная версия основы черновика")
        if not isinstance(data,dict): raise ValueError("Черновик должен быть объектом")
        for k,v in data.items():
            if not isinstance(k,str) or k not in keys: raise ValueError("Недопустимые поля черновика")
            if k=="review_base":
                _validate_review_base(v)
            elif not isinstance(v,str): raise ValueError("Текстовые поля должны быть строками")
        if "category" in data and data["category"] not in CATEGORIES: raise ValueError("Неизвестное направление")
        try:
            encoded=json.dumps(data,ensure_ascii=False,allow_nan=False)
            size=len(encoded.encode("utf-8"))
        except (TypeError,ValueError,UnicodeError):
            raise ValueError("Черновик нельзя сохранить")
        if size>2_000_000: raise ValueError("Черновик слишком большой")
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row=con.execute("SELECT data FROM materials WHERE id=?",(id,)).fetchone()
            if not row: raise KeyError(id)
            current=json.loads(row[0])["revision"]
            if base_revision>current: raise ValueError("Версия основы черновика ещё не существует")
            prev=con.execute("SELECT client_id FROM drafts WHERE material_id=?",(id,)).fetchone()
            overwritten=bool(prev and prev[0]!=client_id)
            stamp=now()
            con.execute("INSERT OR REPLACE INTO drafts VALUES(?,?,?,?,?)",(id,base_revision,encoded,client_id,stamp))
        return dict(material_id=id,base_revision=base_revision,data=json.loads(encoded),client_id=client_id,updated_at=stamp,overwritten_other=overwritten)
    def delete_draft(self,id,seen=None):
        if seen is not None and (
            not isinstance(seen,dict) or set(seen)!={"client_id","updated_at"}
            or not all(isinstance(v,str) for v in seen.values())
        ):
            raise ValueError("Некорректная отметка черновика")
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if seen is not None:
                row=con.execute("SELECT client_id,updated_at FROM drafts WHERE material_id=?",(id,)).fetchone()
                if row and (row[0]!=seen["client_id"] or row[1]!=seen["updated_at"]):
                    return {"deleted":False,"kept_other":True}
            con.execute("DELETE FROM drafts WHERE material_id=?",(id,))
        return {"deleted":True}
    def history(self,id):
        with self.connect() as con:
            rows=con.execute("SELECT revision,data,action,created_at FROM revisions WHERE material_id=? ORDER BY revision",(id,)).fetchall()
        return [dict(revision=r[0],snapshot=self._hydrate(json.loads(r[1])),action=r[2],created_at=r[3]) for r in rows]
    def setting(self,key,default=None):
        with self.connect() as con:
            row=con.execute("SELECT data FROM settings WHERE key=?",(key,)).fetchone()
        return json.loads(row[0]) if row else default
    def set_setting(self,key,value):
        with self.connect() as con:
            con.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(key,json.dumps(value,ensure_ascii=False)))
    def reserve_job(self,material_id,job):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM jobs WHERE json_extract(data,'$.material_id')=? AND json_extract(data,'$.status') IN ('queued','running') LIMIT 1",(material_id,)).fetchone():
                raise Conflict("Дождитесь окончания работы модели")
            con.execute("INSERT OR REPLACE INTO jobs VALUES(?,?)",(job["id"],json.dumps(job,ensure_ascii=False)))
    def active_job(self,material_id):
        with self.connect() as con:
            row=con.execute("SELECT data FROM jobs WHERE json_extract(data,'$.material_id')=? AND json_extract(data,'$.status') IN ('queued','running') LIMIT 1",(material_id,)).fetchone()
        return json.loads(row[0]) if row else None
    def job(self,id,data=None):
        with self.connect() as con:
            if data is not None:
                con.execute("INSERT OR REPLACE INTO jobs VALUES(?,?)",(id,json.dumps(data,ensure_ascii=False)))
                return data
            row=con.execute("SELECT data FROM jobs WHERE id=?",(id,)).fetchone()
        if not row: raise KeyError(id)
        return json.loads(row[0])
    def interrupt_jobs(self):
        with self.connect() as con:
            rows=con.execute("SELECT id,data FROM jobs").fetchall()
            for id,data in rows:
                job=json.loads(data)
                if job["status"] in ("queued","running"):
                    job.update(status="failed",error="Запуск прерван перезапуском приложения. Материал сохранён.")
                    con.execute("UPDATE jobs SET data=? WHERE id=?",(json.dumps(job,ensure_ascii=False),id))
            for day,data in con.execute('SELECT day,data FROM daily_runs').fetchall():
                record=json.loads(data)
                if record['status'] in ('queued','running'):
                    record.update(status='failed',error='Подготовка выпуска прервана перезапуском. Сохранённые материалы не изменялись.')
                    con.execute('UPDATE daily_runs SET data=? WHERE day=?',(json.dumps(record,ensure_ascii=False),day))
    def daily_run(self,day):
        with self.connect() as con:
            row=con.execute('SELECT data FROM daily_runs WHERE day=?',(day,)).fetchone()
        return json.loads(row[0]) if row else None
    def reserve_daily(self,day,id,force=False):
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            row=con.execute('SELECT data FROM daily_runs WHERE day=?',(day,)).fetchone()
            if row:
                previous=json.loads(row[0])
                if previous['status'] in ('queued','running') or previous.get('material_id') or (previous['status']=='done' and not force):return previous,False
            job=dict(id=id,day=day,task='daily',status='queued',stage='queued',message='Выпуск в очереди',material_id=None,created_at=now(),error=None)
            encoded=json.dumps(job,ensure_ascii=False)
            con.execute('INSERT OR REPLACE INTO daily_runs VALUES(?,?)',(day,encoded))
            con.execute('INSERT OR REPLACE INTO jobs VALUES(?,?)',(id,encoded))
        return job,True
    def update_daily(self,record):
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            previous=con.execute('SELECT data FROM jobs WHERE id=?',(record['id'],)).fetchone()
            if previous and not record.get('material_id'):
                record['material_id']=json.loads(previous[0]).get('material_id')
            encoded=json.dumps(record,ensure_ascii=False)
            con.execute('INSERT OR REPLACE INTO jobs VALUES(?,?)',(record['id'],encoded))
            row=con.execute('SELECT data FROM daily_runs WHERE day=?',(record['day'],)).fetchone()
            if row and json.loads(row[0])['id']==record['id']:
                con.execute('UPDATE daily_runs SET data=? WHERE day=?',(encoded,record['day']))

