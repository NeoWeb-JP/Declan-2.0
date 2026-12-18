const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');
const source = readFileSync('custom_components/declan_two/frontend/panel.js', 'utf8');

test('offline players are hidden, except one already chosen, which is kept on save', async t => {
  const dom = new JSDOM('<!doctype html><body></body>', {runScripts:'outside-only', url:'http://localhost'});
  t.after(() => dom.window.close());
  dom.window.eval(source);
  const element = dom.window.document.createElement('declan-two-native-panel');
  const saved = [];
  element._hass = {callApi:async (method, url, body) => {
    if (method === 'POST') { saved.push(body); return {configured:true}; }
    return {configured:true, rooms:['kitchen', 'living room'], selected:{'living room':'media_player.lounge_old'}, players:[
      {entity_id:'media_player.lounge_old', name:'Lounge', area:'Living Room', state:'unavailable'},
      {entity_id:'media_player.lounge_new', name:'Lounge', area:'Living Room', state:'idle'},
      {entity_id:'switch.not_a_player', name:'Switch', area:'', state:'on'}]};
  }};
  await element.loadPlayers();
  const root = element.shadowRoot;
  const values = room => [...root.querySelector(`select[data-room="${room}"]`).options].map(option => option.value);
  assert.deepEqual(values('kitchen'), ['', 'media_player.lounge_new']);
  assert.deepEqual(values('living room'), ['', 'media_player.lounge_old', 'media_player.lounge_new']);
  assert.match(root.querySelector('select[data-room="living room"]').selectedOptions[0].textContent, /Unavailable/);
  root.querySelector('select[data-room="kitchen"]').value = 'media_player.lounge_new';
  await element.savePlayers();
  assert.deepEqual({...saved[0].rooms}, {kitchen:'media_player.lounge_new', 'living room':'media_player.lounge_old'});
});
