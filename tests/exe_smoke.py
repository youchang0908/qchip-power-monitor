"""Actual frozen EXE, temporary simulation profile, never the production port."""
import json
import io
import zipfile
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from model import VERSION
sys.path.insert(0, str(root / 'notebook'))
from power_monitor import connect

exe=root/'release'/f'desktop_{VERSION}'/'Qchip Power Monitor.exe';base='http://127.0.0.1:28875'
op=urllib.request.build_opener(urllib.request.ProxyHandler({}));token=None
def req(path,body=None):
    headers={'Origin':base}
    if body is not None:headers.update({'Content-Type':'application/json','X-Qchip-Token':token})
    with op.open(urllib.request.Request(base+path,headers=headers,data=None if body is None else json.dumps(body).encode()),timeout=3) as f:return json.load(f)
def intent(action,params):return req('/api/power/v1/intent',{'id':str(time.time_ns()),'action':action,'params':params})
def log_request(action, **params):
    path='/api/power/v1/log/'+action+'?'+urllib.parse.urlencode(params)
    request=urllib.request.Request(base+path,headers={'X-Qchip-Token':token})
    with op.open(request,timeout=3) as f:
        return f.read() if action=='export.csv' else json.load(f)
def wait(predicate):
    until=time.monotonic()+8
    while time.monotonic()<until:
        if predicate():return
        time.sleep(.03)
    raise AssertionError('Fixture deadline')
