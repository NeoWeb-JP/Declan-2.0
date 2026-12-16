const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');

const source = readFileSync('custom_components/declan_two/frontend/shopping.js', 'utf8');
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

function page(t, listing) {
  const {window} = new JSDOM('<!doctype html><body></body>', {runScripts: 'outside-only', url: 'http://ha.local/declan-shopping'});
  t.after(() => window.close());
  window.confirm = () => true;
  window.eval(source);
  const calls = [];
  const state = {listing: structuredClone(listing), fail: false};
  const hass = {callApi: async (method, path, body) => {
    calls.push(JSON.parse(JSON.stringify([method, path, body ?? null])));
    if (state.fail) throw {body: {error: 'Unknown aisle.'}};
    if (method === 'POST' && body.action === 'done') {
      state.listing.items.find((item) => item.id === body.id).done = body.done;
    }
    if (method === 'POST' && body.action === 'clear_done') state.listing.items = state.listing.items.filter((item) => !item.done);
    if (method === 'POST' && body.action === 'add') {
      for (const name of body.names) state.listing.items.push({id: 'ffffffffffffff0' + state.listing.items.length, name, aisle: 'Other', done: false, added_by: ''});
    }
    return structuredClone(state.listing);
  }};
  const panel = window.document.createElement('declan-shopping-panel');
  window.document.body.appendChild(panel);
  panel.hass = hass;
  return {window, panel, calls, state, root: panel.shadowRoot};
}

const LISTING = {aisles: ['Fruit & Veg', 'Dairy & Eggs', 'Other'], revision: 1, items: [
  {id: '0123456789abcdef', name: 'Bananas', aisle: 'Fruit & Veg', done: false, added_by: 'Edd'},
  {id: '1123456789abcdef', name: '<b>Milk</b>', aisle: 'Dairy & Eggs', done: false, added_by: ''},
  {id: '2123456789abcdef', name: 'Bread', aisle: 'Other', done: true, added_by: ''},
]};

test('groups by aisle, ticks into the basket and clears it', async (t) => {
  const {root, calls} = page(t, LISTING);
  await flush();
  assert.deepEqual([...root.querySelectorAll('section h2')].map((h) => h.textContent), ['Fruit & Veg', 'Dairy & Eggs', 'In the basket (1)']);
  assert.equal(root.querySelector('.count').textContent, '2 to get');
  assert.ok(root.innerHTML.includes('&lt;b&gt;Milk&lt;/b&gt;'), 'names are escaped');
  root.querySelector('[data-toggle="0123456789abcdef"]').click();
  await flush();
  assert.deepEqual(calls.at(-1), ['POST', 'declan_two/shopping', {action: 'done', id: '0123456789abcdef', done: true}]);
  assert.equal(root.querySelector('.count').textContent, '1 to get');
  assert.equal(root.querySelector('.basket h2').textContent, 'In the basket (2)');
  root.querySelector('[data-clear]').click();
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'clear_done'});
  assert.equal(root.querySelector('.basket'), null);
});

test('adds several items at once and moves one to another aisle', async (t) => {
  const {root, calls, state} = page(t, LISTING);
  await flush();
  const form = root.querySelector('form');
  form.elements.namedItem('item').value = 'eggs, rice ,  ';
  form.dispatchEvent(new form.ownerDocument.defaultView.Event('submit', {cancelable: true}));
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'add', names: ['eggs', 'rice']});
  root.querySelector('[data-edit="1123456789abcdef"]').click();
  const select = root.querySelector('[data-move="1123456789abcdef"]');
  assert.ok(select, 'the aisle menu opens');
  select.value = 'Other';
  state.fail = true;
  select.dispatchEvent(new select.ownerDocument.defaultView.Event('change'));
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'move', id: '1123456789abcdef', aisle: 'Other'});
  assert.equal(root.querySelector('.error').textContent, 'Unknown aisle.');
});

test('a long pasted list goes in batches of 20 even when form lookups fail', async (t) => {
  const {root, calls, state} = page(t, LISTING);
  await flush();
  const form = root.querySelector('form');
  // Chrome 159 (16 Dec 2026): form.elements came back without the box's value, so Add did nothing.
  Object.defineProperty(form, 'elements', {value: {namedItem: () => ({})}});
  const names = Array.from({length: 46}, (_, index) => `Item ${index + 1}`);
  const input = root.querySelector('input[name="item"]');
  assert.equal(input.getAttribute('maxlength'), '4000');
  input.value = [...names, 'Item 1'].join(', ');
  form.dispatchEvent(new form.ownerDocument.defaultView.Event('submit', {cancelable: true}));
  for (let wait = 0; wait < 10; wait++) await flush();
  const adds = calls.filter((call) => call[0] === 'POST').map((call) => call[2].names);
  assert.deepEqual(adds.map((batch) => batch.length), [20, 20, 6]);
  assert.deepEqual(adds.flat(), names, 'every item once, in order');
  assert.equal(state.listing.items.filter((item) => !item.done).length, 2 + 46);
  assert.equal(root.querySelector('input[name="item"]').value, '');
});
