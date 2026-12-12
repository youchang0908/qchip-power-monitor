// Pure display formatting: never changes canonical watts or instrument units.
export function dbmValue(w) {
  return Math.max(-99.999, w > 0 ? 10 * (Math.log10(w) + 3) : -Infinity);
}

export function linearScale(magnitude) {
  return magnitude >= 1 ? [1, 'W'] : magnitude >= 1e-3 ? [1e3, 'mW'] : magnitude >= 1e-6 ? [1e6, 'µW'] : [1e9, 'nW'];
}

export function formatPower(w,unit){
  const logarithmic=unit==='dBm';
  if(w==null||!Number.isFinite(w))return ['—',logarithmic?'dBm':'W'];
  if(logarithmic){
    return [dbmValue(w).toFixed(3),'dBm'];
  }
  const a=Math.abs(w);
  const [scale,label]=linearScale(a);
  const value=w*scale;
  return [value===0?'0.00000':Math.abs(value)>=.001&&Math.abs(value)<1e6?value.toPrecision(6):value.toExponential(4),label];
}
