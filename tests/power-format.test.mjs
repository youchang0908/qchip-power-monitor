import assert from 'node:assert/strict';
import {formatPower as p} from '../frontend/power-format.mjs';
assert.deepEqual(p(-1e-9,'dBm'),['-99.999','dBm']);
assert.deepEqual(p(0,'dBm'),['-99.999','dBm']);
assert.deepEqual(p(1e-15,'dBm'),['-99.999','dBm']);
assert.deepEqual(p(1e-6,'dBm'),['-30.000','dBm']);
assert.deepEqual(p(null,'dBm'),['—','dBm']);
assert.deepEqual(p(NaN,'auto'),['—','W']);
for(const [watts,unit] of [[1,'W'],[.001,'mW'],[1e-6,'µW'],[1e-9,'nW'],[1e-12,'nW'],[0,'nW']])assert.equal(p(watts,'auto')[1],unit);
assert.deepEqual(p(-1e-9,'auto'),['-1.00000','nW']);
assert.deepEqual(p(1e-12,'auto'),['0.00100000','nW']);
assert.equal(p(1e-6,'mW')[1],'µW'); // Saved legacy linear settings also auto-scale.
console.log('Display boundaries passed: dBm floor, missing data, signed linear and W/mW/µW/nW.');
