// Run after node build.mjs. Uses an isolated headless simulation and an installed Playwright.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';

const [, , python, playwrightModule, edge, screenshot] = process.argv;
const {chromium} = await import(pathToFileURL(playwrightModule));
const base = 'http://127.0.0.1:28875';
const profile = await mkdtemp(join(tmpdir(), 'qchip-power-ui-'));
const request = (path, options = {}) => fetch(base + path, {...options, signal: AbortSignal.timeout(1000)});
let browser;
let service;
let token;
const state = async () => (await request('/api/power/v1/state')).json();
async function until(check, message) {
  for (let attempt = 0; attempt < 75; attempt++) {
    if (await check()) return;
    await delay(100);
  }
  throw new Error(message);
}

try {
  if (await request('/api/capabilities').catch(() => null)) throw new Error('Simulation port occupied');
  service = spawn(python, ['desktop.py', '--device', 'simulation', '--headless', '--data-dir', profile], {windowsHide: true});
  service.stderr.pipe(process.stderr);
  await until(async () => {
    const result = await request('/api/session').catch(() => null);
    if (result?.ok) token = (await result.json()).token;
    return token;
  }, 'Simulation failed to start');
  assert.equal((await state()).simulation, true);
  browser = await chromium.launch({executablePath: edge, headless: true});
  const page = await browser.newPage({viewport: {width: 1280, height: 900}, acceptDownloads: true});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base);
  const cards = page.locator('.power-card');
  await cards.first().waitFor();
  const initial = await state();
  assert(initial.settings.compact && initial.visible_ids.length >= 2);
  const names = initial.visible_ids.map(id => initial.devices.find(device => device.id === id).name);
  const dialog = page.getByRole('dialog', {name: '设置'});
  await page.getByRole('button', {name: '设置', exact: true}).click();
  const device = dialog.locator('.device-editor').first();
  const target = device.getByRole('spinbutton',{name:/目标波长/});
  const apply = device.getByRole('button',{name:'应用',exact:true});
  await device.getByText('1550 nm',{exact:true}).waitFor();
  await target.fill('1701');
  assert(await apply.isDisabled());
  await target.fill('1310.5');
  await apply.click();
  await device.getByText('1310.5 nm',{exact:true}).waitFor();
  assert.equal((await state()).devices[1].wavelength_nm,1550);
  await device.getByRole('button',{name:/刷新.*波长/}).click();
  await device.getByText(/已刷新/).waitFor();
  if (screenshot) await page.screenshot({path:screenshot+'.devices.png'});
  await page.setViewportSize({width:420,height:720});
  assert(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth));
  await page.setViewportSize({width:1280,height:900});
  await dialog.getByRole('button', {name: '关于', exact: true}).click();
  const [notebook] = await Promise.all([
    page.waitForEvent('download'), dialog.getByRole('link', {name:'下载接口与示例'}).click(),
  ]);
  assert(notebook.suggestedFilename().endsWith('-Jupyter.zip'));
  assert.equal((await readFile(await notebook.path())).subarray(0, 2).toString(), 'PK');
  if (screenshot) await page.screenshot({path: screenshot + '.about.png'});
  await page.setViewportSize({width: 420, height: 720});
  assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth));
  await page.setViewportSize({width: 1280, height: 900});
  await dialog.getByRole('button', {name: '显示与排序', exact: true}).click();
  const rows = dialog.locator('.display-row');
  await dialog.getByRole('button', {name: `调整 ${names[1]} 的顺序`}).dragTo(rows.first(), {targetPosition: {x: 15, y: 9}});
  await until(async () => (await rows.first().locator('strong').textContent()) === names[1], 'Drag did not change draft order');
  assert.deepEqual((await state()).visible_ids, initial.visible_ids);
  await dialog.getByRole('button', {name: '外观', exact: true}).click();
  await dialog.getByRole('spinbutton', {name: /数字字号/}).fill('70');
  await dialog.getByRole('button', {name: '日志', exact: true}).click();
  await dialog.getByRole('switch', {name: '启用本地日志'}).click();
  await dialog.getByRole('button', {name: '完成', exact: true}).click();
  await dialog.waitFor({state: 'hidden'});
  await until(async () => (await state()).logging.committed >= initial.visible_ids.length * 3, 'Simulated readings did not reach SQLite');
  const changed = await state();
  assert.equal(changed.settings.font_size, 70);
  assert.deepEqual(changed.visible_ids, [initial.visible_ids[1], initial.visible_ids[0], ...initial.visible_ids.slice(2)]);
  await page.getByText('日志已开启', {exact: true}).waitFor();

  const route = '**/api/power/v1/state';
  await page.route(route, async request => {
    const response = await request.fetch();
    const body = await response.json();
    const failed = body.devices.find(device => device.id === body.visible_ids[0]);
    Object.assign(failed, {name: '很长的功率计名称用来验证小窗口空间', status: 'error', error: '模拟 I/O 失败', connected: false, power_w: null});
    await request.fulfill({response, json: body});
  });
  for (const width of [1280, 420, 320]) {
    await page.setViewportSize({width, height: 900});
    const card = cards.first();
    const failure = card.locator('.compact-status').filter({hasText: '连接失败'});
    await failure.waitFor();
    const failureBox = await failure.boundingBox();
    const resetBox = await card.locator('.card-reset').boundingBox();
    assert(failureBox.x + failureBox.width < resetBox.x);
    const [live, max] = await card.evaluate(element => ['.power-readout strong', '.peak-row strong'].map(selector => parseFloat(getComputedStyle(element.querySelector(selector)).fontSize)));
    assert(Math.abs(max / live - 0.5) < 0.001);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  await page.unroute(route);
  await page.setViewportSize({width: 1280, height: 900});
  const catalogResponse = await request('/api/power/v1/log/catalog', {headers: {'X-Qchip-Token': token}});
  assert(catalogResponse.ok);
  assert.equal((await catalogResponse.json()).devices.length, initial.visible_ids.length);
  await page.getByRole('button', {name: '日志', exact: true}).click();
  await page.getByRole('img', {name: '光功率历史曲线'}).waitFor();
  await until(async () => (await page.locator('.history-series-line').count()) >= 2, 'Expected multiple channel traces');
  const chart = page.getByRole('region', {name: '功率曲线'});
  const traceCount = await chart.locator('.history-series-line').count();
  const firstLegend = await chart.locator('.history-legend li').first().textContent();
  await chart.getByText(/曲线通道 ·/).click();
  const channel = page.getByRole('checkbox', {name: firstLegend, exact: true});
  await channel.uncheck();
  await until(async () => (await chart.locator('.history-series-line').count()) === traceCount - 1, 'Channel filter did not update');
  await channel.check();
  await channel.press('Escape');
  assert.equal(await chart.locator('details').getAttribute('open'), null);
  await chart.getByRole('button', {name: 'linear', exact: true}).click();
  assert.match(await page.locator('.history-plot-svg text').first().textContent(), /^(W|mW|µW|nW)$/);
  const table = page.getByRole('region', {name: '原始记录'});
  await table.getByRole('combobox', {name: '原始记录通道'}).selectOption(initial.visible_ids[0]);
  const exportButton = table.getByRole('button', {name: '导出 CSV'});
  const [download] = await Promise.all([page.waitForEvent('download'), exportButton.click()]);
  assert(download.suggestedFilename().endsWith('.csv'));
  const csv = await readFile(await download.path(), 'utf8');
  assert(csv.includes('raw_w') && csv.includes('+08:00'));
  await page.getByRole('button', {name: '自定义', exact: true}).click();
  await page.getByRole('button', {name: /开始时间/}).click();
  await page.getByRole('dialog', {name: '开始时间选择器'}).getByRole('button', {name: '取消', exact: true}).click();
  await page.getByRole('button', {name: '查询', exact: true}).click();
  assert.equal(await page.locator('.power-log-page [role=alert]').count(), 0);
  assert.deepEqual(errors, []);
  if (screenshot) await page.screenshot({path: screenshot});
  await page.setViewportSize({width: 420, height: 900});
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  console.log('Simulation UI passed: drag/save, compact errors and MAX sizing, recording, channel selection, range, CSV and narrow windows.');
} finally {
  await browser?.close();
  if (service?.exitCode === null) {
    const exited = once(service, 'exit');
    if (token) await request('/api/shutdown', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Qchip-Token': token}, body: '{}'}).catch(() => service.kill());
    else service.kill();
    await exited;
  }
  assert(resolve(profile).startsWith(join(resolve(tmpdir()), 'qchip-power-ui-')));
  await rm(profile, {recursive: true, force: true});
}
