import React, {useRef, useState} from 'react';
import {GripVertical} from 'lucide-react';

export function DisplaySettings({devices, ids, setIds, busy}) {
  const dragging = useRef(null);
  const [marker, setMarker] = useState(null);
  const names = new Map(devices.map(device => [device.id, device]));
  const rows = [...ids.map(id => names.get(id)), ...devices.filter(device => !ids.includes(device.id))].filter(Boolean);
  const clearDrag = () => {
    dragging.current = null;
    setMarker(null);
  };
  const location = event => {
    const box = event.currentTarget.getBoundingClientRect();
    return event.clientY >= box.top + box.height / 2 ? 'after' : 'before';
  };
  const drop = (event, id) => {
    const moved = dragging.current;
    if (busy || !moved || moved === id || !ids.includes(id) || !ids.includes(moved)) return;
    event.preventDefault();
    const order = ids.filter(item => item !== moved);
    order.splice(order.indexOf(id) + (location(event) === 'after' ? 1 : 0), 0, moved);
    setIds(order);
    clearDrag();
  };
  return <section className="display-content" aria-label="显示与排序">
    <h3>显示与排序</h3>
    <div className="display-tools">
      <span>勾选要显示的设备，拖动手柄排序</span>
      <button type="button" className="text-button" disabled={busy} onClick={() => {
        const connected = devices.filter(device => device.connected).map(device => device.id);
        setIds([...ids.filter(id => connected.includes(id)), ...connected.filter(id => !ids.includes(id))]);
      }}>全选已连接</button>
      <button type="button" className="text-button" disabled={busy || !ids.length} onClick={() => setIds([])}>全部隐藏</button>
    </div>
    <div className="display-list">
      {rows.map(device => {
        const {id, name, connected} = device;
        const index = ids.indexOf(id);
        return <div key={id} className={'display-row' + (marker?.id === id ? ' drop-' + marker.edge : '')}
          onDragOver={event => {
            if (busy || index < 0 || !dragging.current || dragging.current === id) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
            const edge = location(event);
            if (marker?.id !== id || marker.edge !== edge) setMarker({id, edge});
          }} onDrop={event => drop(event, id)}>
          <label><input type="checkbox" checked={index >= 0} disabled={busy}
            onChange={event => setIds(event.target.checked ? [...ids, id] : ids.filter(item => item !== id))}/>
            <span><strong>{name}</strong><small>{connected ? '已连接' : '未连接'}</small></span>
          </label>
          {index >= 0 && <button type="button" className="icon-button drag-handle"
            disabled={busy || ids.length < 2} draggable={!busy && ids.length > 1}
            title={'拖动 ' + name + '，或用方向键排序'} aria-label={'调整 ' + name + ' 的顺序'}
            onDragStart={event => {
              dragging.current = id;
              event.dataTransfer.setData('text/plain', id);
              event.dataTransfer.effectAllowed = 'move';
            }}
            onDragEnd={clearDrag}
            onKeyDown={event => {
              const delta = {ArrowUp: -1, ArrowDown: 1}[event.key];
              if (!delta || busy) return;
              event.preventDefault();
              const to = index + delta;
              if (to < 0 || to >= ids.length) return;
              const next = ids.slice();
              next.splice(index, 1);
              next.splice(to, 0, id);
              setIds(next);
            }}><GripVertical size={17}/></button>}
        </div>;
      })}
      {!rows.length && <p className="field-note">在「设备」中添加功率计后即可选择。</p>}
    </div>
  </section>;
}
