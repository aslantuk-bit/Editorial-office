import tempfile,unittest
from pathlib import Path
from studio.store import Store,Conflict
from studio.native import NativeClient,NativeConnections
from studio.delivery import DeliveryRejected,DeliveryUnknown
from studio.distribution import Distribution
from tests.test_native import Secrets

IMAGE={'kind':'image','url':'https://images.example.org/owned-cover.jpg','alt_text':'Құқық және технология'}
class InstagramTests(unittest.TestCase):
 def test_profile_and_token_can_be_saved_without_leaking_secret(self):
  with tempfile.TemporaryDirectory() as d:
   store=Store(Path(d)/'db');c=NativeConnections(store,Secrets());saved=c.save({'platform':'instagram','name':'Мой Instagram','target':'321','token':'private-instagram-token'})
   self.assertFalse(saved['configured']);self.assertNotIn('private-instagram-token',repr(saved));self.assertNotIn('private-instagram-token',repr(store.setting('native_accounts')))
 def client(self,transport):return NativeClient([{'id':'ig','platform':'instagram','target':'321','verified':True,'token':'secret'}],transport=transport)
 def transport(self,host,path,token,payload=None,write=False):
  self.calls.append((host,path,token,payload,write))
  if '/me?' in path:return {'user_id':'321','username':'author','account_type':'BUSINESS'}
  if '/content_publishing_limit?' in path:return {'data':[{'quota_usage':0,'config':{'quota_total':100}}]}
  if path.endswith('/media'):return {'id':'700'}
  if '?fields=status_code' in path:return {'id':'700','status_code':'FINISHED'}
  if path.endswith('/media_publish'):return {'id':'900'}
  raise AssertionError(path)
 def test_instagram_uses_official_host_and_two_stage_image_publish(self):
  self.calls=[];c=self.client(self.transport);reply=c.create_post('ig','instagram','Қазақша жазба',media=IMAGE)
  self.assertEqual(reply['post_id'],'900');self.assertEqual(reply['integration_id'],'ig')
  self.assertEqual({x[0] for x in self.calls},{'graph.instagram.com'})
  writes=[x for x in self.calls if x[-1]];self.assertEqual(len(writes),2)
  self.assertEqual(writes[0][3]['caption'],'Қазақша жазба');self.assertEqual(writes[0][3]['image_url'],IMAGE['url']);self.assertEqual(writes[0][3]['alt_text'],IMAGE['alt_text'])
  self.assertEqual(writes[1][3],{'creation_id':'700'});self.assertNotIn('secret',repr([x[3] for x in self.calls]))
 def test_missing_media_and_wrong_identity_prevent_publication(self):
  self.calls=[];c=self.client(self.transport)
  with self.assertRaises(DeliveryRejected):c.create_post('ig','instagram','Caption')
  self.assertFalse(self.calls)
  c._send=lambda *a,**k:{'user_id':'999','username':'other','account_type':'BUSINESS'}
  with self.assertRaises(DeliveryRejected):c.create_post('ig','instagram','Caption',media=IMAGE)
 def test_processing_error_never_calls_media_publish(self):
  self.calls=[]
  def send(*a,**kw):
   response=self.transport(*a,**kw)
   return {**response,'status_code':'ERROR'} if '?fields=status_code' in a[1] else response
  with self.assertRaises(DeliveryRejected):self.client(send).create_post('ig','instagram','Caption',media=IMAGE)
  self.assertFalse(any(x[1].endswith('/media_publish') for x in self.calls))
 def test_ambiguous_final_publish_has_no_retry(self):
  self.calls=[]
  def send(*a,**kw):
   response=self.transport(*a,**kw)
   if a[1].endswith('/media_publish'):raise DeliveryUnknown('lost')
   return response
  with self.assertRaises(DeliveryUnknown):self.client(send).create_post('ig','instagram','Caption',media=IMAGE)
  self.assertEqual(sum(x[1].endswith('/media_publish') for x in self.calls),1)

class InstagramViaPageTests(unittest.TestCase):
 def test_page_token_publishes_through_facebook_graph(self):
  calls=[]
  def send(host,path,token,payload=None,write=False):
   calls.append((host,path,write))
   if path.endswith('/321?fields=id,username'):return {'id':'321','username':'author'}
   if '/content_publishing_limit?' in path:return {'data':[{'quota_usage':0,'config':{'quota_total':100}}]}
   if path.endswith('/media'):return {'id':'700'}
   if '?fields=status_code' in path:return {'id':'700','status_code':'FINISHED'}
   if path.endswith('/media_publish'):return {'id':'900'}
   raise AssertionError(path)
  c=NativeClient([{'id':'ig','platform':'instagram','target':'321','verified':True,'token':'EAApage'}],transport=send)
  self.assertEqual(c.verify(c.accounts[0])['remote_name'],'author')
  self.assertEqual(c.create_post('ig','instagram','Жазба',media=IMAGE)['post_id'],'900')
  self.assertEqual({x[0] for x in calls},{'graph.facebook.com'})
 def test_unlinked_instagram_is_rejected(self):
  c=NativeClient([{'id':'ig','platform':'instagram','target':'321','verified':True,'token':'EAApage'}],transport=lambda *a,**k:{'id':'999'})
  with self.assertRaises(DeliveryRejected):c.verify(c.accounts[0])

class InstagramDistributionTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.store=Store(Path(self.tmp.name)/'db');self.s=Distribution(self.store)
  m=self.store.create('Право и жизнь','life','Текст')
  m=self.store.revise(m['id'],m['revision'],{'kk_body':'Мәтін','en_body':'Text'})
  m=self.store.save_result(m['id'],m['revision'],{},{'status':'ready_for_review','findings':[]})
  self.m=self.store.review(m['id'],m['revision'],'approve')
 def test_photo_is_part_of_approval_and_calendar_snapshot(self):
  v=self.s.create_variant(self.m['id'],'ru','instagram')
  with self.assertRaises(ValueError):self.s.approve_variant(v['id'],v['revision'])
  v=self.s.edit_variant(v['id'],v['revision'],'Подпись',media=IMAGE);approved=self.s.approve_variant(v['id'],v['revision'])
  delivery=self.s.schedule(v['id'],approved['revision'],'manual','2026-12-01T08:00:00+05:00','',False)
  self.assertEqual(delivery['media'],IMAGE)
  v=self.s.edit_variant(v['id'],approved['revision'],'Подпись',media={**IMAGE,'url':'https://images.example.org/replaced.jpg'})
  self.assertEqual(v['status'],'draft');self.assertNotEqual(v['content_hash'],approved['content_hash']);self.assertEqual(self.s.get_delivery(delivery['id'])['media'],IMAGE)
 def test_instagram_caption_is_not_silently_truncated(self):
  v=self.s.create_variant(self.m['id'],'en','instagram');v=self.s.edit_variant(v['id'],v['revision'],'x'*2201,media=IMAGE)
  with self.assertRaises(ValueError):self.s.approve_variant(v['id'],v['revision'])
 def test_other_platforms_do_not_silently_drop_media(self):
  v=self.s.create_variant(self.m['id'],'ru','linkedin')
  with self.assertRaises(ValueError):self.s.edit_variant(v['id'],v['revision'],'Text',media=IMAGE)

