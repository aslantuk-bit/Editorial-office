"""Direct text providers: Threads containers, X user OAuth, VK user wall permission."""
import re
from datetime import datetime,timedelta,timezone
from .delivery import DeliveryRejected,DeliveryUnknown,DeliveryNotPublished

def verify(a,call):
 target=a['target'];platform=a['platform']
 if platform=='x':
  profile=call('users/me').get('data',{})
  if str(profile.get('id'))!=target:raise DeliveryRejected('Нужен пользовательский OAuth-токен выбранного аккаунта X')
  return {'target':target,'remote_name':str(profile.get('username') or profile.get('name') or target)[:250],'verification':'identity'}
 if platform=='threads':
  profile=call('me?fields=id,username,name')
  if profile.get('id')!=target:raise DeliveryRejected('Threads не подтвердил выбранный аккаунт')
  rows=call(target+'/threads_publishing_limit?fields=quota_usage,config').get('data')
  if not isinstance(rows,list) or len(rows)!=1 or type(rows[0].get('quota_usage')) is not int:raise DeliveryRejected('Не подтверждено разрешение threads_content_publish')
  total=rows[0].get('config',{}).get('quota_total')
  if type(total) is int and rows[0]['quota_usage']>=total:raise DeliveryRejected('Достигнут лимит публикаций Threads')
  return {'target':target,'remote_name':str(profile.get('username') or target)[:250]}
 if platform!='vk':raise DeliveryRejected('Неизвестная текстовая площадка')
 users=call('users.get',{}).get('response')
 if not isinstance(users,list) or len(users)!=1 or type(users[0].get('id')) is not int:raise DeliveryRejected('Нужен пользовательский токен VK с правом wall')
 mask=call('account.getAppPermissions',{}).get('response')
 if type(mask) is not int or not mask&8192:raise DeliveryRejected('Токен VK не имеет разрешения wall')
 if target.startswith('-'):
  result=call('groups.getById',{'group_id':target[1:],'fields':'is_admin,admin_level'}).get('response',{})
  groups=result.get('groups') if isinstance(result,dict) else result
  if not isinstance(groups,list) or len(groups)!=1 or str(groups[0].get('id'))!=target[1:] or not groups[0].get('is_admin') or groups[0].get('admin_level',0)<2:raise DeliveryRejected('Для этой стены VK нужны права редактора или администратора сообщества')
  name=groups[0].get('name')
 else:
  if str(users[0]['id'])!=target:raise DeliveryRejected('Личная стена VK не соответствует владельцу токена')
  name=' '.join(str(users[0].get(k,'')) for k in ('first_name','last_name')).strip()
 return {'target':target,'remote_name':str(name or target)[:250]}

def publish(a,text,call,pending=None):
 platform=a['platform'];target=a['target']
 if platform=='x':
  post_id=call('tweets',{'text':text},True).get('data',{}).get('id')
  if not isinstance(post_id,str) or not re.fullmatch(r'[0-9]{1,40}',post_id):raise DeliveryUnknown('X не подтвердил ID записи')
  return post_id
 if platform=='vk':
  payload={'owner_id':target,'message':text}
  if target.startswith('-'):payload['from_group']=1
  result=call('wall.post',payload,True).get('response',{});post_id=result.get('post_id')
  if type(post_id) is not int or post_id<=0:raise DeliveryUnknown('VK не подтвердил запись выбранной стены')
  return target+'_'+str(post_id)
 if platform!='threads':raise DeliveryRejected('Неизвестная текстовая площадка')
 now=datetime.now(timezone.utc)
 if pending:
  try:
   if pending['target']!=target or pending['platform']!='threads':raise ValueError()
   start=datetime.fromisoformat(pending['started_at']);container=pending['remote_id']
   if start.tzinfo is None or now-start>timedelta(minutes=5):raise ValueError()
   if not isinstance(container,str) or not re.fullmatch(r'[0-9]{1,40}',container):raise ValueError()
  except Exception:raise DeliveryNotPublished('Контейнер Threads не готов за пять минут или не соответствует аккаунту') from None
  try:status=call(container+'?fields=status').get('status')
  except DeliveryRejected:status='IN_PROGRESS'
  if status=='PUBLISHED':raise DeliveryUnknown('Threads сообщает об уже опубликованном контейнере; нужна ручная сверка')
  if status=='FINISHED':
   post_id=call(target+'/threads_publish',{'creation_id':container},True).get('id')
   if not isinstance(post_id,str) or not re.fullmatch(r'[0-9]{1,40}',post_id):raise DeliveryUnknown('Threads не подтвердил публикацию')
   return post_id
  if status!='IN_PROGRESS':raise DeliveryNotPublished('Threads не подготовил контейнер; публикация не вызывалась')
 else:
  start=now
  try:container=call(target+'/threads',{'media_type':'TEXT','text':text},True).get('id')
  except DeliveryUnknown:raise DeliveryRejected('Контейнер Threads не подтверждён; публикация не вызывалась') from None
  if not isinstance(container,str) or not re.fullmatch(r'[0-9]{1,40}',container):raise DeliveryRejected('Threads не подтвердил контейнер; публикация не вызывалась')
 return {'pending':True,'remote_id':container,'target':target,'platform':'threads','started_at':start.isoformat(),'next_check_at':(now+timedelta(seconds=60)).isoformat()}
