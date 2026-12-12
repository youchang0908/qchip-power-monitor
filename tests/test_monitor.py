import copy
import json
import math
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.request
import urllib.error
from model import Monitor,FakeDriver,defaults,watts_from_reading
from service import make_server


def wait(predicate,timeout=3):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if predicate():return
        time.sleep(.01)
    raise AssertionError('Timed out waiting for fixture')


class MonitorTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.m=Monitor(self.temp.name,True)
    def tearDown(self):self.m.shutdown();self.temp.cleanup()
    def intent(self,action,params,request_id=None):return self.m.intent({'id':request_id or str(time.time_ns()),'action':action,'params':params})
    def test_units_gain_peak_and_validation(self):
        self.assertAlmostEqual(watts_from_reading(-30,'DBM'),1e-6)
        self.assertAlmostEqual(watts_from_reading(.002,'W'),.002)
        self.assertEqual(watts_from_reading(-1e-8,'W'),-1e-8)
        for value,unit in [(9.9e37,'W'),(math.nan,'W'),(0,'UNKNOWN')]:
            with self.assertRaises(ValueError):watts_from_reading(value,unit)
        key=self.m.config['visible_ids'][0];s=self.m.states[key];s.update(raw_w=1e-6,power_w=.001,max_w=.002)
        self.intent('settings',{'unit':'mW'});self.assertEqual(s['max_w'],.002)
        self.intent('settings',{'unit':'dBm'});self.assertEqual(s['max_w'],.002)
        self.intent('edit_device',{'device_id':key,'name':'renamed','amplification':20})
        self.assertAlmostEqual(s['power_w'],.0001);self.assertIsNone(s['max_w'])
        self.intent('reset_max',{'device_ids':[key]});self.assertAlmostEqual(s['power_w'],.0001)
        before=copy.deepcopy(self.m.config)
        with self.assertRaises(ValueError):self.intent('settings',{'update_interval_ms':0})
        with self.assertRaises(ValueError):self.intent('edit_device',{'device_id':key,'name':'x','amplification':math.nan})
        self.assertEqual(self.m.config,before)
    def test_hidden_stops_queries_and_preserves_selection_order(self):
        self.m.start();wait(lambda:all(d['read_count']>=2 for d in self.m.snapshot()['devices']))
        original=self.m.config['visible_ids'];order=list(reversed(original[:2]))
        self.intent('selection',{'visible_ids':order});time.sleep(.05)
        before={d['id']:d['read_count'] for d in self.m.snapshot()['devices']};time.sleep(.12)
        after={d['id']:d['read_count'] for d in self.m.snapshot()['devices']}
        for key in original[2:]:self.assertEqual(after[key],before[key])
        self.assertGreater(after[order[0]],before[order[0]])
        self.intent('selection',{'visible_ids':[]});time.sleep(.04)
        before=[d['read_count'] for d in self.m.snapshot()['devices']];time.sleep(.08)
        self.assertEqual(before,[d['read_count'] for d in self.m.snapshot()['devices']])
        restored=Monitor(self.temp.name,True);self.assertEqual(restored.config['visible_ids'],[])
    def test_duplicate_id_address_and_remove(self):
        p={'unit':'mW'};self.intent('settings',p,'same');self.intent('settings',p,'same')
        with self.assertRaises(ValueError):self.intent('settings',{'unit':'W'},'same')
        d=self.m.config['devices'][0]
        with self.assertRaises(ValueError):self.intent('add_device',{'name':'dup','address':d['address'].replace(' ::','::'),'amplification':0,'show':True})
        self.intent('remove_device',{'device_id':d['id']})
        with self.assertRaises(ValueError):self.intent('reset_max',{'device_ids':[d['id']]})
        self.assertNotIn(d['id'],self.m.config['visible_ids'])
    def test_failure_latches_without_reconnect(self):
        class Broken(FakeDriver):
            attempts=0
            def read(self):Broken.attempts+=1;raise OSError('fixture timeout')
        self.m.driver_factory=Broken
        first=self.m.config['devices'][0];self.m.config['devices']=[first];self.m.config['visible_ids']=[first['id']];self.m.pending={first['id']}
        self.m.start();wait(lambda:self.m.states[first['id']]['status']=='error');count=Broken.attempts;time.sleep(.1)
        self.assertEqual(Broken.attempts,count)
        self.assertFalse(self.m.states[first['id']]['connected'])
    def test_invalid_reading_is_not_a_fake_low_power_or_peak(self):
        class Invalid(FakeDriver):
            def read(self):raise ValueError('overrange fixture')
        self.m.driver_factory=Invalid
        first=self.m.config['devices'][0];self.m.config['devices']=[first];self.m.config['visible_ids']=[first['id']];self.m.pending={first['id']}
        self.m.start();wait(lambda:self.m.states[first['id']]['invalid_count']>=2)
        s=self.m.snapshot()['devices'][0]
        self.assertTrue(s['connected']);self.assertIsNone(s['power_w']);self.assertIsNone(s['max_w'])
        self.assertGreater(s['read_count'],0);self.assertGreater(s['invalid_count'],0);self.assertEqual(s['failure_count'],0)

    def test_keeps_last_valid_reading_until_five_seconds_then_recovers(self):
        valid_again = threading.Event()

        class Intermittent(FakeDriver):
            def read(self):
                if not getattr(self, 'sent_first', False):
                    self.sent_first = True
                    return 2e-6, 'W'
                if valid_again.is_set():
                    return 1e-6, 'W'
                raise ValueError('invalid fixture reading')

        self.m.driver_factory = Intermittent
        first = self.m.config['devices'][0]
        key = first['id']
        self.m.config.update(devices=[first], visible_ids=[key])
        self.m.pending = {key}
        seconds = [100.0]
        fake_time = SimpleNamespace(monotonic=lambda: seconds[0], time=lambda: 1700000000 + seconds[0])
        with patch('model.time', fake_time):
            self.m.start()
            try:
                wait(lambda: self.m.snapshot()['devices'][0]['invalid_count'] >= 2)
                start = self.m.snapshot()['devices'][0]
                self.assertEqual(start['valid_count'], 1)
                self.assertEqual(start['power_w'], 2e-6)
                for offset in (1.5, 4.99, 5.0):
                    seconds[0] = 100 + offset
                    held = self.m.snapshot()['devices'][0]
                    self.assertEqual(held['power_w'], start['power_w'])
                    self.assertEqual(held['last_read_at'], start['last_read_at'])
                seconds[0] = 105.01
                expired = self.m.snapshot()['devices'][0]
                self.assertTrue(expired['connected'])
                self.assertIsNone(expired['power_w'])
                self.assertIsNone(expired['raw_w'])
                self.assertEqual(expired['max_w'], start['max_w'])

                valid_again.set()
                wait(lambda: self.m.snapshot()['devices'][0]['valid_count'] > 1)
                recovered = self.m.snapshot()['devices'][0]
                self.assertEqual(recovered['power_w'], 1e-6)
                self.assertEqual(recovered['max_w'], start['max_w'])
                self.assertIsNone(recovered['reading_error'])
            finally:
                self.m.shutdown()

    def test_new_hardware_profile_starts_without_lab_addresses(self):
        with tempfile.TemporaryDirectory() as folder:
            new_install = Monitor(folder)
            self.assertEqual(new_install.snapshot()['devices'], [])
            self.assertFalse(new_install.pending)
            self.assertIsNone(new_install.manager)
            self.assertEqual(new_install.snapshot()['logging']['interval_seconds'], 2)

    def test_logging_interval_preserves_explicit_setting(self):
        self.intent('settings', {'log_interval_seconds': 1})
        restored = Monitor(self.temp.name, True)
        self.assertEqual(restored.snapshot()['logging']['interval_seconds'], 1)