with socket.socket() as s:assert s.connect_ex(('127.0.0.1',28875))!=0
with tempfile.TemporaryDirectory(prefix='qchip-power-exe-') as temp:
    folder=Path(temp);process=None
    def start():
        global token
        p=subprocess.Popen([str(exe),'--device','simulation','--headless','--data-dir',str(folder/'data')],env=dict(os.environ,LOCALAPPDATA=str(folder/'private')),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        def ready():
            global token
            if p.poll() is not None:raise AssertionError('EXE exited')
            try:token=req('/api/session')['token'];return True
            except OSError:return False
        wait(ready);return p
    try:
        process=start();caps=req('/api/capabilities');assert caps['simulation'] and caps['version']==VERSION
        wait(lambda:all(d['valid_count']>=2 for d in req('/api/power/v1/state')['devices']))
        with op.open(base + '/api/power/v1/jupyter.zip', timeout=3) as download:
            with zipfile.ZipFile(io.BytesIO(download.read())) as kit:
                assert set(kit.namelist()) == {'power_monitor.py', 'PowerMonitor.ipynb', 'LICENSE'}
                for filename in kit.namelist():
                    parent = root if filename == 'LICENSE' else root / 'notebook'
                    assert kit.read(filename) == (parent / filename).read_bytes()
        with op.open(base + '/licenses.txt', timeout=3) as download:
            assert download.read() == b'\n\n'.join((root / n).read_bytes() for n in ('LICENSE','THIRD_PARTY_NOTICES.txt'))
        pm = connect(simulation=True)
        assert pm.fresh_sample and pm.version == VERSION
        sample = pm[pm.devices()[0]['name']].read_sample()
        assert sample['read_id'] > sample['baseline_read_count'] and sample['raw_w'] == sample['power_w']
        s=req('/api/power/v1/state');ids=s['visible_ids'];first=ids[0]
        assert caps['wavelength_nm'] and not caps['instrument_queries_only']
        assert s['devices'][0]['wavelength_nm']==1550
        intent('set_wavelength',dict(device_id=first,wavelength_id=s['devices'][0]['wavelength_id'],nm=1310))
        wait(lambda:req('/api/power/v1/state')['devices'][0]['wavelength_nm']==1310)
        assert s['settings']['compact'] and not s['logging']['enabled']
        assert s['logging']['interval_seconds'] == 2
        try:req('/api/power/v1/log/catalog')
        except urllib.error.HTTPError as error: assert error.code==403
        else:raise AssertionError('Unauthenticated history GET was accepted')
        intent('selection',{'visible_ids':[]});time.sleep(.06)
        counts=[d['read_count'] for d in req('/api/power/v1/state')['devices']];time.sleep(.12)
        assert counts==[d['read_count'] for d in req('/api/power/v1/state')['devices']]
        intent('preferences',{'settings':{'log_enabled':True},'visible_ids':[ids[1],first]})
        intent('edit_device',{'device_id':first,'name':'fixture','amplification':10})
        intent('settings',{'unit':'mW','update_interval_ms':5,'font_size':36,'dark':True})
        wait(lambda:next(d for d in req('/api/power/v1/state')['devices'] if d['id']==first)['max_w'] is not None)
        d=next(d for d in req('/api/power/v1/state')['devices'] if d['id']==first)
        assert abs(d['power_w']/d['raw_w']-10)<1e-10
        intent('reset_max',{'device_ids':[first]})
        added=intent('add_device',{'name':'extra','address':'USB0::0x1313::0x8072::SIM-EXTRA::INSTR','amplification':0,'show':False})
        extra=next(d['id'] for d in added['devices'] if d['name']=='extra');intent('remove_device',{'device_id':extra})
        wait(lambda:req('/api/power/v1/state')['logging']['committed']>=6)
        intent('settings',{'log_enabled':False})
        wait(lambda:not req('/api/power/v1/state')['logging']['pending'])
        now=int(time.time()*1000)
        time_range={'start':now-60000,'end':now+5000}
        assert {device['id'] for device in log_request('catalog')['devices']}=={ids[1],first}
        points=log_request('series',**time_range,channels=','.join([ids[1],first]))['series']
        assert all(any(points[device]) for device in [ids[1],first])
        rows=log_request('table',**time_range,channel=first)['rows']
        # The scheduler is monotonic while our CSV uses the Windows wall clock.
        # Separate clock resolutions can differ by up to a tick here.
        deltas=[right['ts_ms']-left['ts_ms'] for left,right in zip(rows,rows[1:])]
        assert deltas and all(delta>=1975 for delta in deltas), deltas
        csv=log_request('export.csv',**time_range,channel=first)
        assert csv.startswith(b'\xef\xbb\xbftime_utc8') and b'+08:00' in csv and b'fixture' in csv
        req('/api/shutdown',{});process.wait(timeout=10);assert process.returncode==0
        process=start();s=req('/api/power/v1/state')
        wait(lambda:req('/api/power/v1/state')['devices'][0]['wavelength_nm']==1550)
        assert s['visible_ids']==[ids[1],first] and s['settings']['unit']=='mW' and s['settings']['font_size']==36 and s['settings']['dark']
        assert not s['logging']['enabled'] and log_request('export.csv',**time_range,channel=first)==csv
        wait(lambda:next(d for d in req('/api/power/v1/state')['devices'] if d['id']==first)['valid_count']>=2)
        assert all(d['read_count']==0 for d in req('/api/power/v1/state')['devices'] if d['id'] not in [ids[1],first])
        req('/api/shutdown',{});process.wait(timeout=10);assert process.returncode==0
        report={'passed':True,'actual_exe':True,'simulation':True,'hidden_devices_not_queried':True,'hidden_on_start_not_queried':True,'order_name_gain_appearance_interval_persist_after_restart':True,'gain_conversion_correct':True,'peak_reset_and_device_add_remove':True,'sqlite_log_selected_only':True,'history_and_csv_survive_restart':True,'history_requires_session_token':True,'normal_shutdown':True,'hardware_calls':0,'production_profile_touched':False}
        report.update(jupyter_kit=True, fresh_sample=True, wavelength_readback=True, no_replay=True)
    finally:
        if process and process.poll() is None:
            req('/api/shutdown',{});process.wait(timeout=10)
evidence = root / 'evidence' / f'ui_{VERSION}'
evidence.mkdir(parents=True,exist_ok=True)
(evidence/'exe_smoke.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report))
