const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');
const source = readFileSync('custom_components/declan_two/frontend/panel.js', 'utf8');
const flush = () => new Promise(resolve => setTimeout(resolve, 0));

function panel(t) {
  const dom = new JSDOM('<!doctype html><body></body>', {runScripts:'outside-only', url:'http://localhost'});
  t.after(() => dom.window.close());
  dom.window.eval(source);
  const element = dom.window.document.createElement('declan-two-native-panel');
  const state = {version:'2.20.0', results:{}, earlier:{timer:{result:'fail', note:'silent', at:1, version:'2.19.0'}},
    groups:[{id:'quick', title:'Every release', when:'Each time', tests:[
      {id:'timer', area:'Timers', do:'<img src=x onerror=alert(1)>', expect:'Rings', if_it_fails:'Check the kiosk.'},
      {id:'lights', area:'Lights', do:'Lights on', expect:'On'}]},
    {id:'full', title:'Full test', when:'Sometimes', tests:[{id:'heating', area:'Heating', do:'Hold', expect:'Held'}]}]};
  const calls = [];
  const server = {fail:null};
  element._hass = {callApi:async (method, url, body) => {
    calls.push([method, url, body]);
    if (server.fail) throw server.fail;
    if (method === 'POST' && body.clear) state.results = {};
    else if (method === 'POST' && body.result === null) delete state.results[body.test];
    else if (method === 'POST') state.results[body.test] = {result:body.result, note:body.note, at:2};
    return JSON.parse(JSON.stringify(state));
  }};
  const root = element.shadowRoot;
  const row = id => root.querySelector(`.manual-test[data-test="${id}"]`);
  return {element, root, calls, server, state, row, window:dom.window,
    press:async (id, result) => { row(id).querySelector(`button[data-result="${result}"]`).click(); await flush(); },
    progress:() => root.querySelector('.manual-tests-progress').textContent};
}

test('manual tests list each group, escape text and recall an earlier failure', async t => {
  const ui = panel(t);
  await ui.element.loadManualTests();
  assert.equal(ui.progress(), '2.20.0: 0 passed, 0 failed, 0 skipped, 3 to do');
  assert.equal(ui.root.querySelectorAll('.manual-tests-groups img').length, 0);
  assert.match(ui.row('timer').textContent, /Failed on 2\.19\.0: silent/);
  assert.doesNotMatch(ui.row('lights').textContent, /Failed on/);
  assert.deepEqual([...ui.root.querySelectorAll('.manual-tests-group')].map(group => group.open), [true, false]);
  assert.equal(ui.root.querySelector('.manual-tests-copy').disabled, true);
});

test('a result is saved, a failure takes a note, and pressing again undoes it', async t => {
  const ui = panel(t);
  await ui.element.loadManualTests();
  await ui.press('lights', 'pass');
  assert.deepEqual({...ui.calls.at(-1)[2]}, {test:'lights', result:'pass', note:''});
  assert.equal(ui.row('lights').querySelector('[data-result="pass"]').getAttribute('aria-pressed'), 'true');
  assert.equal(ui.row('timer').querySelector('.manual-test-failed').hidden, true);
  await ui.press('timer', 'fail');
  assert.equal(ui.row('timer').querySelector('.manual-test-failed').hidden, false);
  const note = ui.row('timer').querySelector('textarea');
  note.value = 'No sound';
  note.dispatchEvent(new ui.window.Event('change'));
  await flush();
  assert.equal(ui.state.results.timer.note, 'No sound');
  assert.equal(ui.progress(), '2.20.0: 1 passed, 1 failed, 0 skipped, 1 to do');
  assert.match(ui.root.querySelector('.manual-tests-count').textContent, /2 of 2 done, 1 failed/);
  await ui.press('lights', 'pass');
  assert.equal(ui.state.results.lights, undefined);
});

test('the filter, copying failures and starting again', async t => {
  const ui = panel(t);
  await ui.element.loadManualTests();
  await ui.press('lights', 'pass');
  await ui.press('timer', 'fail');
  const filter = ui.root.querySelector('.manual-tests-filter');
  filter.value = 'fail';
  filter.dispatchEvent(new ui.window.Event('change'));
  assert.deepEqual(['timer', 'lights', 'heating'].map(id => ui.row(id).hidden), [false, true, true]);
  let copied = '';
  Object.defineProperty(ui.window.navigator, 'clipboard', {configurable:true, value:{writeText:async text => { copied = text; }}});
  await ui.element.copyManualTestFailures();
  assert.match(copied, /^Declan 2\.20\.0, failed manual tests:\n- Timers: /);
  assert.doesNotMatch(copied, /Lights on/);
  assert.match(ui.root.querySelector('.manual-tests-status').textContent, /Copied 1 failed test\./);
  Object.defineProperty(ui.window.navigator, 'clipboard', {configurable:true, value:undefined});
  await ui.element.copyManualTestFailures();
  assert.match(ui.root.querySelector('.manual-tests-status').textContent, /would not copy/);
  ui.window.confirm = () => false;
  await ui.element.clearManualTests();
  assert.ok(ui.state.results.timer);
  ui.window.confirm = () => true;
  await ui.element.clearManualTests();
  assert.deepEqual(ui.state.results, {});
  assert.equal(ui.progress(), '2.20.0: 0 passed, 0 failed, 0 skipped, 3 to do');
});

test('an unsaved result says so, and an old backend asks for an update', async t => {
  const ui = panel(t);
  await ui.element.loadManualTests();
  ui.server.fail = {status_code:502};
  await ui.press('lights', 'pass');
  assert.match(ui.root.querySelector('.manual-tests-status').textContent, /was not saved/);
  assert.equal(ui.row('lights').querySelector('[data-result="pass"]').getAttribute('aria-pressed'), 'false');
  assert.equal(ui.row('lights').querySelector('[data-result="pass"]').disabled, false);
  await ui.element.loadManualTests();
  assert.match(ui.progress(), /Could not load/);
  ui.server.fail = {status_code:404};
  await ui.element.loadManualTests();
  assert.match(ui.progress(), /Update the Declan backend and integration/);
  assert.equal(ui.root.querySelector('.manual-tests-content').hidden, true);
});

test('finishing an installation loads the new release\'s list', async t => {
  const ui = panel(t);
  await ui.element.loadManualTests();
  let current = '2.20.0', loads = 0;
  ui.element._hass.callApi = async () => ({enabled:true, state:'idle', current});
  ui.element.loadManualTests = async () => { loads += 1; };
  await ui.element.loadUpdateStatus();
  await ui.element.loadUpdateStatus();
  assert.equal(loads, 0);
  current = '2.21.0';
  await ui.element.loadUpdateStatus();
  assert.equal(loads, 1);
});