class ApiTests(unittest.TestCase):
    def test_auth_origin_and_cached_state(self):
        with tempfile.TemporaryDirectory() as folder:
            s=make_server(0,folder,True);thread=threading.Thread(target=s.serve_forever,daemon=True);thread.start()
            base='http://127.0.0.1:'+str(s.server_port);op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            def req(path,data=None,token='',origin=base):
                headers={'Origin':origin}
                if data is not None:headers.update({'Content-Type':'application/json','X-Qchip-Token':token})
                with op.open(urllib.request.Request(base+path,headers=headers,data=None if data is None else json.dumps(data).encode()),timeout=2) as f:return json.load(f)
            try:
                self.assertEqual(req('/api/power/v1/state')['schema'],'qchip.power.state.v1')
                self.assertIsNone(s.model.worker)
                token=req('/api/session')['token'];data={'id':'x','action':'selection','params':{'visible_ids':[]}}
                with self.assertRaises(urllib.error.HTTPError) as cm:req('/api/power/v1/intent',data)
                self.assertEqual(cm.exception.code,403)
                with self.assertRaises(urllib.error.HTTPError) as cm:req('/api/power/v1/state',origin='https://example.com')
                self.assertEqual(cm.exception.code,403)
                self.assertEqual(req('/api/power/v1/intent',data,token)['visible_ids'],[])
                with self.assertRaises(urllib.error.HTTPError):req('/api/power/v1/intent',{'id':'raw','action':'scpi','params':{'command':'*RST'}},token)
            finally:s.shutdown();thread.join();s.server_close()


if __name__=='__main__':unittest.main()
