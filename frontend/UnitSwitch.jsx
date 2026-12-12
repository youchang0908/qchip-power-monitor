import React from 'react';

export function UnitSwitch({unit, onChange, disabled = false, label = '功率单位'}) {
  return <div className="unit-switch" aria-label={label} role="group">
    <button type="button" aria-pressed={unit === 'dBm'} disabled={disabled} onClick={() => onChange('dBm')}>dBm</button>
    <button type="button" aria-pressed={Boolean(unit && unit !== 'dBm')} disabled={disabled} onClick={() => onChange('auto')}>linear</button>
  </div>;
}
