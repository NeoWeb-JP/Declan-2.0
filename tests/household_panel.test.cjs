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
  return {element, sent, state, root:element.shadowRoot, document:dom.window.document};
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
  assert.match(root.querySelector('.themes-status').textContent, /0 to 120/);
  assert.deepEqual(sent, [{save_joint_theme:{media_id:CLIP, enabled:true}}, {try_theme:'joint'}, {theme_delay:40}]);
});

test('a person can skip the joint theme, play in Guest mode, and shows the last arrival', async t => {
  const person = {person:'person.sian', name:'Sian', media_id:CLIP, enabled:true, home:false, played_at:null};
  const {element, sent, root} = panel(t, QUIET, {satellite:'', delay:40, joint:{media_id:'', enabled:false}, people:[
    {...person, together:true, guest:false, note:"Didn't play: it was quiet hours.", note_at:1800000000}, person]});
  await element.loadHousehold();
  const [row, older] = root.querySelectorAll('.theme-row');
  assert.match(row.querySelector('.theme-last').textContent, /^Last arrival \(.+\): Didn't play: it was quiet hours\.$/);
  assert.equal(older.querySelector('.theme-last'), null);
  assert.equal(older.querySelector('[name=guest]'), null);
  row.querySelector('[name=together]').checked = false; row.querySelector('[name=guest]').checked = true;
  for (const form of [row, older]) form.dispatchEvent(new (root.ownerDocument.defaultView.Event)('submit', {cancelable:true}));
  await flush();
  const base = {person:'person.sian', media_id:CLIP, enabled:true};
  assert.deepEqual(sent, [{save_theme:{...base, together:false, guest:true}}, {save_theme:base}]);
});

const flush = () => new Promise(resolve => setTimeout(resolve, 0));

test('weekend hours and rooms with their own volume', async t => {
  const {element, sent, root, document} = panel(t, {...QUIET, quiet_weekend:false, quiet_weekend_start:'00:00', quiet_weekend_end:'09:00',
    quiet_rooms:{'number.old_assistant_volume':12}}, {satellite:'', delay:40, joint:{media_id:'', enabled:false}, people:[]});
  document.body.append(element);
  Object.assign(element._hass, {states:{'number.k1_assistant_volume':{attributes:{friendly_name:'K1 Assistant volume'}},
    'number.k2_assistant_volume':{attributes:{friendly_name:'Study Assistant volume'}}, 'number.other':{attributes:{}}},
    entities:{'number.k1_assistant_volume':{device_id:'d1'}}, devices:{d1:{area_id:'kitchen'}}, areas:{kitchen:{name:'Kitchen'}}});
  await element.loadHousehold();
  const rows = [...root.querySelectorAll('.quiet-room')];
  assert.deepEqual(rows.map(row => row.querySelector('label').textContent.trim()), ['Kitchen', 'Study', 'number.old_assistant_volume (not found)']);
  assert.ok(rows[0].querySelector('.personality-row').hidden);
  const weekend = root.querySelector('.quiet-form').elements.namedItem('quiet_weekend');
  assert.ok(root.querySelector('.quiet-weekend-times').hidden);
  weekend.checked = true;
  rows[0].querySelector('input[type=checkbox]').checked = true;
  rows[0].querySelector('input[type=range]').value = '5';
  element.showQuietLevels();
  assert.ok(!root.querySelector('.quiet-weekend-times').hidden);
  assert.ok(!rows[0].querySelector('.personality-row').hidden);
  await element.saveQuiet();
  assert.equal(sent[0].settings.quiet_weekend, true);
  assert.deepEqual(sent[0].settings.quiet_rooms, {'number.k1_assistant_volume':5, 'number.old_assistant_volume':12});
  assert.match(root.querySelector('.quiet-status').textContent, /Friday and Saturday nights: 00:00 to 09:00/);
});

test('guest welcome saves with the household settings and can be said now', async t => {
  const {element, sent, root} = panel(t, {...QUIET, guest_welcome:true}, {satellite:'', delay:40, people:[]});
  await element.loadHousehold();
  const box = root.querySelector('.household-form').elements.namedItem('guest_welcome');
  assert.ok(box.checked);
  box.checked = false;
  await element.saveHousehold();
  assert.equal(sent[0].settings.guest_welcome, false);
  await element.sayGuestWelcome();
  assert.deepEqual(sent[1], {say_guest_welcome:true});
});

test('a clip can be chosen from Home Assistant media', async t => {
  const person = {person:'person.a', name:'A', media_id:'', enabled:false, home:true};
  const {element, sent, root, document} = panel(t, QUIET, {satellite:'', delay:40, joint:{media_id:'', enabled:false}, people:[person]});
  document.body.append(element);
  const asked = [];
  element._hass.callWS = async message => {
    asked.push(message.media_content_id);
    if (message.media_content_id === 'media-source://media_source') return {children:[
      {title:'themes', can_expand:true, media_content_id:'media-source://media_source/local/themes', media_content_type:''},
      {title:'photo.jpg', can_expand:false, media_content_id:'x', media_content_type:'image/jpeg'}]};
    return {children:[{title:'together.mp3', can_expand:false, media_content_id:CLIP, media_content_type:'audio/mpeg'}]};
  };
  await element.loadHousehold();
  assert.equal(root.querySelectorAll('.clip-choose').length, 2);
  const row = root.querySelector('.theme-row');
  const names = () => [...row.querySelectorAll('.clip-picker li button')].map(button => button.textContent);
  row.querySelector('.clip-choose').click(); await flush();
  assert.deepEqual(names(), ['themes ›']);
  row.querySelector('.clip-picker li button').click(); await flush();
  assert.deepEqual(names(), ['together.mp3']);
  row.querySelector('.clip-picker li button').click(); await flush();
  assert.equal(row.querySelector('input[type=text]').value, CLIP);
  assert.ok(row.querySelector('.clip-picker').hidden);
  assert.deepEqual(sent, []);
  element._hass.callWS = async () => { throw new Error('no'); };
  row.querySelector('.clip-choose').click(); await flush();
  assert.match(row.querySelector('.clip-picker').textContent, /still paste/);
  assert.equal(asked.length, 2);
});

test('quiet time and the calendar mute can be seen and changed', async t => {
  const {element, sent, root} = panel(t, QUIET, {satellite:'', delay:40, people:[]});
  const later = Date.now() / 1000 + 3 * 86400;
  const api = element._hass.callApi;
  element._hass.callApi = async (method, url, body) => {
    const reply = await api(method, url, body);
    if (body?.quiet_now) return {said:'', quiet_now:{on:body.quiet_now === 'on', changes_at:later, changed:body.quiet_now === 'on'}};
    if (body && 'calendar_mute' in body) return {said:'', calendar_mute:{until:body.calendar_mute ? later : null}};
    return {...reply, quiet_now:{on:false, changes_at:later, changed:false}, calendar_mute:{until:null}};
  };
  await element.loadHousehold();
  assert.match(root.querySelector('.quiet-now-status').textContent, /^Not quiet now. Quiet time starts at .+ on /);
  assert.ok(root.querySelector('.quiet-now-off').hidden && root.querySelector('.quiet-now-normal').hidden);
  await element.changeQuietNow('on');
  assert.match(root.querySelector('.quiet-now-status').textContent, /quiet time now, until/);
  assert.ok(root.querySelector('.quiet-now-on').hidden && !root.querySelector('.quiet-now-off').hidden);
  assert.ok(root.querySelector('.calendar-mute-off').hidden);
  await element.changeCalendarMute('tonight');
  assert.match(root.querySelector('.calendar-mute-status').textContent, /muted until/);
  await element.changeCalendarMute(0);
  assert.match(root.querySelector('.calendar-mute-status').textContent, /not muted/);
  assert.deepEqual(sent, [{quiet_now:'on'}, {calendar_mute:'tonight'}, {calendar_mute:0}]);
  element.renderQuietNow(undefined); element.renderCalendarMute(undefined);
  assert.ok(root.querySelector('.quiet-now').hidden && root.querySelector('.calendar-mute').hidden);
});

test('the import preview is laid out on separate lines', async t => {
  const {element, root} = panel(t, QUIET, {satellite:'', delay:40, people:[]});
  element._hass.callApi = async () => ({expected:'x', settings:{A:'b'}, learning_count:2, replaces_learning:false, notice:'Check it.'});
  Object.defineProperty(root.querySelector('.settings-import-file'), 'files', {value:[{size:10, text:async () => '{}'}]});
  await element.previewSettingsImport();
  const text = root.querySelector('.settings-import-summary').textContent;
  assert.ok(!text.includes('\\n'));
  assert.match(text, /^Settings to import:\n\{[^]+\nLearned intentions: 2 \(existing learning retained\)\nCheck it\.$/);
});
