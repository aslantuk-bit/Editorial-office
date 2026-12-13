import tempfile,unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from studio.store import Store
from studio.plan import Plan,local_now,validate_template

class App:
    def __init__(self,store):self.store=store;self.published=[]
    def pick_targets(self):return [{'platform':'telegram','name':'Канал'}]
    def publish_pick(self,id,revision):self.published.append(id);return self.store.publish_pick(id,revision)

class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db')
        self.app=App(self.store);self.plan=Plan(self.app)
        self.a=self.store.create_pick({'title':'Пост А','category':'life','body':'Текст','origin_url':'https://x.kz/a','pick':{'run':1}})
        self.b=self.store.create_pick({'title':'Пост Б','category':'technology','body':'Текст','origin_url':'https://x.kz/b','pick':{'run':1}})
    def tearDown(self):self.tmp.cleanup()
    def at(self,delta):return (local_now()+delta).strftime('%Y-%m-%dT%H:%M')
    def test_drag_to_day_moves_post_out_of_queue_and_back(self):
        v=self.plan.view();self.assertEqual(len(v['queue']),2);self.assertEqual(len(v['days']),7)
        when=self.at(timedelta(hours=2));self.plan.schedule(self.a['id'],when)
        v=self.plan.view(when[:10]);self.assertEqual([c['id'] for c in v['queue']],[self.b['id']])
        day=[d for d in v['days'] if d['date']==when[:10]][0];self.assertEqual(day['items'][0]['state'],'planned')
        self.plan.schedule(self.a['id'],None);self.assertEqual(len(self.plan.view()['queue']),2)
    def test_past_time_and_bad_template_are_refused(self):
        with self.assertRaises(ValueError):self.plan.schedule(self.a['id'],self.at(-timedelta(hours=1)))
        with self.assertRaises(ValueError):validate_template({'slots':{'7':['10:00']}})
        with self.assertRaises(ValueError):validate_template({'slots':{'1':['25:00']}})
        self.assertEqual(self.plan.save_template({'slots':{'0':['18:00','09:00','09:00'],'2':[]}}),{'0':['09:00','18:00']})
    def test_due_post_is_published_once_and_lands_on_its_day(self):
        self.plan.schedule(self.a['id'],self.at(timedelta(minutes=5)))
        self.plan.publish_due(local_now()+timedelta(minutes=6));self.plan.publish_due(local_now()+timedelta(minutes=7))
        self.assertEqual(self.app.published,[self.a['id']])
        items=[i for d in self.plan.view()['days'] for i in d['items']]
        self.assertEqual([(i['id'],i['state']) for i in items],[(self.a['id'],'published')])
    def test_long_missed_plan_is_not_sent_blindly(self):
        self.plan.schedule(self.a['id'],self.at(timedelta(minutes=5)))
        self.plan.publish_due(local_now()+timedelta(hours=13))
        self.assertEqual(self.app.published,[])
        v=self.plan.view();self.assertTrue(any(c.get('missed_at') for c in v['queue']))
        self.plan.schedule(self.a['id'],self.at(timedelta(hours=1)))   # re-dragging clears the miss
        self.assertFalse(any(c.get('missed_at') for c in self.plan.view()['queue']))
    def test_published_post_cannot_be_planned(self):
        self.store.publish_pick(self.a['id'],self.store.get(self.a['id'])['revision'])
        with self.assertRaises(ValueError):self.plan.schedule(self.a['id'],self.at(timedelta(hours=1)))
    def test_no_network_after_wake_keeps_plan_waiting(self):
        # 07.12 и 08.12: закрытый Mac проснулся «в темноте», сеть не поднялась, все площадки отказали.
        self.app.network_ready=lambda:False
        self.plan.schedule(self.a['id'],self.at(timedelta(minutes=5)))
        self.plan.publish_due(local_now()+timedelta(minutes=6))
        self.assertEqual(self.app.published,[])
        self.assertNotEqual(self.store.get(self.a['id'])['status'],'approved')
        self.app.network_ready=lambda:True
        self.plan.publish_due(local_now()+timedelta(minutes=7))
        self.assertEqual(self.app.published,[self.a['id']])
    def test_failed_delivery_is_resent_a_few_times_then_left_alone(self):
        self.store.publish_pick(self.a['id'],self.store.get(self.a['id'])['revision'])
        self.store.set_pick_delivery(self.a['id'],'telegram',{'status':'failed','error':'сеть'})
        sent=[];self.app.start_pick_delivery=lambda id:sent.append(id)
        t=local_now()
        for i in range(10):self.plan.publish_due(t+timedelta(minutes=10*i))
        self.assertEqual(sent,[self.a['id']]*3)
    def test_unknown_delivery_is_never_resent(self):
        self.store.publish_pick(self.a['id'],self.store.get(self.a['id'])['revision'])
        self.store.set_pick_delivery(self.a['id'],'telegram',{'status':'unknown','error':'нет ответа'})
        sent=[];self.app.start_pick_delivery=lambda id:sent.append(id)
        self.plan.publish_due(local_now()+timedelta(minutes=10))
        self.assertEqual(sent,[])
    def test_default_windows_are_8_and_18_on_weekdays(self):
        self.assertEqual(self.plan.template(),{str(d):['08:00','18:00'] for d in range(5)})
