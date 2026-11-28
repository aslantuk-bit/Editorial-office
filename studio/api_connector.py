"""Owner-configured one-step JSON publishing APIs; no code execution or redirect relay."""
import base64,http.client,json,re
from contextlib import nullcontext
from urllib.parse import urlsplit,urlunsplit,parse_qsl,quote
from .delivery import DeliveryRejected,DeliveryUnknown
from .sources import public_url_shape,validate_public_url,PinnedHTTPS
from .network import request_deadline

AUTH_MODES=('Bearer','Basic','X-API-Key')
_KEYS={'auth_mode','payload_template','response_id_path','test_url'}
def endpoint(value):
 if not isinstance(value,str) or len(value)>2000 or not public_url_shape(value) or any(c.isspace() or c=='\\' for c in value):raise ValueError('Нужен публичный HTTPS-адрес API без логина и пароля')
 p=urlsplit(value)
 if p.scheme!='https' or p.port not in (None,443) or p.fragment:raise ValueError('Для другого API разрешён только публичный HTTPS на порту 443')
 if any(k.casefold() in ('token','access_token','api_key','key','secret','password','authorization') for k,v in parse_qsl(p.query)):raise ValueError('Ключ укажите в защищённом поле, а не в адресе API')
 return value

def destination(value):
 p=urlsplit(endpoint(value));host=p.hostname.lower()
 if ':' in host:host='['+host+']'
 return urlunsplit(('https',host,p.path or '/',p.query,''))

def unique_fields(pairs):
 d=dict(pairs)
 if len(d)!=len(pairs):raise ValueError('Неоднозначный JSON')
 return d

def config(data,previous=None):
 previous=previous or {};result={k:data.get(k,previous.get(k)) for k in _KEYS}
 result['auth_mode']=result['auth_mode'] or 'Bearer'
 if result['auth_mode'] not in AUTH_MODES:raise ValueError('Авторизация: Bearer, Basic или X-API-Key')
 template=result['payload_template']
 if template is None:template={'text':'{{text}}'}
 if isinstance(template,str):
  try:template=json.loads(template,object_pairs_hook=unique_fields)
  except (ValueError,RecursionError):raise ValueError('Шаблон запроса должен быть корректным JSON-объектом') from None
 if not isinstance(template,dict) or len(json.dumps(template,ensure_ascii=False))>24000:raise ValueError('Шаблон запроса — JSON-объект до 24000 символов')
 count=[0]
 def check(value,depth=0):
  if depth>8:raise ValueError('Слишком глубокий шаблон запроса')
  if isinstance(value,str):
   count[0]+=value.count('{{text}}')
   if re.search(r'\{\{.*?\}\}',value.replace('{{text}}','')):raise ValueError('В шаблоне доступна только подстановка {{text}}')
  elif isinstance(value,dict):
   for k,v in value.items():
    if not isinstance(k,str) or '{{' in k:raise ValueError('Названия полей JSON должны быть постоянными строками')
    check(v,depth+1)
  elif isinstance(value,list):
   for v in value:check(v,depth+1)
  elif value is not None and type(value) not in (bool,int,float):raise ValueError('Шаблон содержит неподдерживаемые значения')
 check(template)
 if not count[0]:raise ValueError('Добавьте {{text}} в поле с публичным текстом')
 result['payload_template']=template
 path=result['response_id_path'] or 'id'
 if not isinstance(path,str) or len(path)>200 or not re.fullmatch(r'[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*',path):raise ValueError('Путь ID задаётся именами через точку, например id или data.id')
 result['response_id_path']=path
 target=endpoint(data.get('target',previous.get('target','')))
 test=endpoint(result['test_url'] or target)
 a,b=urlsplit(target),urlsplit(test)
 if (a.hostname.lower(),a.port or 443)!=(b.hostname.lower(),b.port or 443):raise ValueError('Проверочный адрес должен находиться на том же HTTPS-сервере, что и публикация')
 result['test_url']=test
 return result

def render(template,text):
 if isinstance(template,str):return template.replace('{{text}}',text)
 if isinstance(template,dict):return {k:render(v,text) for k,v in template.items()}
 if isinstance(template,list):return [render(v,text) for v in template]
 return template

