const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');

const source = readFileSync('custom_components/declan_two/frontend/recipe.js', 'utf8');
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

const PAGE = {room: 'Kitchen', step: -1, updated: 1, recipe: {
  name: 'Banana <b>Bread</b>', categories: [], servings: 'Serves 4', prep_time: '30 min', cook_time: '1 hr',
  total_time: '', total_minutes: 90, source: 'example.com', description: '', notes: 'Freezes well.',
  ingredients: ['For the loaf:', '3 bananas', '200g flour'], directions: ['Heat the oven.', 'Mix.', 'Bake 50 minutes.']}};

const LIST = {total: 3, complete: true, ready: true, screens: [{satellite: 'assist_satellite.kitchen_kiosk', area: 'Kitchen'}],
  recipes: [
    {uid: 'A-1', name: 'Banana Bread', categories: ['Baking'], rating: 4, favourite: true, total_minutes: 90, total_time: '1 hr 30 min', ingredients: 'bananas · flour'},
    {uid: 'B-2', name: 'Chicken <Curry>', categories: ['Dinner'], rating: 0, favourite: false, total_minutes: 25, total_time: '', ingredients: 'chicken · rice'},
    {uid: 'C-3', name: 'Flapjacks', categories: ['Baking'], rating: 3, favourite: false, total_minutes: null, total_time: '', ingredients: 'oats · syrup'},
  ]};

function page(t, payload) {
  const {window} = new JSDOM('<!doctype html><body></body>', {runScripts: 'outside-only', url: 'http://ha.local/declan-recipe'});
  t.after(() => window.close());
  window.eval(source);
  const calls = [];
  const state = {page: structuredClone(payload), fail: false, list: structuredClone(LIST)};
  const hass = {callApi: async (method, path, body) => {
    calls.push(JSON.parse(JSON.stringify([method, path, body ?? null])));
    if (state.fail) throw {body: {error: "Can't reach Declan."}};
    if (method === 'POST' && body.action === 'step') state.page.step = body.step;
    if (method === 'POST' && body.action === 'close') state.page = {recipe: null, step: -1, room: '', updated: 0};
    if (method === 'POST' && body.action === 'browse') return structuredClone(state.list);
    if (method === 'POST' && body.action === 'view') return {preview: structuredClone(PAGE.recipe)};
    if (method === 'POST' && body.action === 'cook') {
      state.page = {...structuredClone(PAGE), room: body.screen ? 'Kitchen' : ''};
      return {...structuredClone(state.page), shown: body.screen ? 'Kitchen' : ''};
    }
    return structuredClone(state.page);
  }};
  const panel = window.document.createElement('declan-recipe-panel');
  window.document.body.appendChild(panel);
  panel.hass = hass;
  return {panel, calls, state, root: panel.shadowRoot};
}

test('shows the recipe with headings, escapes text and starts on the ingredients', async (t) => {
  const {root} = page(t, PAGE);
  await flush();
  assert.ok(root.querySelector('h2').innerHTML.includes('&lt;b&gt;Bread&lt;/b&gt;'));
  assert.equal(root.querySelector('.room').textContent, 'Kitchen');
  assert.deepEqual([...root.querySelectorAll('.ingredients li')].map((li) => li.className), ['heading', '', '']);
  assert.equal(root.querySelector('.heading').textContent, 'For the loaf');
  assert.equal(root.querySelector('.where').textContent, 'Ingredients');
  assert.equal(root.querySelector('.step.current'), null);
  assert.ok(root.querySelector('.back').disabled);
  assert.equal(root.querySelector('.next').textContent, 'Start ›');
  assert.ok(root.textContent.includes('Freezes well.'));
});

test('next, back, tapping a step and done', async (t) => {
  const {root, calls} = page(t, PAGE);
  await flush();
  root.querySelector('.next').click();
  await flush();
  assert.deepEqual(calls.at(-1), ['POST', 'declan_two/recipe', {action: 'step', step: 0}]);
  assert.equal(root.querySelector('.step.current .text').textContent, 'Heat the oven.');
  assert.equal(root.querySelector('.where').textContent, 'Step 1 of 3');
  root.querySelector('[data-step="2"]').click();
  await flush();
  assert.ok(root.querySelector('.next').disabled, 'no next after the last step');
  assert.equal(root.querySelectorAll('.step.past').length, 2);
  root.querySelector('.back').click();
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'step', step: 1});
  root.querySelector('[data-close]').click();
  await flush();
  assert.deepEqual(calls.at(-2)[2], {action: 'close'});
  assert.deepEqual(calls.at(-1)[2], {action: 'browse'}, 'Done goes to the recipe list');
  assert.ok(root.querySelector('.empty').textContent.includes('No recipe open'));
});

test('follows voice changes and says when Declan is unreachable', async (t) => {
  const {panel, root, state} = page(t, PAGE);
  await flush();
  state.page.step = 1;
  await panel._load();
  assert.equal(root.querySelector('.step.current .text').textContent, 'Mix.');
  state.fail = true;
  await panel._load();
  assert.equal(root.querySelector('.error').textContent, "Can't reach Declan.");
  assert.equal(root.querySelector('.step.current .text').textContent, 'Mix.', 'the last recipe stays up');
});

