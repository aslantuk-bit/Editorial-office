"""Direct publisher APIs. Fixed TLS hosts, local account IDs, version-bound Keychain secrets."""
import hashlib,http.client,json,os,re,sqlite3,threading,time,uuid
from pathlib import Path
from datetime import datetime,timedelta,timezone
from urllib.parse import urlencode
from contextlib import contextmanager,nullcontext
from concurrent.futures import Future
from .credentials import Keychain
from .delivery import DeliveryUnknown,DeliveryRejected,DeliveryNotPublished,TELEGRAM_FORMAT_ERROR
from .formatting import markdown_to_telegram_html, markdown_to_plain, telegram_visible_length
from .network import request_deadline
from .tls import tls_context
from .store import now

_LOCK=threading.RLock();_SLOTS=threading.BoundedSemaphore(4)
_SETTINGS='native_accounts';_HOSTS={'telegram':'api.telegram.org','linkedin':'api.linkedin.com','facebook':'graph.facebook.com','instagram':'graph.instagram.com','threads':'graph.threads.com','x':'api.x.com','vk':'api.vk.com','youtube':'www.googleapis.com','tiktok':'open.tiktokapis.com'}
# Загрузка файлов — отдельный список: через обычный request() (JSON, Bearer) хост загрузки недоступен, а в upload_binary — только эти два.
_RUPLOAD='rupload.facebook.com';_UPLOAD_HOSTS=(_RUPLOAD,_HOSTS['telegram'])

_META=('graph.facebook.com','graph.instagram.com',_RUPLOAD)
_SECRETS=re.compile(r'(?:EAA|IGAA|IGQ)[A-Za-z0-9_-]+|access_token=[^&\s]+|[A-Za-z0-9_-]{32,}')
def _why(response):
 """Причина отказа Meta одной строкой (код, тип, текст) без токенов; пусто, если ответ не в форме Meta."""
 try:
  raw=response.read(65537)
  value=json.loads(raw) if raw and len(raw)<=65536 else None
 except Exception:return ''
 if not isinstance(value,dict):return ''
 parts=[];e=value.get('error');d=value.get('debug_info')
 if isinstance(e,dict):
  code='/'.join(str(e[k]) for k in ('code','error_subcode') if type(e.get(k)) is int)
  if code:parts.append('код '+code)
  text=e.get('error_user_msg') or e.get('message')
  if isinstance(text,str):parts.append(text)
 if isinstance(d,dict):parts+=[d[k] for k in ('type','message') if isinstance(d.get(k),str)]
 text=_SECRETS.sub('…',' · '.join(parts)).replace('\r',' ').replace('\n',' ').strip()
 return ': '+text[:240] if text else ''

def _transient(error):
 """Сбой на стороне площадки (5xx, обрыв, таймаут) при чтении: можно повторить."""
 error.transient=True;return error

def _telegram_entity_error(value):
 return isinstance(value,dict) and value.get('ok') is False and isinstance(value.get('description'),str) and "can't parse entities" in value['description'].lower()

def _token(value):
 if not isinstance(value,str) or len(value)>8192 or any(not 33<=ord(c)<=126 for c in value):raise ValueError('Токен должен содержать печатные ASCII-символы без пробелов')
 return value

def _target(platform,target):
 if platform=='api':
  from .api_connector import endpoint
  return endpoint(target)
 patterns={'telegram':r'(?:@[A-Za-z][A-Za-z0-9_]{4,31}|-100[0-9]{5,20})','facebook':r'[0-9]{1,40}','instagram':r'[0-9]{1,40}','threads':r'[0-9]{1,40}','x':r'[0-9]{1,40}','vk':r'-?[1-9][0-9]{0,19}','youtube':r'UC[A-Za-z0-9_-]{22}','tiktok':r'[A-Za-z0-9._-]{1,128}','linkedin':r'urn:li:(?:person|organization):[A-Za-z0-9_-]{1,128}'}
 if not isinstance(target,str) or not re.fullmatch(patterns.get(platform,r'(?!)'),target):raise ValueError('Укажите канал Telegram (@имя или -100…), идентификатор своего аккаунта/канала выбранной площадки')
 return target

def _connect(connection):
 if not _SLOTS.acquire(False):raise DeliveryRejected('Слишком много незавершённых подключений')
 future=Future();abandoned=threading.Event()
 def work():
  try:connection.connect();future.set_result(True)
  except Exception:future.set_exception(OSError('Подключение недоступно'))
  finally:
   if abandoned.is_set():connection.close()
   _SLOTS.release()
 try:threading.Thread(target=work,daemon=True).start()
 except RuntimeError:_SLOTS.release();raise DeliveryRejected('Подключение недоступно') from None
 try:future.result(timeout=15)
 except TimeoutError:abandoned.set();raise

