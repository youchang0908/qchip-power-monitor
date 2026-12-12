import React, {useEffect, useMemo, useRef, useState} from 'react';
import {ChevronDown, ChevronLeft, ChevronRight, Download, RefreshCw} from 'lucide-react';
import {DateTimeField} from './date-time/datetime.jsx';
import {dbmValue, formatPower, linearScale} from './power-format.mjs';
import {UnitSwitch} from './UnitSwitch.jsx';
import './date-time/datetime.css';
import './power-history.css';

const minute = 60000;
const eightHours = 8 * 60 * minute;
const presets = [[2, '2 分钟'], [10, '10 分钟'], [60, '1 小时'], [1440, '24 小时']];
const localTime = stamp => new Date(stamp + eightHours).toISOString().slice(0, -1);
const endNow = () => Date.now() + 1;
const colors = ['#43816b', '#a2734b', '#507e9c', '#887091', '#757c45', '#ae625c', '#39848b', '#797194'];
const colorStyle = index => ({color: colors[index % colors.length]});
const noDevices = [];

function useHistory(transport, action, params, refresh) {
  const key = params == null ? null : new URLSearchParams(params).toString();
  const [result, setResult] = useState(null);
  useEffect(() => {
    if (key == null) return;
    const controller = new AbortController();
    const settled = (data, error) => {
      if (!controller.signal.aborted) setResult({key, refresh, data, error});
    };
    transport.history(action, new URLSearchParams(key), controller.signal)
      .then(data => settled(data, ''), error => settled(null, error.message));
    return () => controller.abort();
  }, [transport, action, key, refresh]);
  if (key == null) return {};
  return result?.key === key && result.refresh === refresh ? result : {loading: true};
}

function ChannelPicker({devices, selected, choose}) {
  const details = useRef(null);
  useEffect(() => {
    const closeOutside = event => {
      if (details.current?.open && !details.current.contains(event.target)) details.current.open = false;
    };
    document.addEventListener('pointerdown', closeOutside);
    return () => document.removeEventListener('pointerdown', closeOutside);
  }, []);
  return <details className="history-channel-picker" ref={details} onKeyDown={event => {
    if (event.key === 'Escape' && details.current.open) {
      details.current.open = false;
      details.current.querySelector('summary').focus();
    }
  }}>
    <summary className="button secondary">曲线通道 · {selected.length}<ChevronDown size={15}/></summary>
    <div className="history-channel-options" role="group" aria-label="选择曲线通道">
      {devices.map(({id, name, color}) => {
        const checked = selected.includes(id);
        return <label key={id} title={name}>
          <input type="checkbox" checked={checked} disabled={!checked && selected.length >= 32}
            onChange={event => choose(event.target.checked ? [...selected, id] : selected.filter(item => item !== id))}/>
          <i style={colorStyle(color)}/><span>{name}</span>
        </label>;
      })}
      {!devices.length && <p>暂无功率计</p>}
      {selected.length >= 32 && <p>最多同时显示 32 条曲线</p>}
    </div>
  </details>;
}

function chartData(series, devices, unit) {
  const paths = devices.flatMap(device => (series?.[device.id] || []).map(points => ({device, points})));
  let low = Infinity;
  let high = -Infinity;
  for (const {points} of paths) {
    for (const [, watts] of points) {
      const value = unit === 'dBm' ? dbmValue(watts) : watts;
      low = Math.min(low, value);
      high = Math.max(high, value);
    }
  }
  if (!paths.length) return null;
  const [scale, label] = unit === 'dBm' ? [1, 'dBm'] : linearScale(Math.max(Math.abs(low), Math.abs(high)));
  low *= scale;
  high *= scale;
  const span = Math.max(high - low, Math.max(Math.abs(low), Math.abs(high)) * 0.00001, 0.005);
  const roughStep = span / 4;
  const base = 10 ** Math.floor(Math.log10(roughStep));
  const step = (roughStep / base > 5 ? 10 : roughStep / base > 2 ? 5 : roughStep / base > 1 ? 2 : 1) * base;
  const bottom = Math.floor((low - span * 0.09) / step) * step;
  const top = Math.ceil((high + span * 0.09) / step) * step;
  const ticks = Array.from({length: Math.round((top - bottom) / step) + 1}, (_, i) => bottom + i * step);
  const decimals = Math.max(0, Math.ceil(-Math.log10(step)));
  const plotValue = watts => unit === 'dBm' ? dbmValue(watts) : watts * scale;
  const tickLabel = value => Math.abs(value) >= 1e6 ? value.toExponential(1) : (Math.abs(value) < step * 0.01 ? 0 : value).toFixed(decimals);
  return {paths, label, bottom, top, ticks, plotValue, tickLabel};
}

