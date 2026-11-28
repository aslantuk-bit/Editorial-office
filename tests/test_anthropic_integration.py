import tempfile,unittest
from pathlib import Path
from studio.server import Application
from studio.store import Store
class AnthropicIntegrationTests(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.app=Application(Store(Path(tmp.name)/'db'));self.addCleanup(self.app.executor.shutdown);self.addCleanup(self.app.research_executor.shutdown);self.addCleanup(self.app.projects.shutdown)
 def profile(self):
  try:return self.app.profiles.save({'name':'Общий Claude','kind':'cloud','base_url':'https://api.anthropic.com/v1','model':'claude-sonnet-5-5','web_search':'anthropic'})
  except ValueError:self.fail('Native Anthropic profile must be supported')
 def test_same_native_profile_used_for_prepare_review_and_projects(self):
  p=self.profile();self.app.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
  pair=self.app.model_pair('prepare',True,{p['id']:p['revision']})
  model,_=self.app.projects._cloud({'provider_id':p['id'],'provider_revision':p['revision'],'allow_external':True})
  for client in (*pair,model):
   self.assertEqual(type(client).__name__,'AnthropicResearchModel');self.assertEqual(client.config['model'],'claude-sonnet-5-5');self.assertEqual(client.config['base_url'],p['base_url'])
 def test_search_role_is_separate_from_prepare_and_review(self):
  writer=self.app.profiles.save({'name':'Claude Opus','kind':'cloud','base_url':'https://api.anthropic.com/v1','model':'claude-opus-5-5','web_search':'anthropic'});finder=self.profile()
  self.app.store.set_setting('roles',{'prepare':writer['id'],'review':writer['id']})
  self.assertEqual(self.app.search_model(True,{writer['id']:writer['revision']}).config['model'],'claude-opus-5-5')
  self.app.store.set_setting('roles',{'prepare':writer['id'],'review':writer['id'],'search':finder['id']})
  consent={writer['id']:writer['revision'],finder['id']:finder['revision']}
  for task in ('prepare','check','research'):
   pair=self.app.model_pair(task,True,consent,library=True)
   self.assertEqual([m.config['model'] for m in pair],['claude-opus-5-5']*2)
  self.assertEqual(self.app.search_model(True,consent).config['model'],'claude-sonnet-5-5')
  with self.assertRaises(ValueError):self.app.search_model(True,{writer['id']:writer['revision']})
  status,result=self.app.dispatch('POST','/api/config',{'roles':{'prepare':writer['id'],'review':writer['id'],'search':finder['id']}})
  self.assertEqual(status,200,result);self.assertEqual(result['roles']['search'],finder['id'])
  status,_=self.app.dispatch('POST','/api/config',{'roles':{'project':writer['id']}});self.assertEqual(status,422)
 def test_native_search_profile_requires_cloud_consent(self):
  p=self.profile();self.app.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
  with self.assertRaises(ValueError):self.app.model_pair('prepare',False,{p['id']:p['revision']})
 def test_native_profile_does_not_silently_send_anthropic_key_to_other_host(self):
  with self.assertRaises(ValueError):self.app.profiles.save({'name':'Неверный адрес','kind':'cloud','base_url':'https://other.example.org/v1','model':'claude-sonnet-5-5','web_search':'anthropic'})
 def test_old_anthropic_profile_is_used_via_native_messages(self):
  p=self.app.profiles.save({'name':'Общий Claude','kind':'cloud','base_url':'https://api.anthropic.com/v1','model':'claude-sonnet-5-5'})
  self.app.store.set_setting('roles',{'prepare':p['id'],'review':p['id']});first,_=self.app.model_pair('prepare',True,{p['id']:p['revision']})
  self.assertEqual(type(first).__name__,'AnthropicResearchModel')
 def test_ordinary_chat_provider_retains_its_existing_protocol(self):
  p=self.app.profiles.save({'name':'Совместимый API','kind':'cloud','base_url':'https://other.example.org/v1','model':'fixture','web_search':'responses'})
  self.app.store.set_setting('roles',{'prepare':p['id'],'review':p['id']});first,_=self.app.model_pair('prepare',True,{p['id']:p['revision']},library=True);daily,_=self.app.model_pair('prepare',True,{p['id']:p['revision']})
  project,_=self.app.projects._cloud({'provider_id':p['id'],'provider_revision':p['revision'],'allow_external':True})
  checker,_=self.app.model_pair('check',True,{p['id']:p['revision']})
  self.assertEqual(type(first).__name__,'ResearchModel');self.assertEqual(type(project).__name__,'ResearchModel')
  self.assertEqual(type(checker).__name__,'Model');self.assertEqual(type(daily).__name__,'Model')
  self.assertEqual(type(self.app.search_model(True,{p['id']:p['revision']},research=False)).__name__,'Model')
 def test_full_messages_url_is_normalized_before_saving_native_profile(self):
  p=self.app.profiles.save({'name':'Claude','kind':'cloud','base_url':'https://api.anthropic.com/v1/messages','model':'claude-sonnet-5-5','web_search':'anthropic'})
  self.assertEqual(p['base_url'],'https://api.anthropic.com/v1')
 def test_native_mode_requires_usable_endpoint(self):
  for address in ('','https://api.anthropic.com/wrong'):
   with self.subTest(address=address),self.assertRaises(ValueError):self.app.profiles.save({'name':'Claude','kind':'cloud','base_url':address,'model':'claude-sonnet-5-5','web_search':'anthropic'})