def request(host,path,token,payload=None,write=False,write_guard=None):
 if host not in _HOSTS.values() or not path.startswith('/') or any(c in path for c in ('\r','\n','#')):raise DeliveryRejected('Недопустимый адрес площадки')
 conn=http.client.HTTPSConnection(host,timeout=15,context=tls_context());outcome=DeliveryRejected
 headers={'Accept':'application/json','Content-Type':'application/json','User-Agent':'EditorialStudio/1.0'}
 if host!='api.telegram.org':headers['Authorization']='Bearer '+token
 if host=='api.linkedin.com':
  headers['X-Restli-Protocol-Version']='2.0.0'
  if path.startswith('/rest/'):headers['LinkedIn-Version']='202606'
 try:
  with request_deadline(conn,20) as track:
   _connect(conn)
   # Read-only methods can use POST. Only explicit write=True changes uncertainty.
   body=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None
   if host in ('api.vk.com','graph.threads.com') and payload is not None:
    form={**payload}
    if host=='api.vk.com':form.update(access_token=token,v='5.199')
    headers['Content-Type']='application/x-www-form-urlencoded';body=urlencode(form).encode()
   with (write_guard or nullcontext)() if write else nullcontext():
    if write:outcome=DeliveryUnknown
    conn.request('POST' if payload is not None else 'GET',path,body=body,headers=headers)
    with conn.getresponse() as response:
     track(response)
     if not 200<=response.status<300:
      error=DeliveryRejected if response.status in (400,401,403,404,405,413,415,422,429) else outcome
      if response.status==400 and host=='api.telegram.org' and write and path.endswith('/sendMessage'):
       try:
        raw=response.read(65537)
        value=json.loads(raw) if len(raw)<=65536 else None
       except Exception:value=None
       if _telegram_entity_error(value):raise DeliveryRejected(TELEGRAM_FORMAT_ERROR)
      why=_why(response) if host in _META else ''
      failure=error('Площадка не подтвердила запрос (HTTP '+str(response.status)+why+')')
      raise _transient(failure) if response.status>=500 and error is DeliveryRejected else failure
     length=response.length
     data=response.read(512*1024+1)
     if len(data)>512*1024 or (length is not None and length!=len(data)):raise ValueError()
     result=json.loads(data.decode('utf-8')) if data else {}
     ack=response.getheader('x-restli-id') if host=='api.linkedin.com' and write and hasattr(response,'getheader') else None
     if ack:
      if result.get('id') not in (None,ack):raise ValueError()
      result['id']=ack
     if not isinstance(result,dict):raise ValueError()
     # Never include raw response/error text: providers may echo tokens or public text.
     api_error=result.get('error')
     if host=='open.tiktokapis.com' and isinstance(api_error,dict) and api_error.get('code')=='ok':api_error=None
     if api_error or result.get('ok') is False:raise DeliveryRejected('Площадка отклонила запрос. Проверьте разрешения и токен.')
     return result
 except (DeliveryRejected,DeliveryUnknown):raise
 except Exception as e:
  failure=outcome('Нет корректного подтверждения от площадки ('+type(e).__name__+'); секреты в журнал не записываются')
  raise (_transient(failure) if outcome is DeliveryRejected else failure) from None
 finally:conn.close()

def upload_binary(host,path,headers,body_path,write_guard=None,prefix=b'',suffix=b''):
 """Stream a local file with POST (prefix+file+suffix; multipart framing goes in prefix/suffix). Allowlisted hosts only, JSON answer."""
 if host not in _UPLOAD_HOSTS or not isinstance(path,str) or not path.startswith('/') or any(c in path for c in ('\r','\n','#')):raise DeliveryRejected('Недопустимый адрес площадки')
 body_path=Path(body_path)
 try:size=body_path.stat().st_size
 except OSError:raise DeliveryRejected('Файл видео недоступен') from None
 head={'Accept':'application/json','User-Agent':'EditorialStudio/1.0',**(headers or {})}
 head['Content-Length']=str(len(prefix)+size+len(suffix))
 head.setdefault('Content-Type','application/octet-stream')
 def chunks():
  if prefix:yield prefix
  with body_path.open('rb') as f:
   while True:
    block=f.read(1024*1024)
    if not block:break
    yield block
  if suffix:yield suffix
 conn=http.client.HTTPSConnection(host,timeout=60,context=tls_context());outcome=DeliveryRejected
 try:
  with request_deadline(conn,1200) as track:
   _connect(conn)
   # The guard only checks the account revision; it holds a global lock, so enter it briefly, never across the long stream.
   # Trade-off: check-then-release. An account edit can still land between this check and the first byte, and the request
   # then goes out with the old token; the window is the time to open the stream, and the alternative (holding the
   # global lock for up to twenty minutes of streaming) would freeze every other publisher.
   if write_guard:
    with write_guard():pass
    outcome=DeliveryUnknown
   conn.request('POST',path,body=chunks(),headers=head)
   with conn.getresponse() as response:
    track(response)
    if not 200<=response.status<300:
     error=DeliveryRejected if response.status in (400,401,403,404,405,413,415,422,429) else outcome
     why=_why(response) if host in _META else ''
     failure=error('Площадка не приняла файл (HTTP '+str(response.status)+why+')');failure.status=response.status
     raise failure
    data=response.read(512*1024+1)
    if len(data)>512*1024:raise ValueError()
    result=json.loads(data.decode('utf-8')) if data else {}
    if not isinstance(result,dict):raise ValueError()
    if result.get('error') or result.get('ok') is False or result.get('success') is False:raise DeliveryRejected('Площадка отклонила файл. Проверьте разрешения и токен.')
    return result
 except (DeliveryRejected,DeliveryUnknown):raise
 except Exception as e:raise outcome('Нет корректного подтверждения загрузки ('+type(e).__name__+'); секреты в журнал не записываются') from None
 finally:conn.close()

def _tg_html(content,footer):
 # Plain post text, the closing service line in italics.
 import html
 body=content[:len(content)-len(footer)]
 return html.escape(body,quote=False)+'<i>'+html.escape(footer,quote=False)+'</i>'

