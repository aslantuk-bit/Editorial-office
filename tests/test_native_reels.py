import tempfile,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from studio.delivery import DeliveryRejected,DeliveryUnknown
from studio.native import NativeClient,upload_binary

class Fakes:
 def __init__(self,ig_status=('FINISHED',)):
  self.calls=[];self.uploads=[];self.ig_status=list(ig_status)
 def transport(self,host,path,token,payload=None,write=False):
  self.calls.append((host,path,payload,write))
  if path.endswith('getMe'):return {'ok':True,'result':{'id':123,'is_bot':True}}
  if path.endswith('getChat'):return {'ok':True,'result':{'id':-100123,'type':'channel','title':'K'}}
  if path.endswith('getChatMember'):return {'ok':True,'result':{'status':'administrator','can_post_messages':True,'user':{'id':123}}}
  if path.endswith('content_publishing_limit?fields=quota_usage,config'):return {'data':[{'quota_usage':1,'config':{'quota_total':50}}]}
  if path.endswith('?fields=id,username'):return {'id':'555','username':'u'}
  if path.endswith('me?fields=user_id,username,account_type'):return {'user_id':'555','username':'u','account_type':'BUSINESS'}
  if path.endswith('?fields=id,name,category'):return {'id':'777','name':'P','category':'c'}
  if path.endswith('/media'):return {'id':'9001'}
  if path.endswith('?fields=status_code,status'):return {'status_code':self.ig_status.pop(0)}
  if path.endswith('/media_publish'):return {'id':'4242'}
  if path.endswith('/video_reels'):
   return {'video_id':'8800'} if payload['upload_phase']=='start' else {'success':True}
  if path.endswith('sendVideo'):return {'ok':True,'result':{'message_id':5,'chat':{'id':-100123}}}
  raise AssertionError(path)
 def uploader(self,host,path,headers,body_path,write_guard=None,**kw):
  self.uploads.append((host,path,dict(headers),Path(body_path),kw))
  if host=='api.telegram.org':return {'ok':True,'result':{'message_id':5,'chat':{'id':-100123}}}
  return {'success':True}

class ReelTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.video=Path(self.tmp.name)/'r.mp4';self.video.write_bytes(b'x'*2048)
  self.f=Fakes()
 def tearDown(self):self.tmp.cleanup()
 def client(self,platform,target,token,ig_status=('FINISHED',)):
  self.f=Fakes(ig_status)
  c=NativeClient([{'id':'a','platform':platform,'target':target,'verified':True,'token':token}],transport=self.f.transport,uploader=self.f.uploader)
  c._pause=lambda s:None;return c
 def failing_uploads(self,c,times,status=400):
  left=[times]
  def up(host,path,headers,body,write_guard=None,**kw):
   self.f.uploads.append((host,path,dict(headers),Path(body),kw))
   if left[0]>0:
    left[0]-=1;e=DeliveryRejected('Площадка не приняла файл (HTTP '+str(status)+')');e.status=status;raise e
   return {'success':True}
  c._upload=up
 def test_instagram_upload_retried_with_new_container(self):
  c=self.client('instagram','555','EAAtoken');self.failing_uploads(c,1)
  r=c.create_reel('a','instagram',self.video,'x',False)
  self.assertEqual(r['post_id'],'4242');self.assertEqual(sum(1 for x in self.f.calls if x[1].endswith('/media')),2);self.assertEqual(len(self.f.uploads),2)
 def test_instagram_login_token_upload_refusal_explains_page_token(self):
  c=self.client('instagram','555','IGAAtoken');self.failing_uploads(c,2)
  with self.assertRaises(DeliveryRejected) as cm:c.create_reel('a','instagram',self.video,'x',False)
  self.assertIn('токеном страницы',str(cm.exception));self.assertFalse(any(x[1].endswith('media_publish') for x in self.f.calls))
  c=self.client('instagram','555','EAAtoken');self.failing_uploads(c,2)
  with self.assertRaises(DeliveryRejected) as cm:c.create_reel('a','instagram',self.video,'x',False)
  self.assertNotIn('токеном страницы',str(cm.exception))
 def test_facebook_upload_retried_with_new_session(self):
  c=self.client('facebook','777','EAAtoken');self.failing_uploads(c,1)
  r=c.create_reel('a','facebook',self.video,'x',False)
  self.assertEqual(r['post_id'],'8800');self.assertEqual(sum(1 for x in self.f.calls if x[1].endswith('/video_reels') and x[2]['upload_phase']=='start'),2)
  c=self.client('facebook','777','EAAtoken');self.failing_uploads(c,2)
  with self.assertRaises(DeliveryRejected):c.create_reel('a','facebook',self.video,'x',False)
  self.assertFalse(any(x[2] and x[2].get('upload_phase')=='finish' for x in self.f.calls))
 def test_instagram_status_server_error_waits_instead_of_failing(self):
  c=self.client('instagram','555','EAAtoken');orig=c._send
  def send(host,path,token,payload=None,write=False):
   if path.endswith('?fields=status_code,status'):
    from studio.native import _transient
    raise _transient(DeliveryRejected('HTTP 500'))
   return orig(host,path,token,payload,write)
  c._send=send
  r=c.create_reel('a','instagram',self.video,'x',False)
  self.assertTrue(r['pending']);self.assertFalse(any(x[1].endswith('media_publish') for x in self.f.calls))
 def test_instagram_error_status_is_named(self):
  c=self.client('instagram','555','EAAtoken',('ERROR',));orig=c._send
  c._send=lambda host,path,token,payload=None,write=False:{'status_code':'ERROR','status':'Error: Video codec not supported EAAsecret123'} if path.endswith('status_code,status') else orig(host,path,token,payload,write)
  from studio.delivery import DeliveryNotPublished
  with self.assertRaises(DeliveryNotPublished) as cm:c.create_reel('a','instagram',self.video,'x',False)
  self.assertIn('Video codec not supported',str(cm.exception));self.assertNotIn('EAAsecret',str(cm.exception))
 def test_read_retried_once_on_server_error_write_never(self):
  from studio.native import _transient
  c=self.client('facebook','777','EAAtoken');n=[]
  def send(host,path,token,payload=None,write=False):
   n.append(write);raise _transient(DeliveryRejected('HTTP 500'))
  c._send=send
  with self.assertRaises(DeliveryRejected):c._call(c.accounts[0],'me')
  self.assertEqual(n,[False,False]);n.clear()
  with self.assertRaises(DeliveryRejected):c._call(c.accounts[0],'x',{'a':1},True)
  self.assertEqual(n,[True])
 def test_instagram_reel_flow(self):
  c=self.client('instagram','555','EAAtoken')
  r=c.create_reel('a','instagram',self.video,'Подпись',True)
  self.assertEqual(r,{'post_id':'4242','integration_id':'a','platform':'instagram'})
  media=next(x for x in self.f.calls if x[1].endswith('/media'))
  self.assertEqual(media[2]['media_type'],'REELS');self.assertIs(media[2]['is_ai_generated'],True)
  self.assertEqual(media[2]['upload_type'],'resumable');self.assertNotIn('share_to_feed',media[2]);self.assertEqual(media[2]['caption'],'Подпись')
  host,path,h,body,_=self.f.uploads[0]
  self.assertEqual((host,path),('rupload.facebook.com','/ig-api-upload/v25.0/9001'))
  self.assertEqual(h['Authorization'],'OAuth EAAtoken');self.assertEqual(h['offset'],'0');self.assertEqual(h['file_size'],'2048')
  order=[x[1].rsplit('/',1)[-1] for x in self.f.calls]
  self.assertLess(order.index('media'),order.index('9001?fields=status_code,status'));self.assertLess(order.index('9001?fields=status_code,status'),order.index('media_publish'))
 def test_instagram_reel_pending_then_published(self):
  c=self.client('instagram','555','EAAtoken',('IN_PROGRESS',))
  r=c.create_reel('a','instagram',self.video,'x',False)
  self.assertTrue(r['pending']);self.assertEqual(r['remote_id'],'9001');self.assertEqual(r['target'],'555')
  self.assertFalse(any(x[1].endswith('media_publish') for x in self.f.calls))
  n=len(self.f.uploads);self.f.ig_status=['FINISHED']
  r2=c.create_reel('a','instagram',self.video,'x',False,pending=r)
  self.assertEqual(r2['post_id'],'4242');self.assertEqual(len(self.f.uploads),n)
  self.assertEqual(sum(1 for x in self.f.calls if x[1].endswith('/media')),1)
 def test_instagram_pending_expires_after_ten_minutes(self):
  c=self.client('instagram','555','EAAtoken',('IN_PROGRESS',))
  old=(datetime.now(timezone.utc)-timedelta(minutes=11)).isoformat()
  from studio.delivery import DeliveryNotPublished
  with self.assertRaises(DeliveryNotPublished):c.create_reel('a','instagram',self.video,'x',False,pending={'pending':True,'remote_id':'9001','started_at':old,'target':'555','platform':'instagram'})
  mid=(datetime.now(timezone.utc)-timedelta(minutes=7)).isoformat()
  r=c.create_reel('a','instagram',self.video,'x',False,pending={'pending':True,'remote_id':'9001','started_at':mid,'target':'555','platform':'instagram'})
  self.assertTrue(r['pending'])
 def test_facebook_reel_three_phases(self):
  c=self.client('facebook','777','EAAtoken')
  r=c.create_reel('a','facebook',self.video,'Описание',False)
  self.assertEqual(r['post_id'],'8800')
  reels=[x for x in self.f.calls if x[1].endswith('/video_reels')]
  self.assertEqual(reels[0][2],{'upload_phase':'start'})
  self.assertEqual(reels[1][2],{'upload_phase':'finish','video_id':'8800','video_state':'PUBLISHED','description':'Описание'})
  self.assertFalse(reels[0][3]);self.assertTrue(reels[1][3])      # start ничего не публикует, finish — запись
  host,path,h,_,_=self.f.uploads[0]
  self.assertEqual((host,path),('rupload.facebook.com','/video-upload/v25.0/8800'));self.assertEqual(h['file_size'],'2048');self.assertEqual(h['offset'],'0')
 def test_facebook_finish_needs_explicit_success(self):
  for answer in ({},{'success':'true'},{'success':None}):
   c=self.client('facebook','777','EAAtoken');orig=c._call
   c._call=lambda a,m,p=None,w=False,orig=orig,answer=answer:answer if p and p.get('upload_phase')=='finish' else orig(a,m,p,w)
   with self.assertRaises(DeliveryUnknown):c.create_reel('a','facebook',self.video,'x',False)
 def test_facebook_start_ambiguity_is_rejected_not_unknown(self):
  from unittest import mock
  from studio import native
  c=NativeClient([{'id':'a','platform':'facebook','target':'777','verified':True,'token':'EAAtoken'}],uploader=self.f.uploader)
  c.verify=lambda a:{'target':'777'}
  calls=[]
  def fake(host,path,token,payload=None,write=False,write_guard=None):
   calls.append((path,write))
   raise (DeliveryUnknown if write else DeliveryRejected)('нет ответа')
  with mock.patch.object(native,'request',fake),mock.patch.object(c,'_send',fake):
   with self.assertRaises(DeliveryRejected) as cm:c.create_reel('a','facebook',self.video,'x',False)
  self.assertNotIsInstance(cm.exception,DeliveryUnknown);self.assertEqual(calls,[('/v25.0/777/video_reels',False)])
  self.assertEqual(self.f.uploads,[])
 def test_instagram_resume_does_not_need_the_file(self):
  c=self.client('instagram','555','EAAtoken',('FINISHED',))
  pending={'pending':True,'remote_id':'9001','started_at':(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),'target':'555','platform':'instagram'}
  r=c.create_reel('a','instagram',Path(self.tmp.name)/'gone.mp4','x',False,pending=pending)
  self.assertEqual(r['post_id'],'4242');self.assertEqual(self.f.uploads,[])
  with self.assertRaises(DeliveryRejected):self.client('instagram','555','EAAtoken').create_reel('a','instagram',Path(self.tmp.name)/'gone.mp4','x',False)
 def test_media_publish_is_a_write(self):
  c=self.client('instagram','555','EAAtoken');c.create_reel('a','instagram',self.video,'x',False)
  publish=next(x for x in self.f.calls if x[1].endswith('/media_publish'))
  self.assertTrue(publish[3]);self.assertEqual(publish[2],{'creation_id':'9001'})
  self.assertTrue(next(x for x in self.f.calls if x[1].endswith('/media'))[3])
 def test_telegram_upload_gets_the_write_guard(self):
  from contextlib import contextmanager
  @contextmanager
  def guard():yield
  seen=[]
  c=NativeClient([{'id':'a','platform':'telegram','target':'-100123','verified':True,'token':'1:a'}],transport=self.f.transport,write_guard=guard,
                 uploader=lambda host,path,headers,body,write_guard=None,**kw:seen.append(write_guard) or self.f.uploader(host,path,headers,body,write_guard,**kw))
  c.create_reel('a','telegram',self.video,'x',False)
  self.assertIs(seen[0],guard)
 def test_telegram_send_video_multipart(self):
  c=self.client('telegram','-100123','123:abc')
  r=c.create_reel('a','telegram',self.video,'Подпись',False)
  self.assertEqual(r['post_id'],'5')
  host,path,h,body,kw=self.f.uploads[0]
  self.assertEqual((host,path),('api.telegram.org','/bot123:abc/sendVideo'));self.assertEqual(body,self.video)
  self.assertTrue(h['Content-Type'].startswith('multipart/form-data; boundary='))
  pre=kw['prefix'].decode();self.assertIn('name="chat_id"\r\n\r\n-100123',pre);self.assertIn('name="caption"\r\n\r\nПодпись',pre)
  self.assertIn('name="supports_streaming"\r\n\r\ntrue',pre);self.assertIn('name="video"; filename="',pre)
  boundary=h['Content-Type'].split('boundary=')[1];self.assertEqual(kw['suffix'],('\r\n--'+boundary+'--\r\n').encode())
 def test_telegram_receipt_for_other_chat_is_unknown(self):
  c=self.client('telegram','-100123','123:abc')
  c._upload=lambda *a,**k:{'ok':True,'result':{'message_id':5,'chat':{'id':-1}}}
  with self.assertRaises(DeliveryUnknown):c.create_reel('a','telegram',self.video,'x',False)
 def test_upload_and_request_host_lists_are_separate(self):
  from studio.native import request
  with self.assertRaises(DeliveryRejected):request('rupload.facebook.com','/x','tok',{})
  with self.assertRaises(DeliveryRejected):upload_binary('graph.facebook.com','/x',{},self.video)
  with self.assertRaises(DeliveryRejected):upload_binary('api.linkedin.com','/x',{},self.video)
 def test_upload_host_allowlist(self):
  with self.assertRaises(DeliveryRejected):upload_binary('evil.example.com','/x',{},self.video)
  with self.assertRaises(DeliveryRejected):upload_binary('rupload.facebook.com','x',{},self.video)
 def test_caption_over_limit_rejected(self):
  for p,t,tok,n in (('instagram','555','EAAt',2201),('telegram','-100123','1:a',1025)):
   c=self.client(p,t,tok)
   with self.assertRaises(DeliveryRejected):c.create_reel('a',p,self.video,'я'*n,False)
   self.assertFalse(self.f.calls or self.f.uploads)
 def test_file_checks(self):
  c=self.client('facebook','777','EAAt')
  bad=Path(self.tmp.name)/'r.mov';bad.write_bytes(b'x')
  for v in (Path(self.tmp.name)/'none.mp4',bad):
   with self.assertRaises(DeliveryRejected):c.create_reel('a','facebook',v,'x',False)
  big=Path(self.tmp.name)/'big.mp4'
  with big.open('wb') as f:f.truncate(100*1024*1024+1)
  with self.assertRaises(DeliveryRejected):c.create_reel('a','facebook',big,'x',False)
  with self.assertRaises(DeliveryRejected):c.create_reel('a','tiktok',self.video,'x',False)
  self.assertFalse(self.f.calls)
