// Future RemoteTransport must implement this same state/intent interface.
export class LocalTransport{
  constructor(base=''){this.base=base;this.token='';}
  async request(path,body,timeout=5000){
    const r=await fetch(this.base+path,{cache:'no-store',method:body?'POST':'GET',headers:body?{'Content-Type':'application/json','X-Qchip-Token':this.token}:{},body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(timeout)});
    const data=await r.json();if(!r.ok)throw Error(data.error||'请求失败');return data;
  }
  async initialize(){const s=await this.request('/api/session');if(s.protocol!=='qchip.power.local.v1')throw Error('服务类型不匹配');this.token=s.token;return this.snapshot();}
  snapshot(){return this.request('/api/power/v1/state');}
  get notebookUrl(){return this.base+'/api/power/v1/jupyter.zip';}
  get licenseUrl(){return this.base+'/licenses.txt';}
  intent(action,params){return this.request('/api/power/v1/intent',{id:crypto.randomUUID(),action,params});}
  async update(action, version) {
    if (action === 'check') return this.request('/api/power/v1/update/check', {}, 40000);
    if (action === 'install') return this.request('/api/power/v1/update/install', {version}, 200000);
    throw new Error('不支持的更新操作');
  }
  async history(action, params = {}, signal) {
    const query = new URLSearchParams(params).toString();
    const timeout = AbortSignal.timeout(18000);
    const r = await fetch(this.base + '/api/power/v1/log/' + action + (query ? '?' + query : ''), {
      cache: 'no-store', headers: {'X-Qchip-Token': this.token},
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
    if (!r.ok) throw new Error((await r.json()).error || '日志读取失败');
    return action === 'export.csv' ? r.blob() : r.json();
  }
  subscribe(onState,onError){let stopped=false,timer;const poll=async()=>{try{const s=await this.snapshot();if(!stopped)onState(s);}catch(e){if(!stopped)onError(e);}if(!stopped)timer=setTimeout(poll,document.hidden?1000:100);};poll();return()=>{stopped=true;clearTimeout(timer);};}
}