def _via_page(a):return str(a.get('token','')).startswith('EAA')

class NativeClient:
 def __init__(self,accounts,transport=None,write_guard=None,uploader=None):self.accounts=accounts;self._send=transport or request;self._upload=uploader or upload_binary;self.write_guard=write_guard or nullcontext;self._pause=time.sleep
 def _call(self,a,method,payload=None,write=False):
  # Чтение при сбое площадки (5xx, обрыв) повторяется один раз; запись — никогда.
  try:return self._call_once(a,method,payload,write)
  except DeliveryRejected as e:
   if write or not getattr(e,'transient',False):raise
   self._pause(2);return self._call_once(a,method,payload,write)
 def _call_once(self,a,method,payload=None,write=False):
  host=_HOSTS[a['platform']]
  # Instagram linked to a Facebook Page publishes with the Page token through the Facebook Graph host.
  if a['platform']=='instagram' and _via_page(a):host=_HOSTS['facebook']
  if a['platform']=='telegram':path='/bot'+a['token']+'/'+method
  elif a['platform'] in ('facebook','instagram'):path='/v25.0/'+method
  elif a['platform']=='threads':path='/v1.0/'+method
  elif a['platform']=='x':path='/2/'+method
  elif a['platform']=='vk':path='/method/'+method;payload=payload or {}
  elif a['platform']=='youtube':path='/youtube/v3/'+method
  elif a['platform']=='tiktok':path='/v2/'+method
  else:path=('/v2/' if method=='userinfo' else '/rest/')+method
  if self._send is request:return request(host,path,a['token'],payload,write,write_guard=self.write_guard)
  with self.write_guard() if write else nullcontext():
   return self._send(host,path,a['token'],payload,write)
 def verify(self,a):
  try:return self._verify(a)
  except DeliveryRejected:raise
  except Exception:raise DeliveryRejected('Не удалось проверить личность и разрешения аккаунта; отправка не выполнялась') from None
 def _verify(self,a):
  platform=a['platform'];target=a['target']
  if platform=='telegram':
   me=self._call(a,'getMe',{}) .get('result',{})
   if type(me.get('id')) is not int or me.get('is_bot') is not True:raise DeliveryRejected('Не подтверждён Telegram-бот')
   chat=self._call(a,'getChat',{'chat_id':target}).get('result',{})
   if type(chat.get('id')) is not int or chat.get('type')!='channel':raise DeliveryRejected('Для публикаций подключите Telegram-канал')
   if target.startswith('-') and str(chat['id'])!=target:raise DeliveryRejected('Площадка вернула другой канал')
   if target.startswith('@') and target[1:].casefold() not in {str(n).casefold() for n in [chat.get('username',''),*chat.get('active_usernames',[])]}:raise DeliveryRejected('Площадка не подтвердила указанное имя канала')
   rights=self._call(a,'getChatMember',{'chat_id':chat['id'],'user_id':me['id']}).get('result',{})
   if rights.get('user',{}).get('id')!=me['id'] or rights.get('status') not in ('administrator','creator') or (rights.get('status')=='administrator' and rights.get('can_post_messages') is not True):raise DeliveryRejected('Боту нужны права администратора канала на публикацию сообщений')
   return {'target':str(chat['id']),'remote_name':str(chat.get('title') or target)[:250]}
  if platform in ('threads','x','vk'):
   from .social_text import verify
   return verify(a,lambda method,payload=None,write=False:self._call(a,method,payload,write))
  if platform in ('youtube','tiktok'):
   from .video_adapters import verify
   return verify(a,lambda method,payload=None,write=False:self._call(a,method,payload,write))
  if platform=='api':
   from .api_connector import verify
   return verify(a)
  if platform=='instagram' and _via_page(a):
   profile=self._call(a,target+'?fields=id,username')
   if profile.get('id')!=target:raise DeliveryRejected('Instagram не связан с этой страницей Facebook или ключ без прав Instagram')
  elif platform=='instagram':
   profile=self._call(a,'me?fields=user_id,username,account_type')
   if 'data' in profile:
    if not isinstance(profile['data'],list) or len(profile['data'])!=1:raise DeliveryRejected('Неоднозначный ответ Instagram об аккаунте')
    profile=profile['data'][0]
   if profile.get('user_id')!=target or str(profile.get('account_type','')).upper() not in ('BUSINESS','MEDIA_CREATOR'):raise DeliveryRejected('Нужен токен выбранного профессионального аккаунта Instagram Business/Creator')
  if platform=='instagram':
   usage=self._call(a,target+'/content_publishing_limit?fields=quota_usage,config').get('data')
   if not isinstance(usage,list) or len(usage)!=1 or type(usage[0].get('quota_usage')) is not int:raise DeliveryRejected('Не подтверждено разрешение Instagram на публикацию')
   cap=usage[0].get('config',{}).get('quota_total')
   if type(cap) is int and usage[0]['quota_usage']>=cap:raise DeliveryRejected('Достигнут суточный лимит Instagram. Повторите проверку позже.')
   # Способ входа (не секрет): ролики загружаются в Instagram только при входе через страницу Facebook.
   return {'target':target,'remote_name':str(profile.get('username') or target)[:250],'login':'facebook' if _via_page(a) else 'instagram'}
  if platform=='facebook':
   page=self._call(a,'me?fields=id,name,category')
   if page.get('id')!=target or not page.get('category'):raise DeliveryRejected('Требуется токен выбранной страницы Facebook, а не личного профиля')
   return {'target':target,'remote_name':str(page.get('name') or target)[:250]}
  if target.startswith('urn:li:person:'):
   me=self._call(a,'userinfo')
   if me.get('sub')!=target.split(':')[-1]:raise DeliveryRejected('Токен LinkedIn относится к другому автору или не имеет OpenID-доступа')
   return {'target':target,'remote_name':str(me.get('name') or target)[:250]}
  # Read only the first ten explicit pages. Never follow provider-supplied URLs.
  for start in range(0,1000,100):
   acl=self._call(a,'organizationAcls?q=roleAssignee&role=ADMINISTRATOR&state=APPROVED&start='+str(start)+'&count=100')
   elements=acl.get('elements',[])
   if any(x.get('organization')==target and x.get('state')=='APPROVED' and x.get('role')=='ADMINISTRATOR' for x in elements if isinstance(x,dict)):return {'target':target,'remote_name':target}
   if len(elements)<100:break
  raise DeliveryRejected('Не подтверждены права администратора организации LinkedIn; нужны r_organization_admin или rw_organization_admin')
 def integrations(self):return [{'id':a['id'],'name':a['name'],'identifier':a['platform'],'disabled':not a.get('verified')} for a in self.accounts]
 def create_post(self,integration_id,platform,content,media=None,pending=None,text_format='plain',footer=None):
  a=next((a for a in self.accounts if a['id']==integration_id),None)
  limits={'telegram':4096,'linkedin':3000,'facebook':63206,'instagram':2200,'api':63206,'threads':500,'x':25000,'vk':16384,'youtube':5000,'tiktok':2200}
  if not a or a['platform']!=platform or not a.get('verified'):raise DeliveryRejected('Аккаунт не проверен или относится к другой площадке')
  if text_format not in ('plain','markdown') or (text_format=='markdown' and platform!='telegram'):raise DeliveryRejected('Неизвестный формат версии. Одобрите вариант заново.')
  if not isinstance(content,str) or not content.strip():raise DeliveryRejected('Для отправки нужен текст варианта.')
  if footer is not None and (not isinstance(footer,str) or not footer.strip() or '\n' in footer or text_format!='plain'):raise DeliveryRejected('Неверная служебная строка поста')
  footer=footer.strip() if footer else None
  italic=platform=='telegram' and footer is not None
  if footer:content=content.rstrip()+'\n\n'+footer
  formatted=platform=='telegram' and text_format=='markdown'
  if (telegram_visible_length(content) if formatted else len(content))>limits[platform] or (formatted and not markdown_to_plain(content).strip()):raise DeliveryRejected('Текст не помещается в лимит площадки. Сократите вариант и одобрите заново.')
  try:content.encode('utf-8')
  except UnicodeEncodeError:raise DeliveryRejected('Недопустимые символы текста') from None
  if platform in ('instagram','youtube','tiktok'):
   from .publication_media import validate_media
   try:media=validate_media(media,platform,required=True)
   except ValueError as e:raise DeliveryRejected(str(e)) from None
  try:verified=self.verify(a)
  except DeliveryRejected:
   if pending and platform in ('instagram','threads','tiktok'):
    try:
     started=datetime.fromisoformat(pending['started_at']);at=datetime.now(timezone.utc)
     if started.tzinfo and timedelta(0)<=at-started<timedelta(minutes=5):return {**pending,'pending':True,'integration_id':integration_id,'platform':platform,'next_check_at':(at+timedelta(seconds=60)).isoformat()}
    except (ValueError,KeyError,TypeError):pass
   raise
  if verified['target']!=a['target']:raise DeliveryRejected('Адрес канала изменился. Повторно проверьте подключение.')
  photo=media.get('url') if platform in ('telegram','facebook') and isinstance(media,dict) and media.get('kind')=='image' and isinstance(media.get('url'),str) and media['url'].startswith('https://') else None
  if platform=='telegram' and photo:
   # A caption holds 1024 characters; a longer post goes as the cover followed by the text.
   caption=None if formatted or len(content)>1024 else content
   try:
    shot=self._call(a,'sendPhoto',{'chat_id':a['target'],'photo':photo,**({'caption':_tg_html(content,footer),'parse_mode':'HTML'} if caption and italic else {'caption':caption} if caption else {})},True)
    sent=shot.get('result',{}) if isinstance(shot,dict) and shot.get('ok') is not False else {}
    if type(sent.get('message_id')) is not int or str(sent.get('chat',{}).get('id'))!=a['target']:raise DeliveryUnknown('Не подтверждена обложка в канале')
   except DeliveryRejected:caption=None;sent=None   # the cover did not go: the text still goes alone
   if caption and sent:return {'post_id':str(sent['message_id']),'integration_id':integration_id,'platform':platform}
  if platform=='telegram':
   payload={'chat_id':a['target'],'text':markdown_to_telegram_html(content) if formatted else _tg_html(content,footer) if italic else content,'link_preview_options':{'is_disabled':True}}
   if formatted or italic:payload['parse_mode']='HTML'
   result=self._call(a,'sendMessage',payload,True)
   if _telegram_entity_error(result):raise DeliveryRejected(TELEGRAM_FORMAT_ERROR)
   if isinstance(result,dict) and result.get('ok') is False:raise DeliveryRejected('Площадка отклонила запрос. Проверьте разрешения и токен.')
   receipt=result.get('result',{})
   if type(receipt.get('message_id')) is not int or str(receipt.get('chat',{}).get('id'))!=a['target']:raise DeliveryUnknown('Не подтверждено сообщение в выбранном канале')
   post_id=str(receipt['message_id'])
  elif platform in ('threads','x','vk'):
   from .social_text import publish
   post_id=publish(a,content,lambda method,payload=None,write=False:self._call(a,method,payload,write),pending)
   if isinstance(post_id,dict):return {**post_id,'integration_id':integration_id,'platform':platform}
  elif platform in ('youtube','tiktok'):
   from .video_adapters import publish
   result=publish(a,content,media,lambda method,payload=None,write=False:self._call(a,method,payload,write),self.write_guard,pending)
   if isinstance(result,dict):return {**result,'integration_id':integration_id,'platform':platform}
   post_id=result
  elif platform=='api':
   from .api_connector import publish
   post_id=publish(a,content,self.write_guard)
  elif platform=='instagram':
   post_id=self._instagram_post(a,content,media,pending)
   if isinstance(post_id,dict):return {**post_id,'integration_id':integration_id,'platform':platform}
  elif platform=='facebook' and photo:
   post_id=self._call(a,a['target']+'/photos',{'url':photo,'message':content,'published':True},True).get('post_id')
   if not isinstance(post_id,str) or not re.fullmatch(re.escape(a['target'])+r'_[0-9]+',post_id):raise DeliveryUnknown('Не подтверждена запись выбранной страницы')
  elif platform=='facebook':
   post_id=self._call(a,a['target']+'/feed',{'message':content},True).get('id')
   if not isinstance(post_id,str) or not re.fullmatch(re.escape(a['target'])+r'_[0-9]+',post_id):raise DeliveryUnknown('Не подтверждена запись выбранной страницы')
  else:
   payload={'author':a['target'],'commentary':content,'visibility':'PUBLIC','distribution':{'feedDistribution':'MAIN_FEED','targetEntities':[],'thirdPartyDistributionChannels':[]},'lifecycleState':'PUBLISHED','isReshareDisabledByAuthor':False}
   post_id=self._call(a,'posts',payload,True).get('id')
   if not isinstance(post_id,str) or not re.fullmatch(r'urn:li:(?:share|ugcPost):[0-9]+',post_id):raise DeliveryUnknown('Не подтверждён идентификатор публикации LinkedIn')
  return {'post_id':post_id,'integration_id':integration_id,'platform':platform}

 def create_reel(self,integration_id,platform,video,caption,ai_generated,pending=None):
  """Короткое вертикальное видео в Instagram Reels, Facebook Reels или Telegram."""
  a=next((a for a in self.accounts if a['id']==integration_id),None)
  limits={'instagram':2200,'facebook':63206,'telegram':1024}
  if platform not in limits:raise DeliveryRejected('Видео на эту площадку не отправляется')
  if not a or a['platform']!=platform or not a.get('verified'):raise DeliveryRejected('Аккаунт не проверен или относится к другой площадке')
  if not isinstance(caption,str) or len(caption)>limits[platform]:raise DeliveryRejected('Подпись не помещается в лимит площадки. Сократите её.')
  try:caption.encode('utf-8')
  except UnicodeEncodeError:raise DeliveryRejected('Недопустимые символы подписи') from None
  video=Path(video);size=0
  if not (pending and platform=='instagram'):    # продолжение обработки уже загруженного видео файла не касается
   try:size=video.stat().st_size if video.is_file() else 0
   except OSError:size=0
   if video.suffix.lower()!='.mp4' or not 0<size<=100*1024*1024:raise DeliveryRejected('Нужен файл .mp4 не больше 100 МБ')
  try:verified=self.verify(a)
  except DeliveryRejected:
   if pending and platform=='instagram':
    try:
     started=datetime.fromisoformat(pending['started_at']);at=datetime.now(timezone.utc)
     if started.tzinfo and timedelta(0)<=at-started<timedelta(minutes=10):return {**pending,'pending':True,'integration_id':integration_id,'platform':platform,'next_check_at':(at+timedelta(seconds=60)).isoformat()}
    except (ValueError,KeyError,TypeError):pass
   raise
  if verified['target']!=a['target']:raise DeliveryRejected('Адрес канала изменился. Повторно проверьте подключение.')
  ident={'integration_id':integration_id,'platform':platform}
  if platform=='instagram':
   post_id=self._instagram_reel(a,video,size,caption,ai_generated,pending)
   if isinstance(post_id,dict):return {**post_id,**ident}
  elif platform=='facebook':
   # start only opens an upload session: nothing is public yet, so an ambiguous answer is Rejected, not Unknown (write=False)
   # Неудачная загрузка ничего не публикует; Meta советует повторить с новой сессией — один раз.
   for attempt in (0,1):
    start=self._call(a,a['target']+'/video_reels',{'upload_phase':'start'},False).get('video_id')
    if not isinstance(start,str) or not re.fullmatch(r'[0-9]{1,40}',start):raise DeliveryRejected('Facebook не выдал номер видео; ничего не опубликовано')
    try:self._rupload(a,'/video-upload/v25.0/'+start,video,size);break
    except DeliveryRejected:
     if attempt:raise
     self._pause(5)
   done=self._call(a,a['target']+'/video_reels',{'upload_phase':'finish','video_id':start,'video_state':'PUBLISHED','description':caption},True)
   if not isinstance(done,dict) or done.get('success') is not True:raise DeliveryUnknown('Facebook не подтвердил публикацию видео')
   post_id=start
  else:
   boundary=uuid.uuid4().hex
   fields=[('chat_id',a['target']),('caption',caption),('supports_streaming','true')] if caption else [('chat_id',a['target']),('supports_streaming','true')]
   prefix=''.join('--'+boundary+'\r\nContent-Disposition: form-data; name="'+k+'"\r\n\r\n'+v+'\r\n' for k,v in fields)
   prefix+='--'+boundary+'\r\nContent-Disposition: form-data; name="video"; filename="reel.mp4"\r\nContent-Type: video/mp4\r\n\r\n'
   result=self._upload('api.telegram.org','/bot'+a['token']+'/sendVideo',{'Content-Type':'multipart/form-data; boundary='+boundary},video,write_guard=self.write_guard,prefix=prefix.encode(),suffix=('\r\n--'+boundary+'--\r\n').encode())
   if isinstance(result,dict) and result.get('ok') is False:raise DeliveryRejected('Площадка отклонила запрос. Проверьте разрешения и токен.')
   receipt=(result or {}).get('result',{}) if isinstance(result,dict) else {}
   if not isinstance(receipt,dict) or type(receipt.get('message_id')) is not int or str((receipt.get('chat') or {}).get('id'))!=a['target']:raise DeliveryUnknown('Не подтверждено сообщение в выбранном канале')
   post_id=str(receipt['message_id'])
  return {'post_id':post_id,**ident}
 def _rupload(self,a,path,video,size):
  # Upload is not publishing: a failure here leaves nothing public, so no write guard and no "unknown" outcome.
  self._upload(_RUPLOAD,path,{'Authorization':'OAuth '+a['token'],'offset':'0','file_size':str(size)},video)
 def _instagram_reel(self,a,video,size,caption,ai_generated,pending=None):
  started=(pending or {}).get('started_at') or now()
  try:
   if pending:
    container=pending['remote_id']
    if pending.get('target')!=a['target'] or pending.get('platform')!='instagram':raise ValueError()
    if datetime.now(timezone.utc)-datetime.fromisoformat(started)>timedelta(minutes=10):raise DeliveryNotPublished('Instagram не обработал видео за десять минут; публикация не вызывалась')
   else:
    container=self._ig_upload(a,video,size,caption,ai_generated)
   if not isinstance(container,str) or not re.fullmatch(r'[0-9]{1,40}',container):raise ValueError()
   try:answer=self._call(a,container+'?fields=status_code,status')
   except DeliveryRejected as e:
    if not getattr(e,'transient',False):raise
    answer={'status_code':'IN_PROGRESS'}     # сбой площадки при проверке: ролик ещё не опубликован, проверим позже
   status=answer.get('status_code')
   if status=='PUBLISHED':raise DeliveryUnknown('Instagram сообщает об уже опубликованном контейнере; нужна ручная сверка')
   if status=='IN_PROGRESS':return {'pending':True,'remote_id':container,'started_at':started,'next_check_at':(datetime.now(timezone.utc)+timedelta(seconds=60)).isoformat(),'target':a['target'],'platform':'instagram'}
   if status!='FINISHED':
    detail=_SECRETS.sub('…',answer.get('status')) [:200] if isinstance(answer.get('status'),str) else ''
    raise DeliveryNotPublished('Instagram не обработал видео; публикация не вызывалась'+(' ('+detail+')' if detail else '. Проверьте формат и размер ролика.'))
  except DeliveryUnknown:
   if 'status' in locals() and status=='PUBLISHED':raise
   raise DeliveryRejected('Контейнер Instagram не подтверждён; публикация не вызывалась') from None
  except DeliveryRejected:raise
  except Exception:raise DeliveryRejected('Не удалось подготовить видео Instagram; публикация не вызывалась') from None
  posted=self._call(a,a['target']+'/media_publish',{'creation_id':container},True).get('id')
  if not isinstance(posted,str) or not re.fullmatch(r'[0-9]{1,40}',posted):raise DeliveryUnknown('Instagram не подтвердил ID публикации')
  return posted

 def _ig_upload(self,a,video,size,caption,ai_generated):
  """Контейнер REELS и загрузка файла; при неудаче загрузки — один повтор с новым контейнером (контейнер не публикуется)."""
  for attempt in (0,1):
   # share_to_feed при upload_type=resumable Meta не поддерживает: только media_type, caption и is_ai_generated.
   container=self._call(a,a['target']+'/media',{'media_type':'REELS','upload_type':'resumable','caption':caption,'is_ai_generated':bool(ai_generated)},True).get('id')
   if not isinstance(container,str) or not re.fullmatch(r'[0-9]{1,40}',container):raise ValueError()
   try:self._rupload(a,'/ig-api-upload/v25.0/'+container,video,size);return container
   except DeliveryRejected as e:
    if attempt:
     if not _via_page(a) and getattr(e,'status',None) in (400,401,403):
      raise DeliveryRejected(str(e)+'. Загрузка роликов в Instagram по API работает только через страницу Facebook: подключите Instagram токеном страницы (EAA…), а не токеном Instagram Login.') from None
     raise
    self._pause(5)

 def add_comment(self,integration_id,platform,post_id,text):
  """Комментарий автора к своему посту: казахский текст, не влезший в пост. В Telegram — ответ на пост в канале."""
  a=next((a for a in self.accounts if a['id']==integration_id),None)
  if not a or a['platform']!=platform or not a.get('verified'):raise DeliveryRejected('Аккаунт не проверен или относится к другой площадке')
  if not isinstance(text,str) or not text.strip() or not isinstance(post_id,str) or not post_id:raise DeliveryRejected('Нет текста комментария или поста')
  if platform=='telegram':
   if not post_id.isdigit():raise DeliveryRejected('Неверный номер сообщения Telegram')
   result=self._call(a,'sendMessage',{'chat_id':a['target'],'text':text,'reply_parameters':{'message_id':int(post_id)},'link_preview_options':{'is_disabled':True}},True)
   if isinstance(result,dict) and result.get('ok') is False:raise DeliveryRejected('Telegram не принял ответ на пост')
   receipt=(result or {}).get('result',{})
   if type(receipt.get('message_id')) is not int:raise DeliveryUnknown('Не подтверждён ответ на пост в канале')
   return str(receipt['message_id'])
  if platform not in ('facebook','instagram') or not re.fullmatch(r'[0-9_]{1,80}',post_id):raise DeliveryRejected('Комментарий на этой площадке не поддерживается')
  try:result=self._call(a,post_id+'/comments',{'message':text},True)
  except DeliveryRejected as e:
   raise DeliveryRejected(str(e).rstrip('.')+'. Проверьте у ключа разрешение '+('instagram_manage_comments' if platform=='instagram' else 'pages_manage_engagement')) from e
  cid=(result or {}).get('id')
  if not isinstance(cid,str) or not cid:raise DeliveryUnknown('Площадка не подтвердила комментарий')
  return cid
 def _instagram_post(self,a,content,media,pending=None):
  started=(pending or {}).get('started_at') or now()
  try:
   if pending:
    container=pending['remote_id']
    if pending.get('target')!=a['target'] or pending.get('platform')!='instagram':raise ValueError()
    if datetime.now(timezone.utc)-datetime.fromisoformat(started)>timedelta(minutes=5):raise DeliveryNotPublished('Instagram не подготовил изображение за пять минут; публикация не вызывалась')
   else:
    payload={'image_url':media['url'],'caption':content}
    if media.get('alt_text'):payload['alt_text']=media['alt_text']
    if 'is_ai_generated' in media:payload['is_ai_generated']=media['is_ai_generated']
    container=self._call(a,a['target']+'/media',payload,True).get('id')
   if not isinstance(container,str) or not re.fullmatch(r'[0-9]{1,40}',container):raise ValueError()
   status=self._call(a,container+'?fields=status_code').get('status_code')
   if status=='PUBLISHED':raise DeliveryUnknown('Instagram сообщает об уже опубликованном контейнере; нужна ручная сверка')
   if status=='IN_PROGRESS':return {'pending':True,'remote_id':container,'started_at':started,'next_check_at':(datetime.now(timezone.utc)+timedelta(seconds=60)).isoformat(),'target':a['target']}
   if status!='FINISHED':raise DeliveryNotPublished('Instagram не подготовил изображение; публикация не вызывалась. Проверьте JPEG и его публичную ссылку.')
  except DeliveryUnknown:
   if 'status' in locals() and status=='PUBLISHED':raise
   raise DeliveryRejected('Контейнер Instagram не подтверждён; публикация не вызывалась') from None
  except DeliveryRejected:raise
  except Exception:raise DeliveryRejected('Не удалось подготовить контейнер Instagram; публикация не вызывалась') from None
  posted=self._call(a,a['target']+'/media_publish',{'creation_id':container},True).get('id')
  if not isinstance(posted,str) or not re.fullmatch(r'[0-9]{1,40}',posted):raise DeliveryUnknown('Instagram не подтвердил ID публикации')
  return posted