class _Resp:
 status=200;length=None
 def __enter__(self):return self
 def __exit__(self,*a):return False
 def read(self,n=-1):return b'{"success":true}'
class _Conn:
 sent=None
 def __init__(self,*a,**k):pass
 def connect(self):pass
 def close(self):pass
 def request(self,method,path,body=None,headers=None):
  _Conn.sent=(method,path,headers,b''.join(body))
 def getresponse(self):return _Resp()
class UploadStreamTests(unittest.TestCase):
 def test_streams_prefix_file_suffix_with_length(self):
  from unittest import mock
  with tempfile.TemporaryDirectory() as d:
   f=Path(d)/'v.mp4';f.write_bytes(b'abc'*1000)
   with mock.patch('studio.native.http.client.HTTPSConnection',_Conn):
    r=upload_binary('rupload.facebook.com','/x',{'offset':'0'},f,prefix=b'P',suffix=b'S')
  self.assertEqual(r,{'success':True});m,p,h,b=_Conn.sent
  self.assertEqual((m,b),('POST',b'P'+b'abc'*1000+b'S'));self.assertEqual(h['Content-Length'],str(len(b)))
class _GuardConn(_Conn):
 status=200;events=None;boom=None
 def request(self,method,path,body=None,headers=None):
  _GuardConn.events.append('stream-start')
  if _GuardConn.boom:raise _GuardConn.boom
  b''.join(body);_GuardConn.events.append('stream-end')
 def getresponse(self):
  r=_Resp();r.status=_GuardConn.status;return r