function nearestPoint(points, stamp) {
  let low = 0;
  let high = points.length - 1;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (points[middle][0] < stamp) low = middle + 1;
    else high = middle;
  }
  return low > 0 && stamp - points[low - 1][0] < points[low][0] - stamp ? points[low - 1] : points[low];
}

function HistoryChart({result, devices, range, unit}) {
  const plot = useRef(null);
  const [width, setWidth] = useState(680);
  const [pointer, setPointer] = useState(null);
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(200, Math.floor(entry.contentRect.width))));
    observer.observe(plot.current);
    return () => observer.disconnect();
  }, []);
  const data = useMemo(() => chartData(result.data?.series, devices, unit), [result.data, devices, unit]);
  const height = width < 460 ? 236 : 300;
  const left = data ? Math.max(40, ...data.ticks.map(tick => data.tickLabel(tick).length * 7 + 12)) : 0;
  const right = width - 9;
  const top = 30;
  const bottom = height - 31;
  const span = range.end - range.start;
  const x = stamp => left + (stamp - range.start) * (right - left) / span;
  const y = value => top + (data.top - value) * (bottom - top) / (data.top - data.bottom);
  const lines = useMemo(() => (data?.paths || []).map(({device: {color}, points}) => {
    if (points.length === 1) return {color, single: [x(points[0][0]), y(data.plotValue(points[0][1]))]};
    return {color, pixels: points.map(([stamp, watts]) => `${x(stamp).toFixed(2)},${y(data.plotValue(watts)).toFixed(2)}`).join(' ')};
  }), [data, width, height, range.start, span]);
  const xTicks = width < 480 ? 3 : 5;
  let hover;
  if (pointer && data && pointer.x >= left && pointer.x <= right && pointer.y >= top && pointer.y <= bottom) {
    const stamp = range.start + (pointer.x - left) / (right - left) * span;
    let distance = Infinity;
    for (const {device, points} of data.paths) {
      const point = nearestPoint(points, stamp);
      const px = x(point[0]);
      const py = y(data.plotValue(point[1]));
      const delta = Math.hypot((px - pointer.x) * 2, py - pointer.y);
      if (Math.abs(px - pointer.x) <= 24 && delta < distance) {
        hover = {device, point, x: px, y: py};
        distance = delta;
      }
    }
  }
  let notice = !devices.length ? '在「曲线通道」中选择功率计' : '所选时段没有日志';
  if (result.loading) notice = '正在读取曲线…';
  if (result.error) notice = result.error;
  return <div ref={plot} className="history-plot">
    {data ? <svg className="history-plot-svg" width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="光功率历史曲线" onPointerMove={event => {
      const rect = event.currentTarget.getBoundingClientRect();
      setPointer({x: event.clientX - rect.left, y: event.clientY - rect.top});
    }} onPointerLeave={() => setPointer(null)}>
      <text x={left} y={13}>{data.label}</text>
      {data.ticks.map(tick => <g key={tick}>
        <line x1={left} x2={right} y1={y(tick)} y2={y(tick)} className="history-grid-line"/>
        <text x={left - 9} y={y(tick)} dy=".34em" textAnchor="end">{data.tickLabel(tick)}</text>
      </g>)}
      {Array.from({length: xTicks}, (_, i) => {
        const stamp = range.start + span * i / (xTicks - 1);
        const time = localTime(stamp);
        return <text key={i} x={x(stamp)} y={height - 8} textAnchor={i === 0 ? 'start' : i === xTicks - 1 ? 'end' : 'middle'}>{span >= 12 * 60 * minute ? `${time.slice(5, 10)} ${time.slice(11, 16)}` : time.slice(11, 19)}</text>;
      })}
      {lines.map(({color, single, pixels}, i) => single
        ? <circle key={i} cx={single[0]} cy={single[1]} r="2.6" fill="currentColor" style={colorStyle(color)}/>
        : <polyline key={i} points={pixels} style={colorStyle(color)} className="history-series-line"
          strokeDasharray={['', '6 3', '2 3', '7 3 2 3'][Math.floor(color / colors.length) % 4]}/>)}
      {hover && <g className="history-cursor" style={colorStyle(hover.device.color)}>
        <line x1={hover.x} x2={hover.x} y1={top} y2={bottom}/>
        <circle cx={hover.x} cy={hover.y} r="4"/>
      </g>}
    </svg> : <p className={'history-empty' + (result.error ? ' inline-error' : '')} style={{minHeight: height}}>{notice}</p>}
    {hover && <div className="history-tooltip" style={{left: Math.min(Math.max(0, hover.x + 10), width - 150), top: Math.max(0, hover.y - 55)}}>
      <span>{localTime(hover.point[0]).slice(11)}</span><strong>{hover.device.name}</strong>
      <span>{formatPower(hover.point[1], unit).join(' ')}</span>
    </div>}
  </div>;
}

