"""Small persistent Almaty scheduler. It never approves material or retries ambiguous writes."""
import json,re,threading
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from .store import now
ZONE=ZoneInfo('Asia/Almaty')
DEFAULT_SCHEDULE={'enabled':False,'time':'08:00','weekdays':[0,1,2,3,4],'cloud_consent':{}}
def validate_schedule(data):
 if not isinstance(data,dict) or set(data)-set(DEFAULT_SCHEDULE):raise ValueError('Недопустимые настройки расписания')
 value={**DEFAULT_SCHEDULE,**data}
 if not isinstance(value['enabled'],bool) or not isinstance(value['time'],str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value['time']):raise ValueError('Укажите время ЧЧ:ММ в часовом поясе Алматы')
 days=value['weekdays'];consent=value['cloud_consent']
 if not isinstance(days,list) or not days or any(type(d) is not int or not 0<=d<=6 for d in days) or len(days)!=len(set(days)):raise ValueError('Выберите дни недели')
 if not isinstance(consent,dict) or any(not isinstance(k,str) or not isinstance(v,str) or len(v)>128 for k,v in consent.items()):raise ValueError('Неверное разрешение облачной обработки')
 return value
# Сбор новых материалов — раз в 6 часов (решение пользователя 02.12.2026; было каждые 30 минут).
RESEARCH_EVERY_S=6*3600

