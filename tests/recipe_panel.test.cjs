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

function page(t, payload) {
  const {window} = new JSDOM('<!doctype html><body></body>', {runScripts: 'outside-only', url: 'http://ha.local/declan-recipe'});
  t.after(() => window.close());
  window.eval(source);
  const calls = [];
  const state = {page: structuredClone(payload), fail: false};
  const hass = {callApi: async (method, path, body) => {
    calls.push(JSON.parse(JSON.stringify([method, path, body ?? null])));
    if (state.fail) throw {body: {error: "Can't reach Declan."}};
    if (method === 'POST' && body.action === 'step') state.page.step = body.step;
    if (method === 'POST' && body.action === 'close') state.page = {recipe: null, step: -1, room: '', updated: 0};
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
  assert.deepEqual(calls.at(-1)[2], {action: 'close'});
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