class InstagramPermissionsTests(unittest.TestCase):
 def test_read_only_token_cannot_be_marked_ready(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as d:
   c=NativeConnections(Store(Path(d)/'db'),Secrets());state=c.save({'platform':'instagram','name':'Me','target':'321','token':'secret'});id=state['accounts'][0]['id']
   def send(client,a,method,payload=None,write=False):
    if method.startswith('me?'):return {'user_id':'321','username':'author','account_type':'BUSINESS'}
    raise DeliveryRejected('Missing publish permission')
   with patch('studio.native.NativeClient._call',send):
    with self.assertRaises(DeliveryRejected):c.test(id,state['revision'])
   self.assertFalse(c.public()['configured'])

class PendingInstagramTests(unittest.TestCase):
 client=InstagramTests.client
 transport=InstagramTests.transport
 def test_processing_container_is_resumed_without_second_creation(self):
  self.calls=[];ready=[False]
  def send(*a,**kw):
   response=self.transport(*a,**kw)
   if '?fields=status_code' in a[1]:return {'status_code':'FINISHED' if ready[0] else 'IN_PROGRESS'}
   return response
  c=self.client(send);pending=c.create_post('ig','instagram','Caption',media=IMAGE)
  self.assertTrue(pending['pending']);self.assertEqual(pending['remote_id'],'700');self.assertFalse(any(x[1].endswith('/media_publish') for x in self.calls))
  ready[0]=True;result=c.create_post('ig','instagram','Caption',media=IMAGE,pending=pending)
  self.assertEqual(result['post_id'],'900');self.assertEqual(sum(x[1].endswith('/media') for x in self.calls),1)

class VideoSnapshotTests(unittest.TestCase):
 setUp=InstagramDistributionTests.setUp
 def test_video_metadata_and_visibility_need_explicit_approval(self):
  v=self.s.create_variant(self.m['id'],'ru','youtube')
  v=self.s.edit_variant(v['id'],v['revision'],'Описание',media={'kind':'video','url':'https://images.example.org/video.mp4','title':'Право и жизнь'})
  with self.assertRaises(ValueError):self.s.approve_variant(v['id'],v['revision'])
  media={**v['media'],'privacy':'unlisted','made_for_kids':False,'is_ai_generated':False}
  v=self.s.edit_variant(v['id'],v['revision'],'Описание',media=media);v=self.s.approve_variant(v['id'],v['revision'])
  self.assertEqual(v['media']['privacy'],'unlisted')
  newer=self.s.edit_variant(v['id'],v['revision'],'Описание',media={**media,'privacy':'public'})
  self.assertEqual(newer['status'],'draft');self.assertNotEqual(v['content_hash'],newer['content_hash'])

class CoverEverywhereTests(unittest.TestCase):
 COVER={'kind':'image','url':'https://cdn.example.org/cover.jpg','alt_text':'Обложка'}
 def tg(self,photo_fails=False):
  calls=[]
  def send(host,path,token,payload=None,write=False):
   calls.append((path.rsplit('/',1)[-1],payload))
   method=path.rsplit('/',1)[-1]
   if method=='getMe':return {'result':{'id':7,'is_bot':True}}
   if method=='getChat':return {'result':{'id':-1001,'type':'channel','title':'Тестовый канал'}}
   if method=='getChatMember':return {'result':{'user':{'id':7},'status':'administrator','can_post_messages':True}}
   if method=='sendPhoto':
    if photo_fails:raise DeliveryRejected('bad photo')
    return {'ok':True,'result':{'message_id':10,'chat':{'id':-1001}}}
   if method=='sendMessage':return {'ok':True,'result':{'message_id':11,'chat':{'id':-1001}}}
   raise AssertionError(path)
  return NativeClient([{'id':'t','platform':'telegram','target':'-1001','verified':True,'token':'1:x'}],transport=send),calls
 def test_short_post_is_one_photo_with_caption(self):
  c,calls=self.tg();r=c.create_post('t','telegram','Коротко',media=self.COVER)
  self.assertEqual(r['post_id'],'10');sent=[x for x in calls if x[0].startswith('send')]
  self.assertEqual([x[0] for x in sent],['sendPhoto']);self.assertEqual(sent[0][1]['caption'],'Коротко')
 def test_long_post_is_cover_then_text(self):
  c,calls=self.tg();r=c.create_post('t','telegram','я'*1500,media=self.COVER)
  sent=[x for x in calls if x[0].startswith('send')]
  self.assertEqual([x[0] for x in sent],['sendPhoto','sendMessage']);self.assertNotIn('caption',sent[0][1]);self.assertEqual(r['post_id'],'11')
 def test_rejected_cover_still_sends_text(self):
  c,calls=self.tg(photo_fails=True);r=c.create_post('t','telegram','Текст',media=self.COVER)
  self.assertEqual(r['post_id'],'11');self.assertEqual(calls[-1][0],'sendMessage')
 def test_facebook_posts_photo_with_message(self):
  calls=[]
  def send(host,path,token,payload=None,write=False):
   calls.append((path,payload))
   if 'me?fields' in path:return {'id':'55','name':'Тестовый канал','category':'СМИ'}
   if path.endswith('/55/photos'):return {'id':'9','post_id':'55_9'}
   raise AssertionError(path)
  c=NativeClient([{'id':'f','platform':'facebook','target':'55','verified':True,'token':'EAA'}],transport=send)
  self.assertEqual(c.create_post('f','facebook','Текст',media=self.COVER)['post_id'],'55_9')
  self.assertEqual(calls[-1][1],{'url':self.COVER['url'],'message':'Текст','published':True})

class AiNoteTests(unittest.TestCase):
 NOTE='При подготовке публикации использован ИИ'
 def test_telegram_text_escaped_and_note_in_italics(self):
  c,calls=CoverEverywhereTests().tg()
  c.create_post('t','telegram','Цена <500> & kod_prava',footer=self.NOTE)
  p=calls[-1][1];self.assertEqual(p['parse_mode'],'HTML')
  self.assertEqual(p['text'],'Цена &lt;500&gt; &amp; kod_prava\n\n<i>'+self.NOTE+'</i>')
 def test_telegram_caption_carries_note(self):
  c,calls=CoverEverywhereTests().tg()
  c.create_post('t','telegram','Коротко',media=CoverEverywhereTests.COVER,footer=self.NOTE)
  p=[x for x in calls if x[0]=='sendPhoto'][0][1];self.assertEqual((p['caption'],p['parse_mode']),('Коротко\n\n<i>'+self.NOTE+'</i>','HTML'))
 def test_facebook_gets_plain_note_last(self):
  calls=[]
  def send(host,path,token,payload=None,write=False):
   calls.append(payload)
   return {'id':'55','name':'К','category':'СМИ'} if 'me?fields' in path else {'id':'55_1'}
  c=NativeClient([{'id':'f','platform':'facebook','target':'55','verified':True,'token':'EAA'}],transport=send)
  c.create_post('f','facebook','Текст',footer=self.NOTE);self.assertEqual(calls[-1]['message'],'Текст\n\n'+self.NOTE)
 def test_bad_footer_refused(self):
  c,calls=CoverEverywhereTests().tg()
  with self.assertRaises(DeliveryRejected):c.create_post('t','telegram','Текст',footer='две\nстроки')