class NativeConnections:
 def __init__(self,store,secrets=None):
  self.store=store;self.secrets=secrets if secrets is not None else Keychain()
  self.namespace=hashlib.sha256(str(Path(store.path).resolve()).encode()).hexdigest()[:24]
 def _record(self):return self.store.setting(_SETTINGS,{'accounts':[],'pending_cleanup':[]})
 def _valid_ref(self,ref):return isinstance(ref,str) and re.fullmatch('native-'+self.namespace+'-[a-f0-9]{32}',ref) is not None
 def _public(self,record):
  accounts=[{k:a.get(k) for k in ('id','name','platform','target','verified','verified_at','remote_name','verification','auth_mode','payload_template','response_id_path','test_url','login')}|{'key_present':self._valid_ref(a.get('credential_id'))} for a in record['accounts']]
  fingerprint=json.dumps([self.namespace,[{k:v for k,v in a.items() if k not in ('verified_at','remote_name','login')} for a in record['accounts']]],sort_keys=True).encode()
  result={'accounts':accounts,'revision':hashlib.sha256(fingerprint).hexdigest(),'configured':any(a['key_present'] and a['verified'] for a in accounts)}
  if record.get('pending_cleanup'):result['warning']='Очистка старых ключей не завершена. Разблокируйте связку ключей и нажмите «Повторить очистку».'
  return result
 def public(self):
  with _LOCK:return self._public(self._record())
 def cleanup(self):
  with _LOCK:
   record=self._record();active={a.get('credential_id') for a in record['accounts']};pending=[]
   for ref in record.get('pending_cleanup',[]):
    if ref in active or not self._valid_ref(ref):continue
    try:self.secrets.delete(ref)
    except (ValueError,OSError):pending.append(ref)
   record['pending_cleanup']=pending;self.store.set_setting(_SETTINGS,record);return self._public(record)
 def save(self,data):
  if not isinstance(data,dict):raise ValueError('Неверные настройки аккаунта')
  with _LOCK:
   record=self._record()
   if data.get('revision') not in (None,self._public(record)['revision']):raise ValueError('Подключения изменились. Обновите настройки.')
   existing=next((a for a in record['accounts'] if a['id']==data.get('id')),None)
   if data.get('id') and not existing:raise KeyError(data['id'])
   platform=data.get('platform',existing.get('platform') if existing else None)
   if platform not in {*_HOSTS,'api'}:raise ValueError('Выберите площадку из каталога или другой API')
   target=_target(platform,data.get('target',''));name=data.get('name','')
   if not isinstance(name,str) or not name.strip() or len(name)>250 or not name.isprintable():raise ValueError('Укажите понятное название аккаунта')
   extra={}
   if platform=='api':
    from .api_connector import config
    extra=config({**data,'target':target},existing)
   raw_token=data.get('token','')
   if platform=='api' and extra['auth_mode']=='Basic':
    if not isinstance(raw_token,str) or len(raw_token)>8192 or any(not 32<=ord(c)<=126 for c in raw_token) or (raw_token and ':' not in raw_token):raise ValueError('Для Basic введите логин:пароль приложения без перевода строки')
    token=raw_token
   else:token=_token(raw_token)
   old=existing.get('credential_id') if existing else None
   if existing and platform=='api' and extra['auth_mode']!=existing.get('auth_mode') and not token:raise ValueError('При смене способа авторизации введите ключ заново')
   if token and platform=='telegram' and not re.fullmatch(r'[0-9]{5,20}:[A-Za-z0-9_-]{25,128}',token):raise ValueError('Нужен токен Telegram-бота, полученный от BotFather')
   if not token and (not existing or target!=existing['target'] or platform!=existing['platform']):raise ValueError('Для нового назначения введите его токен')
   account=dict(existing or {},id=existing['id'] if existing else uuid.uuid4().hex,name=name.strip(),platform=platform,target=target,**extra)
   if platform=='api':
    from .api_connector import public_fields_safe
    retained=token or (self.secrets.get(old) if old and self._valid_ref(old) else '')
    public_fields_safe(account,retained)
    if token and old and self._valid_ref(old):public_fields_safe(account,self.secrets.get(old) or '')
   if extra and any(existing is None or existing.get(k)!=v for k,v in extra.items()):account.update(verified=False,verified_at=None,remote_name=None)
   if token or not existing or target!=existing.get('target') or platform!=existing.get('platform'):account.update(verified=False,verified_at=None,remote_name=None)
   if token:
    ref='native-'+self.namespace+'-'+uuid.uuid4().hex
    staged={**record,'pending_cleanup':[*record.get('pending_cleanup',[]),ref]};self.store.set_setting(_SETTINGS,staged)
    try:
     self.secrets.set(ref,token);account['credential_id']=ref
     record['pending_cleanup']=[*record.get('pending_cleanup',[]),*([old] if old else [])]
     record['accounts']=[a for a in record['accounts'] if a['id']!=account['id']]+[account]
     self.store.set_setting(_SETTINGS,record)
    except Exception:
     try:self.cleanup()
     except Exception:pass
     raise
   else:
    record['accounts']=[a for a in record['accounts'] if a['id']!=account['id']]+[account];self.store.set_setting(_SETTINGS,record)
   return self.cleanup()
 def remove_key(self,id,delete=False):
  with _LOCK:
   record=self._record();account=next((a for a in record['accounts'] if a['id']==id),None)
   if not account:raise KeyError(id)
   old=account.get('credential_id');record['pending_cleanup']=[*record.get('pending_cleanup',[]),*([old] if old else [])]
   account.update(credential_id=None,verified=False,verified_at=None)
   if delete:record['accounts']=[a for a in record['accounts'] if a['id']!=id]
   self.store.set_setting(_SETTINGS,record);return self.cleanup()
 def client(self,expected_revision=None):
  with _LOCK:
   record=self._record()
   if expected_revision not in (None,self._public(record)['revision']):raise ValueError('Настройки или ключ аккаунта изменились. Подтвердите отправку заново.')
   accounts=[]
   for raw in record['accounts']:
    ref=raw.get('credential_id')
    if not self._valid_ref(ref):continue
    token=self.secrets.get(ref)
    if token:accounts.append({**raw,'token':token})
   snapshot=self._public(record)['revision']
   @contextmanager
   def write_guard():
    # An account edit commits either before this final gate, or after this one write.
    with _LOCK:
     if self._public(self._record())['revision']!=snapshot:raise DeliveryRejected('Подключение отозвано или изменено; запрос публикации не выполнялся')
     yield
   return NativeClient(accounts,write_guard=write_guard)
 def integrations(self):return self.client().integrations()
 def test(self,id,expected_revision):
  with _LOCK:
   before=self.public()['revision'];client=self.client(expected_revision)
   account=next((a for a in client.accounts if a['id']==id),None)
   if not account:raise ValueError('Ключ аккаунта недоступен. Введите его заново.')
  verified=client.verify(account)
  with _LOCK:
   record=self._record()
   if self._public(record)['revision']!=before:raise ValueError('Настройки изменились во время проверки; повторите её')
   row=next(a for a in record['accounts'] if a['id']==id);row.update(**verified,verified=True,verified_at=now())
   self.store.set_setting(_SETTINGS,record);return self._public(record)
