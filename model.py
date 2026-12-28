"""Power monitor state and a single, bounded instrument-I/O owner thread."""
import copy
import json
import math
import os
from pathlib import Path
import re
import secrets
import threading
import time
from collections import OrderedDict
from power_log import DEFAULT_DIRECTORY, INTERVALS, PowerLog, validate_directory

VERSION = '0.4.0'
SCHEMA = 'qchip.power.state.v1'
MIN_INTERVAL_MS = 1
MAX_DEVICES = 32
READING_HOLD_SECONDS = 5


def address_key(address):
    if not isinstance(address,str) or len(address)>240 or any(ord(c)<32 for c in address):
        raise ValueError('设备地址格式无效')
    parts=address.strip().split('::')
    if len(parts) not in (5,6) or parts[0]!='USB0' or parts[-1]!='INSTR' or not parts[3].strip():
        raise ValueError('请输入 USB0:: 开头、::INSTR 结尾的 USB 设备地址')
    try:
        vendor=int(parts[1],0);product=int(parts[2],0)
        interface=int(parts[4]) if len(parts)==6 else 0
        if not 0<=vendor<=65535 or not 0<=product<=65535 or not 0<=interface<=255:raise ValueError()
    except ValueError:
        raise ValueError('USB 厂商、型号或接口编号无效') from None
    return vendor,product,parts[3].strip(),interface


def number(value,low,high,label,integer=False):
    if type(value) not in (int,float) or not low<=value<=high or not math.isfinite(value) or (integer and value!=int(value)):
        raise ValueError(label+'超出允许范围')
    return int(value) if integer else float(value)


def validate_config(config, simulation_root=None):
    if not isinstance(config,dict) or set(config)!={'devices','visible_ids','settings'}:raise ValueError('本机配置格式无效')
    devices=config['devices'];visible=config['visible_ids'];settings=config['settings']
    if not isinstance(devices,list) or len(devices)>MAX_DEVICES:raise ValueError('最多连接32台设备')
    ids=set();addresses=set()
    for d in devices:
        if not isinstance(d,dict) or set(d)!={'id','name','address','amplification','connect'}:raise ValueError('设备配置无效')
        if not isinstance(d['id'],str) or not re.fullmatch(r'pm-[a-zA-Z0-9_-]{1,40}',d['id']) or d['id'] in ids:raise ValueError('设备标识重复')
        ids.add(d['id']);key=address_key(d['address'])
        if key in addresses:raise ValueError('这个设备地址已经添加')
        addresses.add(key)
        if not isinstance(d['name'],str) or not d['name'].strip() or len(d['name'])>48:raise ValueError('设备名称需为1–48个字符')
        d['name']=d['name'].strip();d['address']=d['address'].strip()
        d['amplification']=number(d['amplification'],-120,120,'补偿值')
        if type(d['connect']) is not bool:raise ValueError('连接状态无效')
    if not isinstance(visible,list) or any(not isinstance(x,str) or x not in ids for x in visible) or len(set(visible))!=len(visible):raise ValueError('显示设备列表无效')
    expected={'unit','update_interval_ms','font_size','font_family','dark','compact',
              'log_directory','log_enabled','log_interval_seconds'}
    if not isinstance(settings,dict) or set(settings)!=expected:raise ValueError('设置格式无效')
    if settings['unit'] not in ('dBm','mW','W','auto') or settings['font_family'] not in ('mono','system','arial'):raise ValueError('显示选项无效')
    settings['update_interval_ms']=number(settings['update_interval_ms'],MIN_INTERVAL_MS,5000,'休眠间隔',True)
    settings['font_size']=number(settings['font_size'],28,88,'数字字号',True)
    if type(settings['dark']) is not bool or type(settings['compact']) is not bool:raise ValueError('外观选项无效')
    if type(settings['log_enabled']) is not bool or type(settings['log_interval_seconds']) is not int or settings['log_interval_seconds'] not in INTERVALS:
        raise ValueError('日志设置无效')
    settings['log_directory'] = validate_directory(settings['log_directory'], simulation_root)
    return config


