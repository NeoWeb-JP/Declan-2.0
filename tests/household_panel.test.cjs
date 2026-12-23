const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');
const source = readFileSync('custom_components/declan_two/frontend/panel.js', 'utf8');
const CLIP = 'media-source://media_source/local/themes/together.mp3';
const plain = value => JSON.parse(JSON.stringify(value));

function panel(t, settings, themes) {
  const dom = new JSDOM('<!doctype html><body></body>', {runScripts:'outside-only', url:'http://localhost'});
  t.after(() => dom.window.close());
  dom.window.eval(source);
  const element = dom.window.document.createElement('declan-two-native-panel');
  const sent = [];
  const state = {guest_tone:'home', shelve_days:3, fresh_lines:true, christmas:'auto', wifi_name:'', wifi_password:'', ...settings};
  const listing = () => ({settings:{...state}, sources:Object.fromEntries(Object.keys(state).map(key => [key, 'saved'])), themes});
  element._hass = {callApi:async (method, url, body) => {
    if (method === 'POST') { sent.push(plain(body)); Object.assign(state, body.settings); return body.settings ? listing() : {saved:true}; }
    return listing();
  }};
  return {element, sent, root:element.shadowRoot};
}
const QUIET = {quiet_volume:30, quiet_start:'23:00', quiet_end:'07:00', quiet_voice:20};

test('quiet hours, voice and volume load and save on their own', async t => {
  const {element, sent, root} = panel(t, QUIET, {satellite:'', delay:40, joint:{media_id:'', enabled:false}, people:[]});
  await element.loadHousehold();
  assert.equal(root.querySelector('.household-status').textContent, 'Saved here.');
  const fields = root.querySelector('.quiet-form').elements;
  assert.equal(fields.namedItem('quiet_start').value, '23:00');
  assert.equal(fields.namedItem('quiet_volume').nextElementSibling.textContent, '30%');
  fields.namedItem('quiet_start').value = '22:00'; fields.namedItem('quiet_voice').value = '50';
  fields.namedItem('quiet_volume').value = '0';
  await element.saveQuiet();
  assert.deepEqual(sent, [{settings:{guest_tone:'home', quiet_volume:0, quiet_start:'22:00', quiet_end:'07:00', quiet_voice:50}}]);
  assert.match(root.querySelector('.quiet-status').textContent, /22:00 to 07:00/);
  assert.equal(fields.namedItem('quiet_volume').nextElementSibling.textContent, 'Unchanged');
  await element.saveHousehold();
  assert.ok(!Object.keys(sent[1].settings).some(key => key.startsWith('quiet')));
});

test('an older Declan only gets the settings it knows', async t => {
  const {element, sent, root} = panel(t, {quiet_volume:33}, {satellite:'', delay:20, people:[]});
  await element.loadHousehold();
  assert.ok([...root.querySelectorAll('.quiet-times-field')].every(field => field.hidden));
  assert.ok(root.querySelector('.joint-theme-form').hidden);
  await element.saveQuiet();
  assert.deepEqual(sent, [{settings:{guest_tone:'home', quiet_volume:33}}]);
});

test('the joint theme and the wait save', async t => {
  const {element, sent, root} = panel(t, QUIET, {satellite:'', delay:40, joint:{media_id:CLIP, enabled:false}, people:[]});
  await element.loadHousehold();
  const joint = root.querySelector('.joint-theme-form');
  assert.equal(joint.elements.namedItem('media_id').value, CLIP);
  joint.elements.namedItem('enabled').checked = true;
  await element.saveJointTheme();
  await element.tryTheme('joint', 'the joint theme');
  assert.equal(root.querySelector('.themes-status').textContent, 'Playing the joint theme.');
  const wait = root.querySelector('.theme-delay-form').elements.namedItem('delay');
  assert.equal(wait.value, '40');
  await element.saveThemeDelay();
  wait.value = '';
  await element.saveThemeDelay();
  assert.match(root.querySelector('.themes-status').textContent, /0 to 300/);
  assert.deepEqual(sent, [{save_joint_theme:{media_id:CLIP, enabled:true}}, {try_theme:'joint'}, {theme_delay:40}]);
});
