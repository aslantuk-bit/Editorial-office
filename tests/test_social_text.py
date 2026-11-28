import unittest
from studio.native import NativeClient
from studio.delivery import DeliveryRejected
class SocialTextTests(unittest.TestCase):
 def client(self,platform,target,send):return NativeClient([{'id':'a','platform':platform,'target':target,'verified':True,'token':'secret'}],transport=send)
 def test_x_user_context_identity_and_direct_post(self):
  calls=[]
  def send(host,path,token,payload=None,write=False):
   calls.append((host,path,payload,write));return {'data':{'id':'42','name':'Author'}} if not write else {'data':{'id':'900'}}
  result=self.client('x','42',send).create_post('a','x','Право и технологии')
  self.assertEqual(result['post_id'],'900');self.assertEqual(calls[-1],('api.x.com','/2/tweets',{'text':'Право и технологии'},True))
 def test_vk_user_identity_and_wall_permission_before_send(self):
  calls=[]
  def send(host,path,token,payload=None,write=False):
   calls.append((host,path,payload,write))
   if path.endswith('users.get'):return {'response':[{'id':42,'first_name':'Author'}]}
   if path.endswith('account.getAppPermissions'):return {'response':8192}
   return {'response':{'post_id':900}}
  result=self.client('vk','42',send).create_post('a','vk','Текст')
  self.assertEqual(result['post_id'],'42_900');self.assertEqual(calls[-1][0],'api.vk.com');self.assertEqual(calls[-1][2]['owner_id'],'42')
 def test_threads_container_pending_then_single_publish(self):
  calls=[]
  def send(host,path,token,payload=None,write=False):
   calls.append((host,path,payload,write))
   if '/me?' in path:return {'id':'42','username':'author'}
   if '/threads_publishing_limit?' in path:return {'data':[{'quota_usage':0,'config':{'quota_total':250}}]}
   if path.endswith('/threads'):return {'id':'700'}
   if '?fields=status' in path:return {'status':'FINISHED'}
   return {'id':'900'}
  c=self.client('threads','42',send);pending=c.create_post('a','threads','Text')
  self.assertTrue(pending['pending']);self.assertFalse(any(x[1].endswith('threads_publish') for x in calls))
  result=c.create_post('a','threads','Text',pending=pending)
  self.assertEqual(result['post_id'],'900');self.assertEqual(sum(x[1].endswith('/threads') for x in calls),1)
 def test_foreign_x_actor_never_posts(self):
  calls=[]
  def send(host,path,token,payload=None,write=False):calls.append(write);return {'data':{'id':'99'}}
  with self.assertRaises(DeliveryRejected):self.client('x','42',send).create_post('a','x','Text')
  self.assertNotIn(True,calls)