def secret_fragments(token,mode):
 needles={token,base64.b64encode(token.encode()).decode(),quote(token,safe='')}
 if mode=='Basic':
  password=token.split(':',1)[-1];needles.update((password,quote(password,safe='')))
 return {n for n in needles if n}
def public_fields_safe(account,token):
 def strings(value):
  if isinstance(value,str):yield value
  elif isinstance(value,dict):
   for k,v in value.items():yield from strings(k);yield from strings(v)
  elif isinstance(value,list):
   for v in value:yield from strings(v)
 needles=secret_fragments(token,account['auth_mode'])
 if any(value==n or len(n)>=4 and n in value for value in strings(account) for n in needles):raise ValueError('Ключ или пароль продублирован в открытых полях. Оставьте секрет только в защищённом поле.')

def request(url,token,auth_mode,payload=None,write_guard=None):
 """GET probe or one POST. A validated IP is pinned through TLS; redirects never followed."""
 try:
  endpoint(url);p,ip=validate_public_url(url)
 except Exception:raise DeliveryRejected('Публичный HTTPS-адрес API недоступен или недопустим') from None
 conn=PinnedHTTPS(p.hostname,ip,443);conn.timeout=15;outcome=DeliveryRejected
 headers={'Accept':'application/json','User-Agent':'EditorialStudio/1.0'}
 if auth_mode=='Basic':headers['Authorization']='Basic '+base64.b64encode(token.encode()).decode('ascii')
 elif auth_mode=='Bearer':headers['Authorization']='Bearer '+token
 elif auth_mode=='X-API-Key':headers['X-API-Key']=token
 else:raise DeliveryRejected('Недопустимый способ авторизации')
 body=None
 if payload is not None:
  headers['Content-Type']='application/json';body=json.dumps(payload,ensure_ascii=False,allow_nan=False).encode()
 path=urlunsplit(('','',p.path or '/',p.query,''))
 try:
  from .native import _connect
  with request_deadline(conn,20) as track:
   _connect(conn)
   with (write_guard or nullcontext)() if payload is not None else nullcontext():
    if payload is not None:outcome=DeliveryUnknown
    conn.request('POST' if payload is not None else 'GET',path,body=body,headers=headers)
    with conn.getresponse() as response:
     track(response)
     if not 200<=response.status<300:
      kind=DeliveryRejected if response.status in (400,401,403,404,405,413,415,422,429) else outcome
      raise kind('API не подтвердил запрос (HTTP '+str(response.status)+')')
     length=response.length;raw=response.read(512*1024+1)
     if len(raw)>512*1024 or (length is not None and length!=len(raw)):raise ValueError()
     return json.loads(raw.decode('utf-8'),object_pairs_hook=unique_fields)
 except (DeliveryRejected,DeliveryUnknown):raise
 except Exception:raise outcome('Не получено корректного JSON-подтверждения API') from None
 finally:conn.close()

def verify(account):
 request(account['test_url'],account['token'],account['auth_mode'])
 return {'target':account['target'],'remote_name':urlsplit(account['target']).hostname,'verification':'transport'}

def publish(account,text,write_guard=None):
 response=request(account['target'],account['token'],account['auth_mode'],render(account['payload_template'],text),write_guard=write_guard)
 try:
  value=response
  for part in account['response_id_path'].split('.'):
   value=value[int(part)] if isinstance(value,list) and part.isdigit() else value[part]
  if type(value) is int and value>=0:value=str(value)
  if not isinstance(value,str) or not value.strip() or len(value)>512 or value!=value.strip() or not value.isprintable():raise ValueError()
  # A wrong ID path/echo endpoint must not turn a protected credential into history.
  token=account['token'];needles={token,base64.b64encode(token.encode()).decode(),quote(token,safe='')}
  if account['auth_mode']=='Basic':
   password=token.split(':',1)[-1];needles.update((password,quote(password,safe='')))
  if any(secret and (value==secret or (len(secret)>=4 and secret in value)) for secret in needles):raise ValueError()
 except Exception:raise DeliveryUnknown('API не вернул однозначный ID записи; сначала проверьте сервис вручную') from None
 return value
