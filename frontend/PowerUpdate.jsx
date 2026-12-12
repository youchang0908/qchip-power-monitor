import React, {useState} from 'react';
import {Download, RefreshCw} from 'lucide-react';

export function PowerUpdate({transport, version, busy, unsaved, onInstalling}) {
  const [phase, setPhase] = useState('idle');
  const [release, setRelease] = useState(null);
  const [error, setError] = useState('');
  const checking = phase === 'checking';
  const installing = phase === 'installing' || phase === 'restarting';

  async function check() {
    setError('');
    setRelease(null);
    setPhase('checking');
    try {
      const result = await transport.update('check');
      if (!result?.latest || typeof result.available !== 'boolean') throw new Error('未能读取 GitHub 版本信息，请重试。');
      setRelease(result);
    } catch (problem) {
      setError(problem.name === 'TimeoutError' ? '检查更新超时，请稍后重试。' :
        problem instanceof TypeError ? '无法连接更新服务，请检查网络后重试。' : problem.message);
    } finally {
      setPhase('idle');
    }
  }

  async function install() {
    setError('');
    setPhase('installing');
    onInstalling(true);
    try {
      const result = await transport.update('install', release.latest);
      if (result?.status !== 'restarting') throw new Error('安装状态未知，请重新检查版本。');
      setPhase('restarting');
    } catch (problem) {
      setPhase('idle');
      onInstalling(false);
      setError(problem.name === 'TimeoutError' || problem instanceof TypeError ?
        '更新服务未响应，请重新检查版本。' : problem.message);
      setRelease(null);
    }
  }

  let message = '';
  if (checking) message = '正在查询 GitHub…';
  else if (phase === 'installing') message = '正在下载并校验安装包…';
  else if (phase === 'restarting') message = '即将重启 Power Monitor…';
  else if (release?.available) message = '发现新版本 v' + release.latest;
  else if (release) message = version === release.latest ? '已是最新版本' : 'GitHub 最新稳定版为 v' + release.latest;

  return <div className="power-update">
    <div className="update-row">
      <div className="update-version">
        <span>当前版本 v{version}</span>
        <span role="status">{message}</span>
      </div>
      <button className="button secondary" type="button" disabled={busy || checking || installing} onClick={check}>
        <RefreshCw size={15} aria-hidden="true"/>{checking ? '检查中…' : '检查更新'}
      </button>
    </div>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {release?.available && !installing && <div className="update-row update-install">
      {release.can_install ? <>
        <span>{unsaved ? '请先点「完成」保存设置，再回来更新。' : '重启会短暂停止采样，设备配置和已有日志会保留。'}</span>
        <button className="button primary" type="button" disabled={busy || unsaved} onClick={install}>
          <Download size={15} aria-hidden="true"/>更新并重启
        </button>
      </> : <span>请在本机安装的 Windows 桌面版中更新。</span>}
    </div>}
  </div>;
}