def defaults(simulation=False, simulation_root=None):
    devices = []
    if simulation:
        devices = [dict(id=f'pm-sim-{i}', name=f'模拟 PM {i}',
                        address=f'USB0::0x1313::0x8072::SIM-{i}::INSTR',
                        amplification=0, connect=True) for i in range(1, 11)]
    folder = str(Path(simulation_root).resolve() / 'log') if simulation_root is not None else DEFAULT_DIRECTORY
    return {'devices':devices,'visible_ids':[d['id'] for d in devices],
            'settings':{'unit':'dBm','update_interval_ms':MIN_INTERVAL_MS,'font_size':44,'font_family':'mono','dark':False,
                        'compact':True,'log_directory':folder,'log_enabled':False,'log_interval_seconds':2}}


def watts_from_reading(raw,unit):
    raw=float(raw)
    if not math.isfinite(raw) or abs(raw)>1e20:raise ValueError('超量程或无效读数')
    if unit=='DBM':
        try:raw=10**(raw/10)/1000
        except OverflowError:raise ValueError('超量程或无效读数') from None
    elif unit!='W':raise ValueError('设备返回了未知功率单位')
    if not math.isfinite(raw):raise ValueError('超量程或无效读数')
    return raw


class VisaDriver:
    def __init__(self,manager,address):
        self.instrument=None
        try:
            self.instrument=manager.open_resource(address,open_timeout=800)
            self.instrument.timeout=1500
            self.instrument.write_termination='\n';self.instrument.read_termination='\n'
            self.instrument.lock_excl(timeout=0)
            self.locked=True
            identity=self.instrument.query('*IDN?').strip()
            if 'PM100' not in identity.upper():raise ValueError('这个地址不是支持的 PM100 功率计')
            self.identity=identity
            self.sensor=self.instrument.query('SYST:SENS:IDN?').strip()
        except Exception:
            self.close();raise

    def read(self):
        unit=self.instrument.query('POW:UNIT?').strip().upper()
        value=self.instrument.query('READ?').strip()
        return watts_from_reading(value,unit),unit

    def wavelength(self):
        if not self.sensor or self.sensor.lower().startswith('no sensor'):
            raise ValueError('未检测到探头')
        return tuple(float(self.instrument.query('SENS:CORR:WAV?' + suffix))
                     for suffix in ('', ' MIN', ' MAX'))

    def set_wavelength(self, nm):
        self.instrument.write('SENS:CORR:WAV ' + f'{nm:.9f}'.rstrip('0').rstrip('.'))
        return float(self.instrument.query('SENS:CORR:WAV?'))

    def same_sensor(self):
        return self.instrument.query('SYST:SENS:IDN?').strip() == self.sensor

    def close(self):
        if self.instrument is not None:
            try:
                if getattr(self,'locked',False):self.instrument.unlock()
            finally:
                self.instrument.close();self.instrument=None


class FakeDriver:
    reads={}
    def __init__(self,manager,address):
        self.address=address;self.identity='THORLABS,PM100USB,SIMULATION,1';self.sensor='SIMULATED SENSOR'
        self.phase=sum(map(ord,address))%31
        self.nm = 1550.0
    def wavelength(self):return self.nm, 800., 1700.
    def set_wavelength(self,nm):
        self.nm=nm
        return nm
    def same_sensor(self):return True
    def read(self):
        self.reads[self.address]=self.reads.get(self.address,0)+1
        time.sleep(.004)
        return (1+.04*math.sin(time.monotonic()*1.5+self.phase))*10**(-5-(self.phase%3)), 'W'
    def close(self):pass


def wavelength_state():
    return dict(wavelength_nm=None, wavelength_min_nm=None, wavelength_max_nm=None,
                wavelength_busy=False, wavelength_error=None, wavelength_note=None,
                wavelength_id=secrets.token_hex(16))


def read_wavelength(handle):
    current, low, high = handle.wavelength()
    if not (0 < low <= current <= high < 1e9):
        raise ValueError('探头波长范围无效')
    return dict(wavelength_nm=current, wavelength_min_nm=low, wavelength_max_nm=high)


def runtime():
    return {'connected':False,'status':'disconnected','error':None,'reading_error':None,
            'stream_id':secrets.token_hex(16),'_sample':None, **wavelength_state(),
            'identity':'','sensor':'','power_w':None,'raw_w':None,'max_w':None,'last_read_at':None,
            'read_count':0,'valid_count':0,'invalid_count':0,'failure_count':0,'sample_ms':None,'source_unit':None,'_times':[]}


