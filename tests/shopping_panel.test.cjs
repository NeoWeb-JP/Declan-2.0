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
  const {Event} = form.ownerDocument.defaultView;
  const type = (name, value) => {
    const field = root.querySelector(`[name="${name}"]`);
    field.value = value;
    field.dispatchEvent(new Event('input'));
  };
  assert.equal(root.querySelector('[name="edit-name"]').value, '<b>Milk</b>');
  type('edit-name', ' Oat  milk ');
  type('edit-aisle', 'Other');
  root.querySelector('[data-step="up"]').click();
  root.querySelector('[data-step="up"]').click();
  // Ticking something else meanwhile keeps what was typed.
  root.querySelector('[data-toggle="0123456789abcdef"]').click();
  await flush();
  assert.equal(root.querySelector('[name="edit-name"]').value, ' Oat  milk ');
  state.fail = true;
  root.querySelector('form.edit').dispatchEvent(new Event('submit', {cancelable: true}));
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'edit', id: '1123456789abcdef', name: 'Oat milk', quantity: '3', aisle: 'Other'});
  assert.ok(root.querySelector('form.edit'), 'a failed save stays open');
  assert.equal(root.querySelector('.error').textContent, 'Unknown aisle.');
  state.fail = false;
  type('edit-aisle', 'Dairy & Eggs');
  type('edit-quantity', '500g');
  root.querySelector('[data-step="down"]').click();
  root.querySelector('form.edit').dispatchEvent(new Event('submit', {cancelable: true}));
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'edit', id: '1123456789abcdef', name: 'Oat milk', quantity: '400g'});
  assert.equal(root.querySelector('form.edit'), null);
});

test('quantities show beside the item', async (t) => {
  const listing = structuredClone(LISTING);
  listing.items[0].quantity = '2';
  listing.items[1].quantity = '500g';
  const {root} = page(t, listing);
  await flush();
  assert.deepEqual([...root.querySelectorAll('.quantity')].map((q) => q.textContent), ['2 ×', '500g']);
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

test('categories can be added, edited and removed, keeping what was typed', async (t) => {
  const {window, root, calls, state} = page(t, LISTING);
  await flush();
  assert.equal(root.querySelector('.categories'), null);
  root.querySelector('[data-manage]').click();
  assert.deepEqual([...root.querySelectorAll('[data-edit-aisle]')].map((b) => b.dataset.editAisle), ['Fruit & Veg', 'Dairy & Eggs'], 'Other stays');
  const submit = async () => {
    root.querySelector('.new-category').dispatchEvent(new window.Event('submit', {cancelable: true}));
    await flush();
  };
  root.querySelector('input[name="category"]').value = ' Pasta  & Sauces ';
  root.querySelector('select[name="after"]').value = 'Fruit & Veg';
  state.fail = true;
  await submit();
  assert.deepEqual(calls.at(-1)[2], {action: 'add_aisle', aisle: 'Pasta & Sauces', after: 'Fruit & Veg'});
  assert.ok(root.querySelector('.error'));
  assert.equal(root.querySelector('input[name="category"]').value, ' Pasta  & Sauces ');
  assert.equal(root.querySelector('select[name="after"]').value, 'Fruit & Veg');
  state.fail = false;
  await submit();
  assert.equal(root.querySelector('input[name="category"]').value, '');
  root.querySelector('[data-edit-aisle="Dairy & Eggs"]').click();
  assert.equal(root.querySelector('[name="aisle-after"]').value, 'Fruit & Veg', 'starts where it is now');
  assert.deepEqual([...root.querySelectorAll('[name="aisle-after"] option')].map((o) => o.value), ['', 'Fruit & Veg']);
  for (const [name, value] of [['aisle-name', ' Fridge '], ['aisle-after', '']]) {
    const field = root.querySelector(`[name="${name}"]`);
    field.value = value;
    field.dispatchEvent(new window.Event('input'));
  }
  const save = async () => {
    root.querySelector('form.edit-category').dispatchEvent(new window.Event('submit', {cancelable: true}));
    await flush();
  };
  state.fail = true;
  await save();
  assert.deepEqual(calls.at(-1)[2], {action: 'edit_aisle', aisle: 'Dairy & Eggs', name: 'Fridge', after: ''});
  assert.equal(root.querySelector('[name="aisle-name"]').value, ' Fridge ', 'a failed save stays open');
  state.fail = false;
  await save();
  assert.equal(root.querySelector('form.edit-category'), null);
  root.querySelector('[data-edit-aisle="Fruit & Veg"]').click();
  let asked = '';
  window.confirm = (text) => { asked = text; return false; };
  const before = calls.length;
  root.querySelector('[data-remove-aisle="Fruit & Veg"]').click();
  assert.match(asked, /Its 1 item stays on the list/);
  assert.equal(calls.length, before, 'nothing happens without a yes');
  window.confirm = () => true;
  root.querySelector('[data-remove-aisle="Fruit & Veg"]').click();
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'remove_aisle', aisle: 'Fruit & Veg'});
});