function Records({transport, devices, channel, setChannel, unit, range, refresh}) {
  const [page, setPage] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState('');
  const exportRequest = useRef(null);
  const {data, loading, error: readError} = useHistory(transport, 'table', channel ? {...range, channel, page} : null, refresh);
  useEffect(() => () => exportRequest.current?.abort(), []);
  const exportCsv = async () => {
    setError('');
    setExporting(true);
    const controller = new AbortController();
    exportRequest.current = controller;
    try {
      const blob = await transport.history('export.csv', {...range, channel}, controller.signal);
      if (controller.signal.aborted) return;
      const href = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = href;
      link.download = `Qchip_PM_${channel}_${localTime(range.start).slice(0, 10)}.csv`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
    } catch (problem) {
      if (!controller.signal.aborted) setError(problem.message);
    } finally {
      if (!controller.signal.aborted) setExporting(false);
    }
  };
  const first = data?.page * data?.page_size + 1;
  const last = data ? Math.min(data.total, first + data.page_size - 1) : 0;
  return <section className="history-card history-records" aria-label="原始记录">
    <div className="history-card-heading">
      <h2>原始记录</h2>
      <button className="button secondary" type="button" onClick={exportCsv} disabled={exporting || !data?.total}><Download size={15}/>{exporting ? '导出中…' : '导出 CSV'}</button>
    </div>
    <div className="history-record-toolbar">
      <select aria-label="原始记录通道" value={channel || ''} disabled={!devices.length} onChange={event => {setPage(0); setChannel(event.target.value); setError('');}}>
        {!devices.length && <option value="">暂无功率计</option>}
        {devices.map(({id, name}) => <option key={id} value={id}>{name}</option>)}
      </select>
      <span>UTC+8</span>
    </div>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="history-table-wrap" tabIndex={0} aria-label="记录列表">
      <table><thead><tr><th scope="col">时间</th><th scope="col">补偿后功率</th><th scope="col">原始功率</th></tr></thead><tbody>
        {data?.rows.map((row, i) => <tr key={i}>
          <td title={localTime(row.ts_ms).replace('T', ' ')}>{localTime(row.ts_ms).slice(5).replace('T', ' ')}</td>
          <td>{formatPower(row.power_w, unit).join(' ')}</td><td>{formatPower(row.raw_w, unit).join(' ')}</td>
        </tr>)}
        {!data?.rows.length && <tr><td colSpan={3} className={readError ? 'inline-error' : 'history-table-empty'}>{readError || (loading ? '正在读取记录…' : '所选时段没有记录')}</td></tr>}
      </tbody></table>
    </div>
    <div className="history-pagination">
      <span>{data?.total ? `${first}–${last} / ${data.total.toLocaleString('zh-CN')} 条` : '0 条'}</span>
      <button type="button" className="icon-button" aria-label="上一页" disabled={loading || !data?.page} onClick={() => setPage(data.page - 1)}><ChevronLeft size={16}/></button>
      <button type="button" className="icon-button" aria-label="下一页" disabled={loading || !data?.total || last >= data.total} onClick={() => setPage(data.page + 1)}><ChevronRight size={16}/></button>
    </div>
  </section>;
}