test('nothing open', async (t) => {
  const {root} = page(t, {recipe: null, step: -1, room: '', updated: 0});
  await flush();
  assert.ok(root.querySelector('.empty').textContent.includes('No recipe open'));
});

const names = (root) => [...root.querySelectorAll('.card .name')].map((el) => el.textContent.trim());
const typeInto = (root, selector, value, kind = 'input') => {
  const element = root.querySelector(selector);
  if (element.type === 'checkbox') element.checked = value; else element.value = value;
  element.dispatchEvent(new element.ownerDocument.defaultView.Event(kind));
};

test('nothing open: every recipe is listed, and search, category, favourites and quick filter it', async (t) => {
  const {root, calls} = page(t, {recipe: null, step: -1, room: '', updated: 0});
  await flush(); await flush();
  assert.deepEqual(calls[1], ['POST', 'declan_two/recipe', {action: 'browse'}]);
  assert.deepEqual(names(root), ['♥ Banana Bread', 'Chicken <Curry>', 'Flapjacks']);
  assert.ok(root.querySelector('.cards').innerHTML.includes('Chicken &lt;Curry&gt;'));
  assert.equal(root.querySelector('.count').textContent, '3 recipes');
  typeInto(root, '.search', 'rice');
  assert.deepEqual(names(root), ['Chicken <Curry>'], 'ingredients are searched');
  assert.equal(root.querySelector('.count').textContent, '1 of 3');
  typeInto(root, '.search', '');
  typeInto(root, '.category', 'Baking', 'change');
  assert.deepEqual(names(root), ['♥ Banana Bread', 'Flapjacks']);
  typeInto(root, '.favourites', true, 'change');
  assert.deepEqual(names(root), ['♥ Banana Bread']);
  typeInto(root, '.favourites', false, 'change');
  typeInto(root, '.category', '', 'change');
  typeInto(root, '.quick', true, 'change');
  assert.deepEqual(names(root), ['Chicken <Curry>']);
  typeInto(root, '.search', 'zzz');
  assert.ok(root.querySelector('.none').textContent.includes('Nothing matches'));
});

test('a recipe from the list: look at it, then cook it here or on a kiosk', async (t) => {
  const {root, calls} = page(t, {recipe: null, step: -1, room: '', updated: 0});
  await flush(); await flush();
  root.querySelector('[data-uid="A-1"]').click();
  await flush();
  assert.deepEqual(calls.at(-1), ['POST', 'declan_two/recipe', {action: 'view', uid: 'A-1'}]);
  assert.ok(root.querySelector('h2').innerHTML.includes('Banana &lt;b&gt;Bread'));
  assert.equal(root.querySelectorAll('.step.current').length, 0, 'a preview has no current step');
  assert.deepEqual([...root.querySelectorAll('.cook')].map((b) => b.textContent), ['Cook here', 'On the Kitchen screen']);
  root.querySelector('.to-list').click();
  await flush();
  assert.equal(names(root).length, 3, 'back to the list without asking again');
  assert.equal(calls.filter((call) => call[2] && call[2].action === 'browse').length, 1);
  root.querySelector('[data-uid="A-1"]').click();
  await flush();
  root.querySelector('[data-screen="assist_satellite.kitchen_kiosk"]').click();
  await flush();
  assert.deepEqual(calls.at(-1)[2], {action: 'cook', uid: 'A-1', screen: 'assist_satellite.kitchen_kiosk'});
  assert.equal(root.querySelector('.notice').textContent, 'Up on the Kitchen screen.');
  assert.equal(root.querySelector('.where').textContent, 'Ingredients');
  assert.equal(root.querySelector('h1').textContent, 'Recipe');
});

test('All recipes from an open recipe, and a voice-opened recipe takes over only when nothing was open', async (t) => {
  const {panel, root, state} = page(t, PAGE);
  await flush();
  root.querySelector('header .recipes').click();
  await flush();
  assert.equal(names(root).length, 3);
  state.page.step = 2;
  await panel._load();
  assert.equal(names(root).length, 3, 'chose to browse: a step change elsewhere leaves the list up');
  const other = page(t, {recipe: null, step: -1, room: '', updated: 0});
  await flush(); await flush();
  other.state.page = structuredClone(PAGE);
  await other.panel._load();
  assert.equal(other.root.querySelector('h1').textContent, 'Recipe', '"show me the banana bread recipe" opens it');
});

test('an older Paprika integration lists only the first 50 and says so; a failed list can be retried', async (t) => {
  const {panel, root, state, calls} = page(t, {recipe: null, step: -1, room: '', updated: 0});
  state.list = {...LIST, total: 80, complete: false};
  await flush(); await flush();
  assert.ok(root.querySelector('.note').textContent.includes('Update the Paprika integration'));
  state.fail = true;
  await panel._loadList(true);
  assert.equal(root.querySelector('.error').textContent, "Can't reach Declan.");
  assert.equal(names(root).length, 3, 'the last list stays up');
  assert.deepEqual(calls.at(-1)[2], {action: 'browse', fresh: true});
});