class Scheduler:
 def __init__(self,app):
  self.app=app;self.store=app.store;self.stop_event=threading.Event();self.thread=None
  with self.store.connect() as con:con.execute('CREATE TABLE IF NOT EXISTS schedule_slots(day TEXT PRIMARY KEY,data TEXT NOT NULL)')
 def cloud_targets(self):
  c=self.app.config();roles=c.get('roles',{});profiles={p['id']:p for p in c.get('providers',[])};required={}
  for role in ('prepare','review','search'):
   pid=roles.get(role) or roles.get('prepare')
   if pid:
    p=profiles.get(pid)
    if not p:raise ValueError('Модель расписания не найдена')
    if p['kind']=='cloud':required[pid]=p['revision']
   elif c.get('model',{}).get('allow_external'):required['legacy']=c['model_revision']
  return required
 def status(self):
  schedule=validate_schedule(self.store.setting('daily_schedule',{}));status=self.store.setting('scheduler_status',{})
  return {'schedule':schedule,'timezone':'Asia/Almaty','status':status,'running':bool(self.thread and self.thread.is_alive()),'missed_window_hours':4}
 def save(self,data):
  value=validate_schedule(data)
  if value['enabled']:
   required=self.cloud_targets()
   if any(value['cloud_consent'].get(k)!=v for k,v in required.items()):raise ValueError('Для расписания требуется отдельное согласие на облачную обработку с текущими подключениями')
  self.store.set_setting('daily_schedule',value);return self.status()
 def tick(self,at=None):
  at=at or datetime.now(timezone.utc)
  if at.tzinfo is None:raise ValueError('Нужен часовой пояс времени проверки')
  local=at.astimezone(ZONE);schedule=validate_schedule(self.store.setting('daily_schedule',{}))
  if not schedule['enabled']:return
  h,m=map(int,schedule['time'].split(':'))
  possible=[(local-timedelta(days=offset)).replace(hour=h,minute=m,second=0,microsecond=0) for offset in (0,1)]
  due=next((slot for slot in possible if slot.weekday() in schedule['weekdays'] and timedelta(0)<=local-slot<timedelta(hours=4)),None)
  if due is None:return
  day=due.date().isoformat()
  with self.store.connect() as con:
   if con.execute('SELECT 1 FROM schedule_slots WHERE day=?',(day,)).fetchone():return
  ready=getattr(self.app,'network_ready',None)
  if ready and not ready():
   # A Mac waking up runs this before the network is back: keep the slot and try again on the next tick.
   if self.store.setting('scheduler_status',{}).get('status')!='waiting_network':
    self.store.set_setting('scheduler_status',{'day':day,'checked_at':now(),'error':None,'status':'waiting_network','message':'Нет подключения к интернету. Выпуск начнётся сам, как только сеть появится.'})
   return
  with self.store.connect() as con:
   con.execute('BEGIN IMMEDIATE')
   if con.execute('SELECT 1 FROM schedule_slots WHERE day=?',(day,)).fetchone():return
   con.execute('INSERT INTO schedule_slots VALUES(?,?)',(day,json.dumps({'claimed_at':at.isoformat(),'time':schedule['time']})))
  record={'day':day,'checked_at':now(),'error':None}
  try:
   required=self.cloud_targets()
   if any(schedule['cloud_consent'].get(k)!=v for k,v in required.items()):raise ValueError('Облачные подключения изменились. Подтвердите разрешение для расписания заново.')
   job=self.app.start_daily(allow_external=bool(required),cloud_consent=schedule['cloud_consent'],day=day)
   record.update(job_id=job['id'],status=job['status'])
  except Exception as e:record.update(error=str(e) if isinstance(e,ValueError) else 'Плановый запуск не выполнен; сохранённая работа доступна.',status='failed')
  self.store.set_setting('scheduler_status',record)
 def retry(self,at=None):
  """A failed morning is tried again by itself: up to three more times, 40 minutes apart, the same day."""
  at=at or datetime.now(timezone.utc);local=at.astimezone(ZONE);day=local.date().isoformat()
  schedule=validate_schedule(self.store.setting('daily_schedule',{}))
  if not schedule['enabled']:return
  run=self.store.daily_run(day)
  if not run or run.get('status')!='failed' or run.get('material_id') or local.hour>=20:return
  retries=self.store.setting('morning_retries',{})
  if retries.get(day,0)>=3:return
  failed=datetime.fromisoformat(run.get('updated_at') or run.get('created_at'))
  if at-failed<timedelta(minutes=40):return
  ready=getattr(self.app,'network_ready',None)
  if ready and not ready():return
  self.store.set_setting('morning_retries',{day:retries.get(day,0)+1})
  try:
   required=self.cloud_targets()
   job=self.app.start_daily(allow_external=bool(required),cloud_consent=schedule['cloud_consent'],force=True,day=day)
   self.store.set_setting('scheduler_status',{'day':day,'checked_at':now(),'error':None,'job_id':job['id'],'status':job['status'],'retry':retries.get(day,0)+1})
  except Exception as e:
   self.store.set_setting('scheduler_status',{'day':day,'checked_at':now(),'status':'failed','error':str(e) if isinstance(e,ValueError) else 'Повтор подборки не запустился'})
 def _run(self):
  while not self.stop_event.is_set():
   try:
    self.tick()
    self.retry()
    if hasattr(self.app,'start_research'):
     worker=self.store.setting('research_worker',{});last=worker.get('finished_at')
     due=not last or (datetime.now(timezone.utc)-datetime.fromisoformat(last)).total_seconds()>=RESEARCH_EVERY_S
     if due and not worker.get('running'):self.app.start_research()
    if hasattr(self.app,'start_translations'):self.app.start_translations()
    if hasattr(self.app,'start_screening'):self.app.start_screening()
    if hasattr(self.app,'distribution'):self.app.distribution.process_due()
    if hasattr(self.app,'plan'):self.app.plan.publish_due()
   except Exception:
    self.store.set_setting('scheduler_worker_error',{'at':now(),'error':'Ошибка фоновой проверки; перезапустите приложение после просмотра очереди.'})
   self.stop_event.wait(20)
 def start(self):
  if not self.thread:
   self.thread=threading.Thread(target=self._run,name='editorial-schedule',daemon=True);self.thread.start()
 def stop(self):
  self.stop_event.set()
  # The workspace lock belongs to the enclosing server and must outlive any
  # dispatcher already inside its bounded network operation.
  if self.thread and self.thread is not threading.current_thread():self.thread.join()