class WhyTests(unittest.TestCase):
 def test_meta_reason_without_secrets(self):
  from studio.native import _why
  class R:
   def __init__(self,b):self.b=b
   def read(self,n=-1):return self.b
  self.assertEqual(_why(R(b'{"error":{"code":100,"error_subcode":2207026,"message":"Bad token EAAabc123 here"}}')),': код 100/2207026 · Bad token … here')
  self.assertEqual(_why(R(b'{"debug_info":{"retriable":false,"type":"ProcessingFailedError","message":"Request processing failed"}}')),': ProcessingFailedError · Request processing failed')
  self.assertEqual(_why(R(b'not json')),'');self.assertEqual(_why(R(b'')),'')
class UploadGuardTests(unittest.TestCase):
 def run_upload(self,status=200,boom=None):
  from unittest import mock
  from contextlib import contextmanager
  ev=[];_GuardConn.events=ev;_GuardConn.status=status;_GuardConn.boom=boom
  @contextmanager
  def guard():
   ev.append('guard-enter');yield;ev.append('guard-exit')
  with tempfile.TemporaryDirectory() as d:
   f=Path(d)/'v.mp4';f.write_bytes(b'a'*10)
   with mock.patch('studio.native.http.client.HTTPSConnection',_GuardConn):
    try:return ev,upload_binary('api.telegram.org','/x',{},f,write_guard=guard)
    except Exception as e:return ev,e
 def test_guard_not_held_while_streaming(self):
  ev,r=self.run_upload()
  self.assertEqual(r,{'success':True});self.assertEqual(ev,['guard-enter','guard-exit','stream-start','stream-end'])
 def test_5xx_and_timeout_after_stream_start_are_unknown(self):
  self.assertIsInstance(self.run_upload(status=502)[1],DeliveryUnknown)
  self.assertIsInstance(self.run_upload(boom=TimeoutError())[1],DeliveryUnknown)
 def test_4xx_is_rejected(self):
  self.assertIsInstance(self.run_upload(status=400)[1],DeliveryRejected)
  self.assertNotIsInstance(self.run_upload(status=403)[1],DeliveryUnknown)
 def test_guard_refusal_sends_nothing(self):
  from unittest import mock
  from contextlib import contextmanager
  @contextmanager
  def guard():
   raise DeliveryRejected('revoked');yield
  _GuardConn.events=[];_GuardConn.status=200;_GuardConn.boom=None
  with tempfile.TemporaryDirectory() as d:
   f=Path(d)/'v.mp4';f.write_bytes(b'a')
   with mock.patch('studio.native.http.client.HTTPSConnection',_GuardConn),self.assertRaises(DeliveryRejected):upload_binary('api.telegram.org','/x',{},f,write_guard=guard)
  self.assertEqual(_GuardConn.events,[])
if __name__=='__main__':unittest.main()
class LoginKindTests(unittest.TestCase):
 def test_instagram_verify_names_login_kind_without_secret(self):
  for token,kind in (('EAAtoken','facebook'),('IGAAtoken','instagram')):
   f=Fakes();c=NativeClient([{'id':'a','platform':'instagram','target':'555','verified':True,'token':token}],transport=f.transport)
   if kind=='instagram':
    orig=f.transport;c._send=lambda h,p,t,pl=None,w=False:{'user_id':'555','username':'u','account_type':'BUSINESS'} if p.endswith('me?fields=user_id,username,account_type') else orig(h,p,t,pl,w)
   v=c.verify(c.accounts[0]);self.assertEqual(v['login'],kind);self.assertNotIn(token,str(v))