export function PowerHistory({transport, state, openSettings}) {
  const [preset, setPreset] = useState(10);
  const [range, setRange] = useState(() => {const end = endNow(); return {start: end - 10 * minute, end};});
  const [draft, setDraft] = useState(() => ({start: localTime(range.start), end: localTime(range.end)}));
  const [rangeError, setRangeError] = useState('');
  const [unit, setUnit] = useState(() => state.settings.unit);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState(null);
  const [recordChannel, setRecordChannel] = useState(null);
  const catalog = useHistory(transport, 'catalog', {}, refresh);
  const known = catalog.data?.devices || noDevices;
  const liveDeviceNames = JSON.stringify(state.devices.map(({id, name}) => [id, name]));
  const devices = useMemo(() => {
    const devicesById = new Map(JSON.parse(liveDeviceNames));
    for (const {id, name} of known) if (!devicesById.has(id)) devicesById.set(id, name);
    return [...devicesById].map(([id, name], color) => ({id, name, color}));
  }, [known, liveDeviceNames]);
  const recorded = new Set(known.map(({id}) => id));
  const defaults = recorded.size
    ? [...state.visible_ids.filter(id => recorded.has(id)), ...devices.filter(({id}) => recorded.has(id) && !state.visible_ids.includes(id)).map(({id}) => id)]
    : state.visible_ids.length ? state.visible_ids : devices.map(({id}) => id);
  const ids = (selected ?? defaults.slice(0, 4)).filter(id => devices.some(device => device.id === id));
  const selection = ids.join(',');
  const selectedDevices = useMemo(() => devices.filter(device => selection.split(',').includes(device.id)), [devices, selection]);
  const channel = devices.some(device => device.id === recordChannel) ? recordChannel : ids[0] || devices[0]?.id;
  const series = useHistory(transport, 'series', selection ? {...range, channels: selection} : null, refresh);

  const applyPreset = value => {
    const end = endNow();
    setPreset(value);
    setRange({start: end - value * minute, end});
    setRangeError('');
  };
  const applyRange = () => {
    const start = Date.parse(draft.start + '+08:00');
    const end = Date.parse(draft.end + '+08:00');
    if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end) return setRangeError('开始时间须早于结束时间');
    if (end - start > 7 * 1440 * minute) return setRangeError('单次查询最多 7 天');
    setRange({start, end});
    setRangeError('');
  };

  return <div className="power-log-page">
    <div className="history-toolbar">
      <div className="history-presets unit-switch" role="group" aria-label="查询时段">
        {presets.map(([value, label]) => <button type="button" aria-pressed={preset === value} key={value} onClick={() => applyPreset(value)}>{label}</button>)}
        <button type="button" aria-pressed={preset === 'custom'} onClick={() => {
          setDraft({start: localTime(range.start), end: localTime(range.end)});
          setPreset('custom');
        }}>自定义</button>
      </div>
      <button className="button secondary" type="button" onClick={() => {
        if (preset !== 'custom') applyPreset(preset);
        setRefresh(value => value + 1);
      }}><RefreshCw size={15}/>刷新</button>
    </div>
    {preset === 'custom' && <div className="history-date-range">
      <DateTimeField label="开始时间" value={draft.start} onChange={start => setDraft(old => ({...old, start}))}/>
      <DateTimeField label="结束时间" value={draft.end} onChange={end => setDraft(old => ({...old, end}))}/>
      <button className="button primary" type="button" onClick={applyRange}>查询</button><span>UTC+8</span>
    </div>}
    {(rangeError || catalog.error) && <p className="inline-error" role="alert">{rangeError || catalog.error}</p>}
    {!state.logging?.enabled && !known.length && !catalog.loading && !catalog.error && <div className="history-notice"><span>日志已关闭</span><button className="text-button" type="button" onClick={openSettings}>打开日志设置</button></div>}
    <div className="history-grid">
      <section className="history-card" aria-label="功率曲线">
        <div className="history-card-heading">
          <h2>功率曲线</h2>
          <div className="history-chart-tools">
            <ChannelPicker devices={devices} selected={ids} choose={setSelected}/>
            <UnitSwitch unit={unit} onChange={setUnit} label="日志功率单位"/>
          </div>
        </div>
        {!!selectedDevices.length && <ul className="history-legend" aria-label="曲线图例">{selectedDevices.map(({id, color, name}) => <li key={id} title={name}><i style={colorStyle(color)}/><span>{name}</span></li>)}</ul>}
        <HistoryChart result={series} devices={selectedDevices} range={range} unit={unit}/>
      </section>
      <Records key={range.start + ':' + range.end + ':' + String(channel)} transport={transport} devices={devices} channel={channel} setChannel={setRecordChannel} unit={unit} range={range} refresh={refresh}/>
    </div>
  </div>;
}