class Monitor:
    def __init__(self,directory,simulation=False,driver_factory=None):
        self.directory=Path(directory);self.config_path=self.directory/'settings.json'
        self.simulation_root = self.directory if simulation else None
        self.config = defaults(simulation, self.simulation_root)
        if self.config_path.exists():
            saved = json.loads(self.config_path.read_text(encoding='utf-8'))
            if isinstance(saved, dict) and isinstance(saved.get('settings'), dict):
                saved['settings'] = {**self.config['settings'], **saved['settings']}
            self.config = validate_config(saved, self.simulation_root)
        log = self.config['settings']
        self.log = PowerLog(log['log_directory'], log['log_enabled'], log['log_interval_seconds'], self.simulation_root)
        self.lock=threading.RLock();self.stop=threading.Event();self.wake=threading.Event()
        self.sample_ready = threading.Condition(self.lock)
        self.simulation=simulation;self.driver_factory=driver_factory or (FakeDriver if simulation else VisaDriver)
        self.states={d['id']:runtime() for d in self.config['devices']}
        self.pending=set(d['id'] for d in self.config['devices'] if d['connect'])
        self.wavelength_jobs = OrderedDict()
        for key in self.pending:self.states[key]['status']='connecting'
        self.receipts=OrderedDict();self.revision=1;self.manager=None;self.handles={};self.worker=None
        if not self.config_path.exists():self.persist(self.config)

    def persist(self,config):
        self.directory.mkdir(parents=True,exist_ok=True)
        temp=self.config_path.with_name('settings.'+secrets.token_hex(8)+'.tmp')
        try:
            with temp.open('x',encoding='utf-8') as f:
                json.dump(config,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            temp.replace(self.config_path)
        finally:
            if temp.exists():temp.unlink()

    def snapshot(self):
        with self.lock:
            devices=[];now=time.time();monotonic_now=time.monotonic()
            for config in self.config['devices']:
                state=self.states[config['id']];d={**config,**{k:v for k,v in state.items() if not k.startswith('_')}}
                times=state['_times'];d['observed_hz']=(len(times)-1)/(times[-1]-times[0]) if len(times)>1 and times[-1]>times[0] else None
                d['selected']=d['id'] in self.config['visible_ids']
                d['age_seconds'] = monotonic_now - times[-1] if times else None
                if state['connected'] and times and d['age_seconds'] > READING_HOLD_SECONDS:
                    d.update(power_w=None, raw_w=None)
                devices.append(d)
            return copy.deepcopy({'schema':SCHEMA,'version':VERSION,'simulation':self.simulation,'revision':self.revision,'server_time':now,
                                  'devices':devices,'visible_ids':self.config['visible_ids'],'settings':self.config['settings'],
                                  'logging': self.log.snapshot(),
                                  'sampling':{'minimum_interval_ms':MIN_INTERVAL_MS,'io_workers':1,'interval_semantics':'sleep_after_each_device_read','max_devices':MAX_DEVICES}})

    def next_sample(self, key, stream_id, timeout):
        """Wait for a successful transaction *started* after this call, without scheduling I/O."""
        deadline = time.monotonic() + timeout
        with self.sample_ready:
            baseline = None
            while True:
                state = self.states.get(key)
                if self.stop.is_set():
                    raise RuntimeError('Power Monitor 正在退出')
                if not state or key not in self.config['visible_ids']:
                    raise RuntimeError('设备已隐藏或移除，请检查总览')
                if not state['connected'] or state['status'] != 'connected' or key in self.pending:
                    raise RuntimeError('功率计连接已中断，请检查连接状态')
                if stream_id != state['stream_id']:
                    raise RuntimeError('采样已中断或服务已重启，请重新获取功率计对象')
                # The owner increments read_count under this same lock *before*
                # starting the VISA transaction. An in-flight read is included.
                if baseline is None:
                    baseline = state['read_count']
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('等待新的有效功率读数超时')
                sample = state['_sample']
                if sample is not None and sample['read_id'] > baseline:
                    return dict(sample, baseline_read_count=baseline, simulation=self.simulation)
                self.sample_ready.wait(remaining)

    def intent(self,body):
        if not isinstance(body,dict) or set(body)!={'id','action','params'}:raise ValueError('请求格式无效')
        request_id=body['id'];action=body['action'];p=body['params']
        if not isinstance(request_id,str) or not 1<=len(request_id)<=80 or not isinstance(p,dict):raise ValueError('请求格式无效')
        with self.lock:
            fingerprint=json.dumps([action,p],sort_keys=True)
            if request_id in self.receipts:
                if self.receipts[request_id]!=fingerprint:raise ValueError('重复请求标识对应了不同内容')
                return self.snapshot()
            new=copy.deepcopy(self.config);changed=None;reset=[]
            if action in ('read_wavelength', 'set_wavelength'):
                self._queue_wavelength(action, p)
                self._receipt(request_id, fingerprint)
                return self.snapshot()
            if action=='add_device' and set(p)=={'name','address','amplification','show'}:
                if type(p['show']) is not bool:raise ValueError('显示选项无效')
                changed='pm-'+secrets.token_hex(6)
                new['devices'].append(dict(id=changed,name=p['name'],address=p['address'],amplification=p['amplification'],connect=True))
                if p['show']:new['visible_ids'].append(changed)
            elif action in ('edit_device','connection','remove_device'):
                key=p.get('device_id');d=next((d for d in new['devices'] if d['id']==key),None)
                if d is None:raise ValueError('设备不存在')
                if action=='edit_device' and set(p)=={'device_id','name','amplification'}:
                    if d['amplification']!=p['amplification']:reset=[key]
                    d.update(name=p['name'],amplification=p['amplification'])
                elif action=='connection' and set(p)=={'device_id','connected'} and type(p['connected']) is bool:
                    d['connect']=p['connected'];changed=key
                elif action=='remove_device' and set(p)=={'device_id'}:
                    new['devices']=[x for x in new['devices'] if x['id']!=key]
                    new['visible_ids']=[x for x in new['visible_ids'] if x!=key];changed=key
                else:raise ValueError('设备操作格式无效')
            elif action=='selection' and set(p)=={'visible_ids'}:new['visible_ids']=p['visible_ids']
            elif action=='settings' and set(p)<=set(new['settings']) and p:new['settings'].update(p)
            elif action == 'preferences' and set(p) <= {'settings', 'visible_ids'} and p:
                updates = p.get('settings', {})
                if not isinstance(updates, dict) or not set(updates) <= set(new['settings']):
                    raise ValueError('设置格式无效')
                new['settings'].update(updates)
                if 'visible_ids' in p:
                    new['visible_ids'] = p['visible_ids']
            elif action=='reset_max' and set(p)=={'device_ids'}:
                known=[d['id'] for d in new['devices']]
                if not isinstance(p['device_ids'],list) or any(x not in known for x in p['device_ids']):raise ValueError('设备不存在')
                reset=p['device_ids']
            else:raise ValueError('不支持的操作')
            validate_config(new, self.simulation_root)
            if new!=self.config:self.persist(new)
            interrupted = set(self.config['visible_ids']) ^ set(new['visible_ids'])
            if changed:
                interrupted.add(changed)
            self.config=new
            log = new['settings']
            self.log.configure(log['log_directory'], log['log_enabled'], log['log_interval_seconds'])
            for d in new['devices']:
                if d['id'] not in self.states:
                    self.states[d['id']] = runtime()
            for key in interrupted:
                if key in self.states:
                    self.states[key].update(stream_id=secrets.token_hex(16), _sample=None)
            if interrupted:
                self.sample_ready.notify_all()
            for key in reset:
                self.states[key]['max_w']=None
                raw=self.states[key]['raw_w'];d=next(d for d in new['devices'] if d['id']==key)
                if raw is not None:self.states[key]['power_w']=raw*10**(d['amplification']/10)
            if changed:
                self.wavelength_jobs.pop(changed, None)
                self.pending.add(changed)
                if changed in self.states:self.states[changed].update(status='connecting' if any(d['id']==changed and d['connect'] for d in new['devices']) else 'disconnecting',error=None)
            self._receipt(request_id, fingerprint)
            return self.snapshot()

    def _receipt(self, request_id, fingerprint):
        self.revision+=1;self.receipts[request_id]=fingerprint
        while len(self.receipts)>128:self.receipts.popitem(last=False)
        self.wake.set()

    def _queue_wavelength(self, action, params):
        setting = action == 'set_wavelength'
        fields = {'device_id', 'wavelength_id'}
        if setting:
            fields.add('nm')
        if set(params) != fields or not isinstance(params['device_id'], str):
            raise ValueError('波长请求格式无效')
        key = params['device_id']
        state = self.states.get(key)
        if (self.stop.is_set() or key in self.pending or not state or
                state['status'] != 'connected' or state['wavelength_busy'] or
                state['wavelength_id'] != params['wavelength_id']):
            raise ValueError('设备状态已变化，请重新读取波长')
        target = None
        if setting:
            if state['wavelength_nm'] is None:
                raise ValueError('请先读取探头波长范围')
            target = number(params['nm'], state['wavelength_min_nm'], state['wavelength_max_nm'], '波长')
        # Consume the readback ID even on failure. Never replay a previous write.
        state.update(wavelength_busy=True, wavelength_error=None, wavelength_note=None,
                     wavelength_id=secrets.token_hex(16))
        self.wavelength_jobs[key] = target, time.monotonic() + 10

    def _wavelength_job(self, key, target, deadline):
        handle = self.handles[key]
        result = dict(wavelength_busy=False)
        attempted = False
        try:
            if not handle.same_sensor():
                raise ValueError('探头已变化，请重新连接')
            result.update(read_wavelength(handle))
            actual = result['wavelength_nm']
            with self.lock:
                state = self.states[key]
                if self.stop.is_set() or key in self.pending:
                    return
                if target is not None and target != actual:
                    if time.monotonic() > deadline:
                        result['wavelength_error'] = '操作已过期，未写入'
                    elif any(state[name] != result[name] for name in ('wavelength_nm','wavelength_min_nm','wavelength_max_nm')):
                        result['wavelength_error'] = '波长或范围已变化，未写入，请核对后再应用'
                    else:
                        attempted = True
            if attempted:
                actual = handle.set_wavelength(target)
                if not result['wavelength_min_nm'] <= actual <= result['wavelength_max_nm']:
                    raise ValueError('读回值无效')
                result['wavelength_nm'] = actual
                if not math.isclose(actual, target, rel_tol=0, abs_tol=1e-6):
                    result['wavelength_error'] = f'请求 {target} nm，实际读回 {actual} nm，请核对'
            if not result.get('wavelength_error'):
                result['wavelength_note'] = '已读回确认' if target is not None else '已刷新'
        except Exception as error:
            result.update(wavelength_state())
            result['wavelength_error'] = ('写入结果未确认，请核对仪器' if attempted else '无法读取波长，请检查探头并重连')
            if attempted or not isinstance(error, ValueError):
                self._close(key)
                result.update(connected=False, status='error', error=self._error(error))
        with self.sample_ready:
            state = self.states[key]
            if attempted or (result.get('wavelength_nm') is not None and state['wavelength_nm'] != result['wavelength_nm']):
                # Never mix display peaks or pending notebook samples across corrections.
                state.update(raw_w=None, power_w=None, max_w=None, last_read_at=None,
                             _sample=None, _times=[], stream_id=secrets.token_hex(16))
            state.update(result)
            self.revision += 1
            self.sample_ready.notify_all()

    def _close(self,key):
        handle=self.handles.pop(key,None)
        if handle is not None:
            try:handle.close()
            except Exception:pass

    def _connect(self,key):
        self._close(key)
        with self.lock:
            d=next((copy.deepcopy(d) for d in self.config['devices'] if d['id']==key),None)
            if key in self.states:
                self.states[key].update(wavelength_state())
        if not d or not d['connect']:
            with self.lock:
                if not d:self.states.pop(key,None)
                elif key in self.states:self.states[key].update(connected=False,status='disconnected',error=None)
                self.revision+=1
            return
        try:
            if not self.simulation and self.manager is None:
                import pyvisa
                self.manager=pyvisa.ResourceManager()
            handle=self.driver_factory(self.manager,d['address']);self.handles[key]=handle
            try:
                wavelength = read_wavelength(handle)
            except ValueError:
                wavelength = dict(wavelength_error='无法读取波长，请检查探头')
            with self.lock:
                self.states[key].update(connected=True,status='connected',error=None,reading_error=None,identity=handle.identity,sensor=handle.sensor,**wavelength)
                self.revision+=1
        except Exception as e:
            self._close(key)
            with self.lock:
                self.states[key].update(connected=False,status='error',error=self._error(e));self.revision+=1

    @staticmethod
    def _error(error):
        text=str(error)
        if 'LOCK' in text.upper():return '设备被其他程序占用，请释放后重连'
        if 'TMO' in text.upper() or 'TIMEOUT' in text.upper():return '设备读取超时，已停止查询，请检查后重连'
        return text[:220] or type(error).__name__

    def run(self):
        cursor=0
        try:
            while not self.stop.is_set():
                with self.lock:
                    pending=next((d['id'] for d in self.config['devices'] if d['id'] in self.pending),next(iter(self.pending),None))
                    if pending:self.pending.discard(pending)
                if pending:self._connect(pending);continue
                with self.lock:
                    job = self.wavelength_jobs.popitem(last=False) if self.wavelength_jobs else None
                if job:
                    self._wavelength_job(job[0], *job[1])
                    continue
                with self.lock:
                    selected=[key for key in self.config['visible_ids'] if key in self.handles]
                    if selected:
                        key=selected[cursor%len(selected)];cursor+=1
                        # Final selection check occurs on this sole I/O owner.
                        active=key in self.config['visible_ids'] and self.states[key]['connected']
                    else:active=False
                if not active:self.wake.wait(.25);self.wake.clear();continue
                with self.lock:
                    state = self.states[key]
                    if key not in self.config['visible_ids'] or key in self.pending:
                        continue
                    state['read_count'] += 1
                    read_id, stream_id = state['read_count'], state['stream_id']
                started=time.monotonic()
                started_at = time.time()
                try:
                    raw,unit=self.handles[key].read()
                    observed_at = time.time()
                    observed_mono = time.monotonic()
                    elapsed = (observed_mono-started)*1000
                    with self.lock:
                        state=self.states[key]
                        if key in self.config['visible_ids'] and state['stream_id'] == stream_id:
                            config=next((d for d in self.config['devices'] if d['id']==key),None)
                            if config:
                                power=raw*10**(config['amplification']/10)
                                if not math.isfinite(power):raise ValueError('补偿后的功率超出范围')
                                state.update(raw_w=raw,power_w=power,max_w=power if state['max_w'] is None else max(state['max_w'],power),
                                             last_read_at=observed_at,sample_ms=elapsed,source_unit=unit,reading_error=None)
                                state['valid_count']+=1
                                # Keep one complete sample. Editing the GUI gain or
                                # a later failed query must not change this record.
                                state['_sample'] = dict(id=key, name=config['name'], stream_id=stream_id,
                                    read_id=read_id, valid_count=state['valid_count'], source_unit=unit,
                                    read_started_at=started_at, last_read_at=observed_at,
                                    raw_w=raw, power_w=power, amplification=config['amplification'])
                                self.sample_ready.notify_all()
                                state['_times'].append(observed_mono);state['_times']=state['_times'][-30:]
                                self.log.accept(config, int(observed_at * 1000), observed_mono, power, raw, unit)
                                self.revision+=1
                except ValueError as e:
                    with self.lock:
                        # Keep the last valid sample and its original timestamp.
                        # Only the snapshot's current reading expires after five seconds.
                        self.states[key]['reading_error']=str(e)
                        self.states[key]['invalid_count']+=1;self.revision+=1
                except Exception as e:
                    self._close(key)
                    with self.lock:
                        self.wavelength_jobs.pop(key, None)
                        self.states[key].update(wavelength_state())
                        self.states[key].update(connected=False,status='error',error=self._error(e));self.states[key]['failure_count']+=1;self.revision+=1
                        self.sample_ready.notify_all()
                finally:
                    with self.lock:
                        if key in self.states:self.states[key]['sample_ms']=(time.monotonic()-started)*1000
                with self.lock:interval=self.config['settings']['update_interval_ms']/1000
                self.stop.wait(interval)
        finally:
            for key in list(self.handles):self._close(key)
            if self.manager is not None:self.manager.close()

    def start(self):
        self.log.start()
        self.worker=threading.Thread(target=self.run,name='Power VISA owner',daemon=True);self.worker.start()

    def shutdown(self):
        with self.sample_ready:
            self.stop.set();self.wake.set()
            self.sample_ready.notify_all()
        if self.worker:self.worker.join(timeout=8)
        self.log.shutdown()
        if self.worker and self.worker.is_alive():raise RuntimeError('功率计通信尚未正常结束')
