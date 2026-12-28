import React,{useEffect,useRef,useState} from 'react';
import {Activity,Settings,SlidersHorizontal,RotateCcw,X,Plus,PlugZap,Trash2,Check,Monitor,Palette,Timer,Eye,Info,FileText,LayoutGrid} from 'lucide-react';
import './styles.css';
import mascotAnimated from './assets/power-monitor-animated.svg';
import mascotIcon from './assets/power-monitor-app-icon.svg';
import {formatPower as power} from './power-format.mjs';
import {UnitSwitch} from './UnitSwitch.jsx';
import {DisplaySettings} from './DisplaySettings.jsx';
import {PowerHistory} from './PowerHistory.jsx';
import {PowerUpdate} from './PowerUpdate.jsx';

const clock=t=>t?new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false}):'—';
const gain=n=>`${n>0?'+':''}${n} dB`;
function Toggle({label,checked,onChange,id}){return <button type="button" id={id} className="switch" role="switch" aria-label={label} aria-checked={checked} onClick={()=>onChange(!checked)}><span/></button>;}
function Dialog({title,icon:Icon,close,children,wide=false,locked=false}){
  const ref=useRef(null);useEffect(()=>{ref.current.showModal();return()=>ref.current?.close();},[]);
  return <dialog className={`dialog ${wide?'wide':''}`} ref={ref} onClose={close} onCancel={e=>{e.preventDefault();close();}} aria-label={title}><div className="dialog-heading"><h2><Icon size={20}/>{title}</h2><button className="icon-button" aria-label="关闭" disabled={locked} onClick={close}><X size={18}/></button></div>{children}</dialog>;
}
function WavelengthEditor({device:d,send,busy}){
  const [draft,setDraft]=useState('');
  const [failed,setFailed]=useState(false);
  const {wavelength_nm:current,wavelength_min_nm:min,wavelength_max_nm:max}=d;
  const locked=busy||d.wavelength_busy;
  const outside=draft!==''&&!(Number(draft)>=min&&Number(draft)<=max);
  const request=async write=>{
    setFailed(false);
    const params={device_id:d.id,wavelength_id:d.wavelength_id};
    if(write)params.nm=Number(draft);
    const ok=await send(write?'set_wavelength':'read_wavelength',params);
    if(ok)setDraft('');
    else setFailed(true);
  };
  const error=failed?'请求未确认，请刷新波长后核对':outside?'超出探头范围':d.wavelength_error;
  return <div className="wavelength-editor">
    <div className="wavelength-info">
      <div>采集波长 <strong>{current==null?'—':current+' nm'}</strong>
        <button type="button" className="icon-button" aria-label={`刷新 ${d.name} 波长`} title="从仪器重新读取" disabled={locked} onClick={()=>request(false)}><RotateCcw size={14}/></button>
      </div>
      <small role="status" className={error?'failed':''}>{d.wavelength_busy?'正在读回波长…':
        error||[min!=null&&`${min}–${max} nm`,draft?'应用后立即写入仪器':d.wavelength_note].filter(Boolean).join(' · ')}</small>
    </div>
    <div className="input-unit">
      <input type="number" step="any" min={min??undefined} max={max??undefined} value={draft}
        aria-label={`${d.name} 目标波长`} placeholder={String(current??'—')} disabled={locked||current==null}
        onChange={e=>{setDraft(e.target.value);setFailed(false);}}/><span>nm</span>
    </div>
    <button className="button secondary" type="button" title="写入此功率计并重新统计峰值"
      disabled={locked||current==null||!draft||outside||Number(draft)===current} onClick={()=>request(true)}>应用</button>
  </div>;
}
function DeviceEditor({device:d,send,busy}){
  const [name,setName]=useState(d.name),[amp,setAmp]=useState(String(d.amplification));
  useEffect(()=>{setName(d.name);setAmp(String(d.amplification));},[d.name,d.amplification]);
  const working=['connecting','disconnecting'].includes(d.status);
  return <article className="device-editor" aria-label={`${d.name} 设备设置`}>
    <form className="device-edit-fields" onSubmit={async e=>{e.preventDefault();await send('edit_device',{device_id:d.id,name,amplification:Number(amp)},Number(amp)!==d.amplification?'补偿已更新，峰值重新统计':'设备信息已保存');}}>
      <input value={name} onChange={e=>setName(e.target.value)} maxLength={48} required aria-label={`${d.name} 名称`}/>
      <div className="input-unit" title="Amplification · 软件补偿"><input type="number" step="any" min="-120" max="120" value={amp} onChange={e=>setAmp(e.target.value)} required aria-label={`${d.name} amplification`}/><span>dB</span></div>
      <button className="button secondary" disabled={busy||!name.trim()||amp===''} type="submit">保存</button>
    </form>
    {d.status==='connected'&&<WavelengthEditor key={d.wavelength_id} device={d} send={send} busy={busy}/>}
    {d.error&&<p className="inline-error" role="status">{d.error}</p>}
    {!d.connected&&d.wavelength_error&&<p className="inline-error" role="status">{d.wavelength_error}</p>}
    <div className="device-meta"><span className={`status ${d.connected?'online':d.status==='error'?'failed':''}`}><i/>{d.connected?'已连接':d.status==='connecting'?'连接中…':d.status==='disconnecting'?'断开中…':d.status==='error'?'连接失败':'未连接'}</span><div className="resource-address" title={[d.address,d.identity,d.sensor].filter(Boolean).join(' / ')}>{d.address}</div><button className="icon-button" title={d.connected?'断开设备':'连接设备'} aria-label={`${d.connected?'断开':'连接'} ${d.name}`} disabled={busy||working} onClick={()=>send('connection',{device_id:d.id,connected:!d.connected},d.connected?'正在断开':'正在连接')}><PlugZap size={15}/></button><button className="icon-button danger" title="移除设备" disabled={busy} aria-label={`移除 ${d.name}`} onClick={()=>send('remove_device',{device_id:d.id},'设备已移除')}><Trash2 size={15}/></button></div>
  </article>;
}
function SettingsDialog({state,send,close,busy:saving,initialTab,transport}){
  const [installing,setInstalling]=useState(false);
  const busy=saving||installing;
  const [tab,setTab]=useState(initialTab);
  const baseline=useRef({...state.settings});
  const [validation,setValidation]=useState('');
  const [name,setName]=useState(''),[address,setAddress]=useState(''),[amp,setAmp]=useState('0');
  const [appearance,setAppearance]=useState({...state.settings});
  const [interval,setInterval]=useState(String(state.settings.update_interval_ms));
  const [log,setLog]=useState({log_enabled:state.settings.log_enabled,log_directory:state.settings.log_directory,log_interval_seconds:state.settings.log_interval_seconds});
  const [display,setDisplay]=useState(null);
  const present=new Set(state.devices.map(d=>d.id));
  const ids=display ? [...display.ids.filter(id=>present.has(id)),...state.visible_ids.filter(id=>!display.initial.has(id)&&!display.ids.includes(id))] : state.visible_ids;
  const setIds=next=>setDisplay(previous=>({initial:previous?.initial??present,ids:next}));
  const tabs=[['devices','设备',PlugZap],['display','显示与排序',SlidersHorizontal],['appearance','外观',Palette],['sampling','采样',Timer],['log','日志',FileText],['about','关于',Info]];
  const durations=state.devices.filter(d=>d.selected&&d.sample_ms!=null);
  const dismiss=()=>{if(!busy)close();};
  const font=Number(appearance.font_size),sleep=Number(interval);
  const draft={font_family:appearance.font_family,font_size:font,dark:appearance.dark,compact:appearance.compact,update_interval_ms:sleep,...log,log_directory:log.log_directory.trim()};
  const changes=Object.fromEntries(Object.entries(draft).filter(([k,v])=>v!==baseline.current[k]));
  const edits={};
  if(Object.keys(changes).length)edits.settings=changes;
  if(display&&(ids.length!==state.visible_ids.length||ids.some((id,i)=>id!==state.visible_ids[i])))edits.visible_ids=ids;
  const unsaved=Object.keys(edits).length>0;
  const finish=async e=>{
    e?.preventDefault();if(busy)return;
    if(appearance.font_size===''||!Number.isInteger(font)||font<28||font>88){setTab('appearance');setValidation('数字字号请输入28–88之间的整数');return;}
    if(interval===''||!Number.isInteger(sleep)||sleep<state.sampling.minimum_interval_ms||sleep>5000){setTab('sampling');setValidation(`休眠间隔请输入${state.sampling.minimum_interval_ms}–5000之间的整数`);return;}
    if(!log.log_directory.trim()){setTab('log');setValidation('请输入日志保存目录');return;}
    if(!unsaved||await send('preferences',edits,'设置已保存'))close();
  };
  return <Dialog title="设置" icon={Settings} close={dismiss} locked={installing} wide><div className="settings-body"><nav className="settings-tabs" aria-label="设置类别">{tabs.map(([id,label,Icon])=><button key={id} disabled={installing} className={tab===id?'active':''} onClick={()=>{setTab(id);setValidation('');}} aria-current={tab===id?'page':undefined}><Icon size={17}/>{label}</button>)}</nav><div className="settings-content">
    {tab==='devices'&&<><div className="section-heading"><h3>连接设备</h3><span>{state.devices.filter(d=>d.connected).length} / {state.devices.length} 已连接</span></div><div className="device-editors">{state.devices.map(d=><DeviceEditor key={d.id} device={d} send={send} busy={busy}/>)}</div>
      <form className="add-device" onSubmit={async e=>{e.preventDefault();const ok=await send('add_device',{name,address,amplification:Number(amp),show:true},'设备已添加，正在连接');if(ok){setName('');setAddress('');setAmp('0');}}}><h3><Plus size={17}/>新增设备</h3><label>USB 地址<input placeholder="USB0::0x1313::0x8072::…::INSTR" value={address} onChange={e=>setAddress(e.target.value)} required maxLength={240} spellCheck="false"/></label><div className="add-device-fields"><label>名称<input value={name} onChange={e=>setName(e.target.value)} required maxLength={48}/></label><label>Amplification<div className="input-unit"><input type="number" step="any" min="-120" max="120" value={amp} onChange={e=>setAmp(e.target.value)} required/><span>dB</span></div></label></div><button className="button primary" disabled={busy} type="submit"><Plus size={16}/>连接并显示</button></form>
    </>}
    {tab==='display'&&<DisplaySettings devices={state.devices} ids={ids} setIds={setIds} busy={busy}/>}
    {tab==='appearance'&&<form className="preference-form" onSubmit={finish}><h3>外观</h3><label>数字字体<select value={appearance.font_family} onChange={e=>setAppearance(a=>({...a,font_family:e.target.value}))}><option value="mono">等宽数字 · Consolas</option><option value="system">系统字体</option><option value="arial">Arial</option></select></label><label>数字字号<div className="input-unit small-input"><input type="number" min="28" max="88" value={appearance.font_size} onChange={e=>setAppearance(a=>({...a,font_size:e.target.value}))} required/><span>px</span></div></label><div className="switch-row"><label htmlFor="dark-theme">深色外观</label><Toggle id="dark-theme" label="深色外观" checked={appearance.dark} onChange={v=>setAppearance(a=>({...a,dark:v}))}/></div><div className="switch-row"><label htmlFor="compact-layout">紧凑布局</label><Toggle id="compact-layout" label="紧凑布局" checked={appearance.compact} onChange={v=>setAppearance(a=>({...a,compact:v}))}/></div><div className="type-preview" style={{fontFamily:appearance.font_family==='mono'?'Consolas,monospace':appearance.font_family==='arial'?'Arial,sans-serif':'system-ui'}}>-12.345 <small>dBm</small></div></form>}
    {tab==='sampling'&&<form className="preference-form" onSubmit={finish}><h3>采样</h3><label>读取完成后休眠<div className="input-unit small-input"><input type="number" min={state.sampling.minimum_interval_ms} max="5000" step="1" value={interval} onChange={e=>setInterval(e.target.value)} required aria-label="update interval"/><span>ms</span></div></label><p className="field-note">每台显示设备读取完后等待。最小 {state.sampling.minimum_interval_ms} ms；隐藏设备不查询功率。</p><div className="timing-table"><h4>实际读取耗时</h4>{durations.length?durations.map(d=><div key={d.id}><span>{d.name}</span><span>{d.sample_ms.toFixed(1)} ms</span></div>):<p>开始采样后显示</p>}</div></form>}
    {tab==='log'&&<form className="preference-form log-preferences" onSubmit={finish}>
      <h3>日志</h3>
      <div className="switch-row"><label htmlFor="log-enabled">启用本地日志</label><Toggle id="log-enabled" label="启用本地日志" checked={log.log_enabled} onChange={log_enabled=>setLog(v=>({...v,log_enabled}))}/></div>
      <label>保存目录<input value={log.log_directory} onChange={e=>setLog(v=>({...v,log_directory:e.target.value}))} maxLength={1024} required spellCheck={false}/></label>
      <label>每台功率计的记录间隔<select value={log.log_interval_seconds} onChange={e=>setLog(v=>({...v,log_interval_seconds:Number(e.target.value)}))}>
        <option value="1">1 秒</option><option value="2">2 秒</option><option value="5">5 秒</option><option value="0">跟随采样</option>
      </select></label>
      <p className="field-note">SQLite · 只保存总览中显示设备的有效读数。</p>
      {state.logging?.error&&<p className="inline-error" role="status">{state.logging.error}</p>}
    </form>}
    <section className="about-content" hidden={tab!=='about'}>
      <h3>Qchip Power Monitor</h3>
      {typeof transport.update==='function' && <PowerUpdate transport={transport} version={state.version} busy={busy}
        unsaved={unsaved} onInstalling={setInstalling}/>}
      {transport.notebookUrl && <div className="update-row power-update">
        <div className="update-version">
          <strong>Python / Jupyter</strong>
          <span>与总览共享采样，默认读取原始功率（W）</span>
        </div>
        <a className="button secondary notebook-download" href={transport.notebookUrl} download>下载接口与示例</a>
      </div>}
      <p>实验室里负责盯光、不负责背锅的那位。把多台光功率计放在同一张工作台上，补偿、换单位、记峰值、排队站好，让你少切几个窗口，多留一点注意力给实验。</p>
      <p>MAX 只是峰值，不是光子的绩效考核。信号贴着零晃悠时，也请先看看光路——软件会认真读数，但还没学会凭空造光。</p>
      <div className="about-signature">
        <p>vibe-coded by <strong>youchang</strong> &amp; <strong>GPT-6.1 Sol</strong></p>
        <a href="mailto:youchang@pku.edu.cn">youchang@pku.edu.cn</a>
        {transport.licenseUrl && <> · <a href={transport.licenseUrl} download>开源许可</a></>}
      </div>
    </section>
    {validation&&<p className="inline-error" role="alert">{validation}</p>}
  </div></div><div className="dialog-footer"><button className="button secondary" disabled={busy} onClick={dismiss}>取消</button><button className="button primary" disabled={busy} onClick={finish}>完成</button></div></Dialog>;
}
function PowerCard({device:d,unit,reset,offline}){
  const [value,suffix]=power(d.power_w,unit),[peak,peakUnit]=power(d.max_w,unit);
  const stale=offline||!d.connected;
  const waitingForReading=!stale&&d.power_w==null;
  const failed=d.status==='error';
  const status=offline?'连接中断':failed?'连接失败':!d.connected?(d.status==='connecting'?'正在连接':d.power_w!=null?'最后读数':'未连接'):waitingForReading?'已连接':'实时功率';
  const statusStyle=!stale?'online':failed?'failed':'';
  return <article className={`power-card ${stale?'stale':''}`} aria-label={d.name}
    style={{'--readout-chars':Math.max(6.5,0.62*(value.length+peak.length/2))}}>
    <div className="card-top"><h2 title={d.name}>{d.name}</h2><div className="card-actions">
      <span className="gain-badge" title="软件补偿">{gain(d.amplification)}</span>
      {(stale||waitingForReading)&&<span className={`compact-status status ${statusStyle}`} title={d.error||status} aria-label={d.error||status}><i/>{status}</span>}
      <button className="icon-button card-reset" aria-label={`重置 ${d.name} 峰值`} title="重置此设备峰值" onClick={reset}><RotateCcw size={15}/></button>
    </div></div>
    <div className="power-readout"><strong>{value}</strong><span>{suffix}</span></div>
    <div className="reading-state"><span className={`status ${statusStyle}`}><i/>{status}</span>{d.power_w!=null&&d.last_read_at&&<time>{clock(d.last_read_at)}</time>}</div>
    <div className="peak-row"><span className="peak-label">MAX</span><strong>{peak}<small>{peakUnit}</small></strong></div>
    {d.error&&<p className="card-error">{d.error}</p>}
  </article>;
}
export function PowerPanel({transport,hostLabel='实验室本机',embedded=false}){
  const [state,setState]=useState(null),[error,setError]=useState(''),[modal,setModal]=useState(null),[busy,setBusy]=useState(false),[toast,setToast]=useState(null);
  const [page,setPage]=useState('overview');
  const timer=useRef(null);
  const accept=next=>setState(old=>!old||next.revision>=old.revision?next:old);
  useEffect(()=>{let disposed=false,stop;transport.initialize().then(s=>{if(disposed)return;accept(s);stop=transport.subscribe(s=>{accept(s);setError('');},()=>setError('本地连接中断，保留最后读数。'));}).catch(e=>setError(e.message));return()=>{disposed=true;stop?.();clearTimeout(timer.current);};},[transport]);
  const send=async(action,params,message)=>{setBusy(true);try{accept(await transport.intent(action,params));if(message){setToast({message,failed:false});clearTimeout(timer.current);timer.current=setTimeout(()=>setToast(null),2600);}return true;}catch(e){setToast({message:e.message,failed:true});clearTimeout(timer.current);timer.current=setTimeout(()=>setToast(null),5000);return false;}finally{setBusy(false);}};
  const settings=state?.settings;
  const shown=state?.visible_ids.map(id=>state.devices.find(d=>d.id===id)).filter(Boolean)??[];
  const latest=shown.reduce((stamp,d)=>Math.max(stamp,d.last_read_at||0),0);
  const fresh=!error&&shown.some(d=>d.connected&&d.power_w!=null);
  const logging=state?.logging;
  const logStatus=logging?.error?'日志异常':logging?.active?'日志已开启':logging?.enabled?'日志启动中':'日志已关闭';
  return <div className={`qchip-power ${settings?.dark?'dark':''} ${(settings?.compact??true)?'compact':''}`} style={{'--readout-size':`${settings?.font_size??44}px`,'--number-font':settings?.font_family==='system'?"'Segoe UI','Microsoft YaHei UI',sans-serif":settings?.font_family==='arial'?'Arial,sans-serif':"Consolas,'Cascadia Mono',monospace"}}>
    {!embedded&&<header className="app-header"><div className="brand"><span className="brand-mark mascot-mark"><img src={mascotIcon} alt=""/></span><strong>Qchip</strong><span className="brand-rule" aria-hidden="true"/><span className="brand-product">Power Monitor</span></div><div className="host"><Monitor size={14}/>{state?.simulation?'模拟设备':hostLabel}</div></header>}
    <main><div className="page-heading"><div className="heading-copy"><h1>光强，尽在掌握。</h1><div className="connection-summary"><i/>{state?`${state.devices.filter(d=>d.connected).length} / ${state.devices.length} 台已连接`:'正在读取设备状态…'}</div></div><img className="heading-mascot" src={mascotAnimated} alt="PM 小人，o_&lt; 表情" width="420" height="340"/></div>
      <div className="page-nav">
        <nav aria-label="主页面">
          <button type="button" aria-current={page==='overview'?'page':undefined} onClick={()=>setPage('overview')}><LayoutGrid size={16}/>总览</button>
          <button type="button" aria-current={page==='log'?'page':undefined} disabled={typeof transport.history!=='function'} onClick={()=>setPage('log')}><FileText size={16}/>日志</button>
        </nav>
        <button className="icon-button settings-button" aria-label="设置" title="设置" disabled={!state} onClick={()=>setModal('devices')}><Settings size={20}/></button>
      </div>
      {error&&<div className="error-banner" role="alert">{error}<button className="text-button" onClick={()=>location.reload()}>重新连接</button></div>}
      {!state?<div className="empty-state"><Activity size={30}/><h2>正在连接本地工作台</h2></div>:page==='log'?
        <PowerHistory key={settings.log_directory} transport={transport} state={state} openSettings={()=>setModal('log')}/>:
        <><div className="toolbar">
          <UnitSwitch unit={settings.unit} disabled={busy} onChange={unit=>send('settings',{unit})}/>
          <button className="button secondary" disabled={!shown.length||busy} onClick={()=>send('reset_max',{device_ids:state.visible_ids},'显示设备的峰值已重置')}><RotateCcw size={16}/>Reset Max</button>
        </div>
        {!shown.length?<div className="empty-state"><Eye size={30}/><h2>选择要看的功率计</h2><p>设备连接保留，隐藏时不查询功率。</p><button className="button primary" onClick={()=>setModal('display')}>选择显示设备</button></div>:
          <div className="power-grid">{shown.map(d=><PowerCard key={d.id} device={d} unit={settings.unit} offline={Boolean(error)} reset={()=>send('reset_max',{device_ids:[d.id]},`${d.name} 峰值已重置`)}/>)}</div>}
        </>}
      <footer className="app-footer">
        <div className="footer-status"><i className={fresh?'live':''}/><span>更新于 {clock(latest)}</span><span aria-hidden="true">/</span><span className={logging?.error?'failed':''} title={logging?.error||undefined}>{state?logStatus:'日志 —'}</span></div>
        <div className="footer-version"><span>v{state?.version??'—'}</span><span>YCtech</span></div>
      </footer>
    </main>{state&&modal&&<SettingsDialog transport={transport} initialTab={modal} state={state} send={send} busy={busy} close={()=>setModal(null)}/>}{toast&&<div className={`toast ${toast.failed?'failed':''}`} role={toast.failed?'alert':'status'}>{toast.failed?<X size={17}/>:<Check size={17}/>}<span>{toast.message}</span><button aria-label="关闭提示" onClick={()=>setToast(null)}><X size={15}/></button></div>}
  </div>;
}
