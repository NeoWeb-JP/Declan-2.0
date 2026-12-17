const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');
const source = readFileSync('custom_components/declan_two/frontend/panel.js', 'utf8');

test('AI model prices load and custom model changes require fresh prices', async t => {
  const profile = {model:'custom-model', input_usd_per_million:'1.25', output_usd_per_million:'4.75',
    reasoning_effort:'', status:'deprecated', retire_on:'2099-01-01'};
  const settings = {enabled:true, model:'custom-model', model_config:profile, monthly_budget_usd:'5.00',
    request_ceiling_usd:'0.05', max_actions:3, allowed_domains:['light']};
  const {element, root, calls} = panel(t, {key_configured:true, settings});
  await element.loadAISettings();
  const form = root.querySelector('.ai-settings-form');
  assert.equal(form.elements.namedItem('model').value, 'custom-model');
  assert.equal(form.elements.namedItem('input_usd_per_million').value, '1.25');
  assert.match(root.querySelector('.ai-model-notice').textContent, /deprecated/);
  form.elements.namedItem('model').value = 'new-model';
  form.elements.namedItem('model').dispatchEvent(new element.ownerDocument.defaultView.Event('input'));
  assert.equal(form.elements.namedItem('input_usd_per_million').value, '');
  assert.equal(form.elements.namedItem('output_usd_per_million').value, '');
  assert.equal(form.elements.namedItem('reasoning_effort').value, '');
  assert.equal(form.elements.namedItem('retire_on').value, '');
  form.elements.namedItem('input_usd_per_million').value = '2.5';
  form.elements.namedItem('output_usd_per_million').value = '7.5';
  element._hass.callApi = async (...args) => {calls.push(args); return {settings:args[2].settings};};
  await element.saveAISettings();
  const saved = calls.find(args => args[0] === 'POST')[2].settings;
  assert.deepEqual(JSON.parse(JSON.stringify(saved.model_config)), {model:'new-model',
    input_usd_per_million:'2.5', output_usd_per_million:'7.5', reasoning_effort:'', status:'active', retire_on:''});
  assert.doesNotMatch(root.querySelector('.ai-model-notice').textContent, /deprecated|retired|Model changed/);
});

test('AI retired model remains editable and can be disabled', async t => {
  const settings = {enabled:true, model:'custom-model', monthly_budget_usd:'5.00',
    request_ceiling_usd:'0.05', max_actions:3, allowed_domains:['light'], model_config:{
      model:'custom-model', input_usd_per_million:'1', output_usd_per_million:'2',
      reasoning_effort:'', status:'active', retire_on:'2000-01-01'}};
  const {element, root, calls} = panel(t, {key_configured:true, settings});
  await element.loadAISettings();
  assert.match(root.querySelector('.ai-model-notice').textContent, /AI requests are blocked/);
  root.querySelector('[name="enabled"]').checked = false;
  await element.saveAISettings();
  assert.equal(calls.find(args => args[0] === 'POST')[2].settings.enabled, false);
});

test('AI settings explains the cover restriction and directs users to Home Assistant', t => {
  const {root} = panel(t, {});
  const policy = root.querySelector('.settings-section--ai').textContent;
  assert.match(policy, /AI cannot directly run scripts or garage\/gate controls/);
  assert.match(policy, /Use Home Assistant directly for these covers/);
  assert.match(policy, /saying yes to AI does not authorise them/);
});

test('AI settings displays remaining budget and exhausted reservation capacity', async t => {
  const fixture = panel(t, {key_configured:true, month_usage_micro_usd:4980000,
    settings:{enabled:true, model:'gpt-5-mini', monthly_budget_usd:'5.00', request_ceiling_usd:'0.05', allowed_domains:['light']}});
  await fixture.element.loadAISettings();
  assert.match(fixture.root.querySelector('.ai-usage').textContent, /\$0\.02 remaining/);
  assert.match(fixture.root.querySelector('.ai-usage').textContent, /Budget exhausted/);
});

test('AI settings does not fabricate budget data when usage is missing', async t => {
  const fixture = panel(t, {key_configured:true,
    settings:{enabled:true, model:'gpt-5-mini', monthly_budget_usd:'5.00', request_ceiling_usd:'0.05', allowed_domains:['light']}});
  await fixture.element.loadAISettings();
  assert.match(fixture.root.querySelector('.ai-usage').textContent, /information is unavailable/);
});

function panel(t, response) {
  const dom = new JSDOM('<!doctype html><body></body>', {runScripts:'outside-only', url:'http://localhost'});
  t.after(() => dom.window.close());
  dom.window.eval(source);
  const element = dom.window.document.createElement('declan-two-native-panel');
  const calls = [];
  element._hass = {callApi:async (...args) => {
    calls.push(args);
    if (response instanceof Error) throw response;
    return response;
  }};
  return {element, root:element.shadowRoot, calls};
}
function report() {
  return {read_only:true, generated_at:'2026-11-16T11:00:00Z', gaps:[],
    summary:{scripts:1, automations:0, entities:1, error:1, warning:0, unverified:0},
    routines:[{entity_id:'script.dinner', name:'<img src=x onerror=alert(1)>', state:'off',
      fingerprint:'a'.repeat(64), reviewed:false,
      dependencies:[{kind:'entity',id:'light.dining'}],
      findings:[{severity:'error',code:'missing_entity',path:'config.sequence[0]',recommendation:'Review light.dining in HA.'}],
      executions:[{run_id:'abc',status:'failed',start:'2026-11-16',last_step:'sequence/0'}]}],
    entities:[{entity_id:'light.dining',name:'Dining',state:'unavailable'}]};
}

function responseProfile() {
  return Object.fromEntries(['requested', 'completed', 'failure'].map(phase => [phase,
    Object.fromEntries(['sass', 'guest'].map(mode => [mode,
      {default: phase === 'requested' ? [`${mode} response <img src=x>`] : [], start: [], end: [], toggle: []}]))]));
}

test('History lists the last week of requests with who spoke and teaches by turn', async t => {
  const {element, root, calls} = panel(t, {});
  const now = new Date().toISOString();
  const old = new Date(Date.now() - 9 * 24 * 60 * 60 * 1000).toISOString();
  element._hass.callApi = async (...args) => {
    calls.push(args);
    if (args[0] === 'POST') return {saved:true};
    if (args[1] === 'declan_two/history') return {turns:[
      {id:77, created_at:now, speaker:'Jaco', message:'office light on it', reply:'Could you say it another way?'},
      {id:78, created_at:now, speaker:'', message:'typed request', reply:''},
      {id:79, created_at:old, message:'too old', reply:'x'}], next:null};
    throw new Error('unexpected ' + args[1]);
  };
  await element.loadTimeline();
  assert.equal(root.querySelectorAll('.timeline-entry').length, 2);
  assert.ok(calls.every(args => !String(args[1]).includes('voice-review') && !String(args[1]).includes('recording_ids')));
  const cards = [...root.querySelectorAll('.timeline-row')];
  assert.match(root.querySelector('.timeline-entry summary').textContent, /office light on it · Jaco/);
  assert.match(cards[0].textContent, /Could you say it another way/);
  assert.match(cards[0].textContent, /Training phrase: office light on it/);
  assert.match(cards[1].textContent, /No response was saved/);
  const form = cards[0].querySelector('.training-form');
  const input = form.querySelector('input');
  assert.equal(input.disabled, false);
  assert.equal(input.maxLength, 120);
  input.value = 'turn office light on';
  form.querySelector('button').click();
  await new Promise(resolve => setImmediate(resolve));
  const post = calls.find(args => args[0] === 'POST');
  assert.equal(post[1], 'declan_two/management/intents');
  assert.deepEqual(JSON.parse(JSON.stringify(post[2])), {turn_id:77, target:'turn office light on'});
  assert.match(cards[0].textContent, /Command learned/);
  assert.match(root.querySelector('.timeline-status').textContent, /2 interactions/);
});

test('a History failure is visible and the next refresh recovers', async t => {
  const {element, root} = panel(t, {});
  let failed = true;
  element._hass.callApi = async (method, path) => {
    if (failed) throw new Error('Backend offline');
    return {turns:[], next:null};
  };
  await element.loadTimeline();
  assert.match(root.querySelector('.timeline-status').textContent, /Could not load History/);
  failed = false;
  await element.loadTimeline();
  assert.match(root.querySelector('.timeline-list').textContent, /Nothing from the last 7 days/);
  assert.match(root.querySelector('.timeline-status').textContent, /0 interactions/);
});

test('voice retry waits for the spoken prompt and cancellation prevents a late restart', async t => {
  const {element, root} = panel(t, {reply:'Could you say it another way?',session_id:'retry',continue_conversation:true});
  Object.defineProperty(element,'isConnected',{value:true});
  const win = element.ownerDocument.defaultView;
  let utterance;
  win.SpeechSynthesisUtterance = class {constructor(text) {this.text = text;}};
  win.speechSynthesis = {speak(value){utterance=value;},cancel(){}};
  let restarts = 0;
  element.startMicrophone = async options => {assert.equal(options.followUp,true); restarts++;};
  root.querySelector('#native-chat-input').value = 'office light on it';
  element._voiceTranscript = 'office light on it';
  await element.sendChat();
  assert.equal(restarts,0);
  assert.equal(utterance.text,'Could you say it another way?');
  utterance.onend();
  assert.equal(restarts,1);
  element.cancelMicrophone();
  utterance.onend();
  assert.equal(restarts,1);
});

test('a silent follow-up closes the microphone after ten seconds without sending a command', async t => {
  const {element, root, calls} = panel(t, {});
  Object.defineProperty(element,'isConnected',{value:true});
  const win = element.ownerDocument.defaultView;
  let stopped=0, closed=0, expiry;
  win.setTimeout = (callback, milliseconds) => {assert.equal(milliseconds,10000); expiry=callback; return 1;};
  win.clearTimeout = () => {};
  Object.defineProperty(win.navigator,'mediaDevices',{value:{getUserMedia:async () => ({getTracks:() => [{stop(){stopped++;}}]})}});
  win.AudioContext = class {
    destination = {};
    resume = async () => {};
    close = async () => {closed++;};
    createMediaStreamSource = () => ({connect(){},disconnect(){}});
    createScriptProcessor = () => ({connect(){},disconnect(){}});
  };
  await element.startMicrophone({followUp:true});
  assert.equal(root.querySelector('.mic-stop').textContent,'Stop listening');
  expiry();
  assert.equal(stopped,1);
  assert.equal(closed,1);
  assert.equal(element._micStream,null);
  assert.equal(calls.length,0);
  assert.match(root.querySelector('.mic-status').textContent,/No response received/);
});

test('routine response editor safely edits adds deletes and saves only the selected routine', async t => {
  const {element, root, calls} = panel(t, {});
  const data = responseProfile();
  element._hass.callApi = async (...args) => {
    calls.push(args);
    if (args[0] === 'GET') return {routines: [{entity_id:'script.morning', name:'Morning <img src=x>'}]};
    return args[2].profile ? {saved:true, expected:'b'.repeat(64)} : {profile:data, expected:'a'.repeat(64)};
  };
  await element.loadResponseRoutines();
  root.querySelector('.responses-routine').value = 'script.morning';
  await element.chooseResponseRoutine();
  assert.equal(root.querySelector('.responses-editor img'), null);
  assert.ok([...root.querySelectorAll('.responses-editor details')].every(row => !row.open));
  const input = root.querySelector('.responses-editor textarea');
  input.value = 'Edited sass'; input.dispatchEvent(new input.ownerDocument.defaultView.Event('input'));
  const tone = input.closest('details');
  [...tone.querySelectorAll('button')].find(button => button.textContent === 'Add response').click();
  const added = [...tone.querySelectorAll('textarea:not(.responses-bulk-input)')].at(-1);
  added.value = 'Added sass'; added.dispatchEvent(new added.ownerDocument.defaultView.Event('input'));
  tone.querySelector('button').click();
  await element.saveResponses();
  const payload = calls.at(-1)[2];
  assert.equal(payload.entity_id, 'script.morning');
  assert.deepEqual([...payload.profile.requested.sass.default], ['Added sass']);
  assert.deepEqual([...payload.profile.requested.guest.default], ['guest response <img src=x>']);
  assert.match(root.querySelector('.responses-status').textContent, /saved/);
  assert.equal(element._responsesDirty, false);
  const secondEdit = root.querySelector('.responses-editor textarea');
  secondEdit.value = 'Second edit after saving';
  secondEdit.dispatchEvent(new secondEdit.ownerDocument.defaultView.Event('input'));
  await element.saveResponses();
  assert.equal(calls.at(-1)[2].profile.requested.sass.default[0], 'Second edit after saving');
});

test('bulk response paste appends individual editable lines only to the selected tone and action', async t => {
  const {element, root, calls} = panel(t, {saved:true, expected:'b'.repeat(64)});
  element._responseProfile = responseProfile(); element._responseEntity = 'script.morning'; element._responseExpected = 'a'.repeat(64);
  element.renderResponseEditor();
  const bulk = root.querySelector('.responses-bulk-input'); const tone = bulk.closest('details').parentElement;
  tone.querySelector('select').value = 'end';
  bulk.value = JSON.stringify(['First line, with a comma.', 'A "quoted" response', ' First line, with a comma. ', '<img src=x>']);
  tone.querySelector('.responses-import').click();
  assert.deepEqual([...element._responseProfile.requested.sass.end], ['First line, with a comma.', 'A "quoted" response', '<img src=x>']);
  assert.equal(element._responseProfile.requested.sass.default.length, 1);
  assert.equal(element._responseProfile.requested.guest.end.length, 0);
  assert.equal(tone.querySelectorAll('textarea:not(.responses-bulk-input)').length, 3);
  assert.equal(root.querySelector('.responses-editor img'), null);
  assert.match(tone.querySelector('.responses-import-status').textContent, /3 responses added to end. 1 duplicates skipped/);
  assert.equal(calls.length, 0);
  await element.saveResponses();
  assert.equal(calls.at(-1)[2].profile.requested.sass.end.length, 3);
});

test('bulk paste accepts brace lists and skips existing responses without losing edits', async t => {
  const {element, root} = panel(t, {});
  element._responseProfile = responseProfile(); element.renderResponseEditor();
  const bulk = root.querySelector('.responses-bulk-input'); const tone = bulk.closest('details').parentElement;
  bulk.value = '{"sass response <img src=x>", "New response", "New response"}';
  tone.querySelector('.responses-import').click();
  assert.deepEqual([...element._responseProfile.requested.sass.default], ['sass response <img src=x>', 'New response']);
  assert.match(tone.querySelector('.responses-import-status').textContent, /1 responses added.*2 duplicates skipped/);
  assert.equal(element._responsesDirty, true);
  assert.equal(bulk.value, '');
});

test('invalid bulk imports are atomic, preserve pasted text and make no server calls', async t => {
  const {element, root, calls} = panel(t, {});
  element._responseProfile = responseProfile(); element.renderResponseEditor();
  const before = JSON.stringify(element._responseProfile);
  const bulk = root.querySelector('.responses-bulk-input'); const tone = bulk.closest('details').parentElement;
  for (const source of ['not json', '{"key":"value"}', '[]', '[1]', '["valid", " "]', '["x", null]', JSON.stringify(['x'.repeat(1001)]), JSON.stringify(['bad\u0000text']), JSON.stringify(Array.from({length:100}, (_, i) => `new ${i}`))]) {
    bulk.value = source; tone.querySelector('.responses-import').click();
    assert.equal(JSON.stringify(element._responseProfile), before);
    assert.equal(bulk.value, source);
    assert.equal(Boolean(element._responsesDirty), false);
    assert.ok(tone.querySelector('.responses-import-status').textContent.length);
  }
  assert.equal(calls.length, 0);
});

test('response save failure retains edits and permits retry; blank lists are valid', async t => {
  const {element, root} = panel(t, {});
  element._responseEntity = 'script.morning';
  element._responseExpected = 'a'.repeat(64);
  element._responseProfile = responseProfile();
  element._responseProfile.requested.sass.default = [];
  element._responsesDirty = true;
  element.renderResponseEditor();
  element._hass.callApi = async () => { throw {body:{error:'Responses changed elsewhere. Reload before saving.'}}; };
  await element.saveResponses();
  assert.match(root.querySelector('.responses-status').textContent, /changed elsewhere/);
  assert.equal(element._responsesDirty, true);
  assert.equal(root.querySelector('.responses-save').disabled, false);
  assert.equal(element._responseProfile.requested.sass.default.length, 0);
});

test('response editor prevents a routine switch with unsaved edits and blocks duplicate loads', async t => {
  const {element, root, calls} = panel(t, {});
  root.querySelector('.responses-routine').append(new root.ownerDocument.defaultView.Option('Morning', 'script.morning'));
  element._responseEntity = 'script.morning'; element._responsesDirty = true;
  root.ownerDocument.defaultView.confirm = () => false;
  await element.chooseResponseRoutine();
  assert.equal(root.querySelector('.responses-routine').value, 'script.morning');
  assert.equal(calls.length, 0);
  element._responsesPending = true;
  await element.loadResponseRoutines(); await element.saveResponses();
  assert.equal(calls.length, 0);
});

test('response editor rejects blank and duplicate lines before sending a save', async t => {
  const {element, root, calls} = panel(t, {});
  element._responseProfile = responseProfile();
  element._responseProfile.completed.sass.default = [''];
  await element.saveResponses();
  assert.match(root.querySelector('.responses-status').textContent, /blank or duplicate/);
  element._responseProfile.completed.sass.default = ['Duplicate', ' Duplicate '];
  await element.saveResponses();
  assert.equal(calls.length, 0);
});

test('background partial outcomes and steps remain inspectable without speaking', async t => {
  const data = report();
  data.routines[0].background_result = {job_id:'declan-job1',outcome:'partial',updated_at:'2026-11-16',
    reason:'projector_unavailable',steps:[{target:'<img src=x>',status:'unavailable'}]};
  const {element,root,calls} = panel(t, data);
  await element.loadHAAudit();
  const text = root.querySelector('.audit-results').textContent;
  assert.match(text,/Background request declan-job1: partial/);
  assert.match(text,/projector_unavailable/);
  assert.match(text,/<img src=x>: unavailable/);
  assert.equal(root.querySelector('.audit-results img'),null);
  assert.equal(calls.length,1);
});

test('native audit loads only through authenticated GET and renders safe collapsed findings', async t => {
  const {element,root,calls} = panel(t, report());
  await element.loadHAAudit();
  assert.deepEqual(calls, [['GET','declan_two/ha-audit']]);
  assert.match(root.querySelector('.audit-status').textContent, /1 errors/);
  assert.match(root.querySelector('.audit-results').textContent, /missing_entity/);
  assert.match(root.querySelector('.audit-results').textContent, /Run abc: failed/);
  assert.equal(root.querySelector('.audit-results img'), null);
  assert.ok([...root.querySelectorAll('.audit-results details')].every(item => !item.open));
  assert.equal(root.querySelector('.audit-refresh').disabled, false);
});

test('audit searches inventory and findings without another request', async t => {
  const {element,root,calls} = panel(t, report());
  await element.loadHAAudit();
  root.querySelector('.audit-search').value = 'missing_entity';
  element.renderHAAudit();
  assert.match(root.querySelector('.audit-results').textContent, /Scripts & automations \(1\)/);
  assert.match(root.querySelector('.audit-results').textContent, /Entities \(0\)/);
  assert.equal(calls.length,1);
});

test('refresh failure removes stale findings and restores refresh button', async t => {
  const {element,root} = panel(t, report());
  await element.loadHAAudit();
  element._hass.callApi = async () => {throw new Error('403');};
  await element.loadHAAudit();
  assert.equal(root.querySelector('.audit-results').textContent,'');
  assert.equal(element._auditReport,null);
  assert.match(root.querySelector('.audit-status').textContent,/Audit unavailable/);
  assert.equal(root.querySelector('.audit-refresh').disabled,false);
});

test('duplicate refreshes are coalesced and navigation selects the audit page', async t => {
  const {element,root,calls} = panel(t, report());
  let finish;
  element._hass.callApi = () => new Promise(resolve => {finish = resolve;});
  const pending = element.loadHAAudit();
  await element.loadHAAudit();
  assert.equal(root.querySelector('.audit-refresh').disabled,true);
  finish(report());
  await pending;
  element._hass = null;
  element.selectTab('audit');
  assert.equal(root.querySelector('#panel-audit').hidden,false);
  assert.equal(root.querySelector('#panel-overview').hidden,true);
  assert.equal(calls.length,0);
});

test('audit failures distinguish missing route, permissions, collector errors and connectivity', async t => {
  const {element,root} = panel(t, report());
  for (const [code, message] of [[401,/session has expired/], [403,/administrator access is required/],
    [404,/Restart Home Assistant/], [503,/audit collector failed/], [500,/Check its logs/], [0,/connection and retry/]]) {
    element._hass.callApi = async () => {throw {status_code:code, message:'private-token-do-not-display'};};
    await element.loadHAAudit();
    assert.match(root.querySelector('.audit-status').textContent, message);
    assert.doesNotMatch(root.querySelector('.audit-status').textContent,/private-token/);
    if (code) assert.match(root.querySelector('.audit-status').textContent,new RegExp('HTTP ' + code));
    assert.equal(element._auditReport,null);
    assert.equal(root.querySelector('.audit-refresh').disabled,false);
  }
});

test('reviewed routines disappear from Unreviewed and can be reopened from Reviewed', async t => {
  const {element,root,calls} = panel(t, report());
  await element.loadHAAudit();
  const item = element._auditReport.routines[0];
  element._hass.callApi = async (...args) => {
    calls.push(args);
    return {entity_id:item.entity_id,reviewed:args[2].reviewed,reviewed_at:'2026-11-16'};
  };
  const checkbox = root.querySelector('.audit-results input[type="checkbox"]');
  checkbox.checked = true;
  await element.setAuditReviewed(item,checkbox);
  assert.match(root.querySelector('.audit-results').textContent,/Scripts & automations \(0\)/);
  assert.equal(calls[1][0],'POST');
  assert.equal(calls[1][1],'declan_two/ha-audit/reviews');
  assert.equal(calls[1][2].fingerprint,'a'.repeat(64));
  root.querySelector('.audit-review-filter').value = 'reviewed';
  element.renderHAAudit();
  assert.match(root.querySelector('.audit-results').textContent,/Reviewed/);
  const undo = root.querySelector('.audit-results input[type="checkbox"]');
  undo.checked = false;
  await element.setAuditReviewed(item,undo);
  assert.equal(item.reviewed,false);
});

test('failed or stale review save preserves the prior review flag', async t => {
  const {element,root} = panel(t, report());
  await element.loadHAAudit();
  const item = element._auditReport.routines[0];
  const checkbox = root.querySelector('.audit-results input[type="checkbox"]');
  element._hass.callApi = async () => {throw {status_code:409};};
  checkbox.checked = true;
  await element.setAuditReviewed(item,checkbox);
  assert.equal(item.reviewed,false);
  assert.equal(checkbox.checked,false);
  assert.equal(checkbox.disabled,false);
  assert.match(root.querySelector('.audit-status').textContent,/routine changed/);
});

test('reviewing a searched routine retains other reviews and clearing search reveals them', async t => {
  const data = report();
  data.routines = ['Movie Time','Good Morning','Good Night'].map((name,index) => ({...data.routines[0],
    name,entity_id:'script.routine_' + index,reviewed:index < 2,reviewed_at:index < 2 ? 'earlier' : null}));
  const {element,root} = panel(t,data);
  await element.loadHAAudit();
  root.querySelector('.audit-search').value = 'good night';
  element.renderHAAudit();
  element._hass.callApi = async (method,path,body) => ({...body,reviewed_at:'now'});
  const checkbox = root.querySelector('.audit-results input[type="checkbox"]');
  checkbox.checked = true;
  await element.setAuditReviewed(data.routines[2],checkbox);
  root.querySelector('.audit-review-filter').value = 'reviewed';
  element.renderHAAudit();
  assert.ok(data.routines.every(item => item.reviewed));
  assert.match(root.querySelector('.audit-filter-status').textContent,/3 reviewed, 0 unreviewed/);
  assert.match(root.querySelector('.audit-filter-status').textContent,/Search is active/);
  assert.match(root.querySelector('.audit-results').textContent,/Scripts & automations \(1\)/);
  root.querySelector('.audit-search-clear').click();
  assert.equal(root.querySelector('.audit-search').value,'');
  assert.match(root.querySelector('.audit-results').textContent,/Scripts & automations \(3\)/);
  assert.equal(root.querySelector('.audit-search-clear').hidden,true);
  assert.doesNotMatch(root.querySelector('#panel-audit').textContent,/Reviewed and fixed/);
  assert.equal(root.querySelector('.audit-review-filter option[value="reviewed"]').textContent,'Reviewed');
  element._hass.callApi = async () => data;
  await element.loadHAAudit();
  assert.match(root.querySelector('.audit-results').textContent,/Scripts & automations \(3\)/);
});

test('changed reviews remain checked and visible in Reviewed after refresh', async t => {
  const data = report();
  data.routines = ['Good Morning','Good Night','Movie Time'].map((name,index) => ({...data.routines[0],
    entity_id:'script.reviewed_' + index,name,reviewed:true,review_changed:index < 2,reviewed_at:'original-date'}));
  const {element,root} = panel(t,data);
  await element.loadHAAudit();
  root.querySelector('.audit-review-filter').value = 'reviewed';
  element.renderHAAudit();
  assert.match(root.querySelector('.audit-results').textContent,/Scripts & automations \(3\)/);
  assert.match(root.querySelector('.audit-results').textContent,/Changed since review/);
  assert.ok([...root.querySelectorAll('.audit-results input[type="checkbox"]')].every(box => box.checked));
  await element.loadHAAudit();
  assert.match(root.querySelector('.audit-results').textContent,/Scripts & automations \(3\)/);
  root.querySelector('.audit-review-filter').value = 'unreviewed';
  element.renderHAAudit();
  assert.match(root.querySelector('.audit-results').textContent,/Scripts & automations \(0\)/);
});

test('connection card automatically checks backend releases and opens the Updates page', async t => {
  const {element,root,calls} = panel(t, report());
  element._hass.callApi = async (...args) => {
    calls.push(args);
    if (args[1] === 'declan_two/capabilities') return {compatible:true,status:'connected',server_version:'2.8.1'};
    if (args[0] === 'GET') return {enabled:true,state:'idle',current:'2.8.1'};
    return {current:'2.8.1',versions:['2.8.1','2.10.0','2.9.0']};
  };
  await element.refresh();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(root.querySelector('.overview-update-status').textContent,/Update available: 2.10.0/);
  assert.equal(calls[2][2].operation,'check');
  assert.equal(calls[2][2].include_prereleases,false);
  assert.equal(root.querySelector('.state').textContent,'Declan API connected');
  let selected;
  element.selectTab = name => {selected = name;};
  root.querySelector('.overview-update-open').click();
  assert.equal(selected,'updates');
  assert.ok(calls.every(args => args[2]?.operation !== 'install'));
});

test('connection update badge distinguishes current, old and prerelease versions', t => {
  const {element,root} = panel(t, report());
  element.renderConnectionUpdates({current:'v2.8.1',versions:['2.8.1','2.7.10','2.8.1-rc.1']});
  assert.match(root.querySelector('.overview-update-status').textContent,/up to date/);
  element.renderConnectionUpdates({current:'2.8.1-rc.9',versions:['2.8.1-rc.10']});
  assert.match(root.querySelector('.overview-update-status').textContent,/Update available/);
  element.renderConnectionUpdates({current:'2.8.1-rc.10',versions:['2.8.1']});
  assert.match(root.querySelector('.overview-update-status').textContent,/Update available/);
  element.renderConnectionUpdates({current:'unknown',versions:[]});
  assert.match(root.querySelector('.overview-update-status').textContent,/Could not determine/);
});

test('connection card skips release discovery during installation or when updater is disabled', async t => {
  const {element,root,calls} = panel(t, report());
  for (const state of [{enabled:true,state:'installing'}, {enabled:true,state:'restarting'}, {enabled:false,state:'idle'}]) {
    element._hass.callApi = async (...args) => {calls.push(args);return state;};
    await element.checkConnectionUpdates();
    assert.equal(root.querySelector('.overview-update-check').disabled,false);
  }
  assert.equal(calls.length,3);
  assert.ok(calls.every(args => args[0] === 'GET'));
});

test('connection-card check failure keeps API status and restores retry control', async t => {
  const {element,root} = panel(t, report());
  root.querySelector('.state').textContent = 'Declan API connected';
  element._hass.callApi = async () => {throw new Error('offline');};
  await element.checkConnectionUpdates();
  assert.match(root.querySelector('.overview-update-status').textContent,/Update check unavailable/);
  assert.equal(root.querySelector('.state').textContent,'Declan API connected');
  assert.equal(root.querySelector('.overview-update-check').disabled,false);
});

test('release checks populate the backend picker and leave the audit filter intact', async t => {
  const {element,root,calls} = panel(t,{current:'2.8.2',versions:['2.8.3','2.8.2']});
  const audit = root.querySelector('.audit-review-filter');
  audit.value = 'reviewed';
  const original = [...audit.options].map(option => option.value);
  await element.checkUpdates();
  const releases = root.querySelector('#panel-updates .updates-select');
  assert.deepEqual([...releases.options].map(option => option.value),['2.8.3','2.8.2']);
  assert.equal(releases.value,'2.8.3');
  assert.equal(root.querySelector('.updates-install').disabled,false);
  assert.deepEqual([...audit.options].map(option => option.value),original);
  assert.equal(audit.value,'reviewed');
  assert.equal(calls[0][2].operation,'check');
  element._hass.callApi = async (...args) => {calls.push(args);return {};};
  element.loadUpdateStatus = async () => {};
  root.querySelector('.update-prereleases').checked = true;
  element.ownerDocument.defaultView.confirm = () => true;
  await element.installUpdate();
  assert.equal(calls[1][2].version,'2.8.3');
  assert.equal(calls[1][2].operation,'install');
});

test('prerelease changes reset only the release picker and status cannot enable a placeholder', async t => {
  const {element,root} = panel(t,{enabled:true,state:'idle',current:'2.8.2'});
  const audit = root.querySelector('.audit-review-filter');
  audit.value = 'all';
  await element.loadUpdateStatus();
  assert.equal(root.querySelector('.updates-install').disabled,true);
  root.querySelector('.update-prereleases').dispatchEvent(new element.ownerDocument.defaultView.Event('change'));
  assert.equal(audit.value,'all');
  assert.equal(audit.options.length,3);
  assert.equal(root.querySelector('#panel-updates .updates-select').value,'');
  assert.equal(root.querySelector('.updates-install').disabled,true);
});

test('routine YAML download uses the current HA endpoint and downloads the returned YAML', async t => {
  const data = report();
  data.routines[0].yaml_available = true;
  const {element,root,calls} = panel(t,data);
  await element.loadHAAudit();
  const win = element.ownerDocument.defaultView;
  let blob,download;
  win.URL.createObjectURL = value => {blob = value;return 'blob:test-yaml';};
  win.URL.revokeObjectURL = () => {};
  win.HTMLAnchorElement.prototype.click = function() {download = this.download;};
  element._hass.callApi = async (...args) => {
    calls.push(args);
    return {entity_id:'script.dinner',yaml:'alias: Current dinner\nsequence: []\n'};
  };
  const button = root.querySelector('.audit-yaml-download');
  await element.downloadAuditYaml(element._auditReport.routines[0],button);
  assert.equal(calls[1][0],'GET');
  assert.equal(calls[1][1],'declan_two/ha-audit/yaml?entity_id=script.dinner');
  assert.equal(download,'script.dinner.yaml');
  assert.equal(blob.type,'application/yaml;charset=utf-8');
  assert.match(root.querySelector('.audit-status').textContent,/Downloaded the current loaded/);
  assert.equal(button.disabled,false);
});

test('stale routines have no YAML download and failed exports restore retry control', async t => {
  const {element,root} = panel(t,report());
  await element.loadHAAudit();
  assert.equal(root.querySelector('.audit-yaml-download'),null);
  element._hass.callApi = async () => {throw {status_code:404};};
  const button = element.ownerDocument.createElement('button');
  await element.downloadAuditYaml(element._auditReport.routines[0],button);
  assert.match(root.querySelector('.audit-status').textContent,/Could not download YAML/);
  assert.equal(button.disabled,false);
});

test('stale records are hidden by default in both audit groups and can be shown explicitly', async t => {
  const data = report();
  data.routines.push({entity_id:'script.old',name:'Old Dinner',state:'unavailable',stale:true,findings:[]});
  data.entities.push({entity_id:'script.old',name:'Old Dinner',state:'unavailable',stale:true});
  const {element,root} = panel(t,data);
  await element.loadHAAudit();
  assert.equal(root.querySelector('.audit-show-stale').checked,false);
  assert.doesNotMatch(root.querySelector('.audit-results').textContent,/Old Dinner/);
  root.querySelector('.audit-show-stale').checked = true;
  root.querySelector('.audit-show-stale').dispatchEvent(new element.ownerDocument.defaultView.Event('change'));
  assert.match(root.querySelector('.audit-results').textContent,/Old Dinner/);
  assert.match(root.querySelector('.audit-results').textContent,/Stale entity record/);
});

test('Edit YAML navigates to the persistent native script editor without writing configuration', async t => {
  const data = report();
  data.routines[0].editor_path = '/config/script/edit/original_script_key';
  const {element,root,calls} = panel(t,data);
  await element.loadHAAudit();
  const win = element.ownerDocument.defaultView;
  let navigated = false;
  win.addEventListener('location-changed', () => {navigated = true;});
  const button = root.querySelector('.audit-yaml-edit');
  assert.equal(button.textContent,'Edit YAML');
  assert.match(button.title,/three-dot menu/);
  button.click();
  assert.equal(win.location.pathname,'/config/script/edit/original_script_key');
  assert.equal(navigated,true);
  assert.equal(calls.length,1);
  assert.equal(calls[0][0],'GET');
});

test('stale records and invalid editor paths cannot navigate', async t => {
  const data = report();
  data.routines[0].editor_path = 'https://example.invalid/';
  const {element,root} = panel(t,data);
  await element.loadHAAudit();
  assert.equal(root.querySelector('.audit-yaml-edit'),null);
  element.openAuditEditor({editor_path:'/config/script/edit/test',stale:true});
  element.openAuditEditor({editor_path:'https://example.invalid/'});
  assert.equal(element.ownerDocument.defaultView.location.pathname,'/');
});



test('everyday responses load beside routines and keep bulk edits isolated to their category', async t => {
  const {element, root, calls} = panel(t, {});
  const data = responseProfile();
  for (const mode of ['sass', 'guest']) { data.completed[mode].default = [mode + ' light line']; data.requested[mode].default = []; }
  element._hass.callApi = async (...args) => {
    calls.push(args);
    if (args[0] === 'GET') return {commands:[{entity_id:'command:lights_on',name:'Lights: turn on'}],routines:[],routine_error:'HA offline'};
    return args[2].profile ? {saved:true,expected:'b'.repeat(64)} : {profile:data,expected:'a'.repeat(64)};
  };
  await element.loadResponseRoutines();
  assert.equal(root.querySelector('optgroup').label,'Everyday commands');
  assert.match(root.querySelector('.responses-status').textContent,/Everyday commands are available/);
  root.querySelector('.responses-routine').value='command:lights_on';
  await element.chooseResponseRoutine();
  assert.equal(root.querySelectorAll('.responses-editor > details').length,2);
  assert.match(root.querySelector('.responses-editor').textContent,/factual result is always kept/);
  const bulk=root.querySelector('.responses-bulk-input');
  bulk.value='["Added light line","Added light line"]';
  bulk.closest('details').querySelector('button').click();
  await element.saveResponses();
  const payload=calls.at(-1)[2];
  assert.equal(payload.entity_id,'command:lights_on');
  assert.deepEqual([...payload.profile.completed.sass.default],['sass light line','Added light line']);
  assert.deepEqual([...payload.profile.completed.guest.default],['guest light line']);
  assert.ok([...root.querySelectorAll('.responses-editor details')].every(row=>!row.open));
});

test('unverified template notes are grouped apart from real problems and long ids can wrap', async t => {
  const data = report();
  const note = path => ({severity:'unverified',code:'template_not_evaluated',path,
    recommendation:'Review template dependencies and execution traces in Home Assistant.'});
  data.routines[0].findings.push(note('config.sequence[3].wait_template'), note('config.sequence[4].variables.ready'));
  const {element,root} = panel(t,data);
  await element.loadHAAudit();
  const routine = root.querySelector('.audit-routine');
  const meta = routine.querySelector('.audit-routine-meta').textContent;
  assert.match(meta,/1 error\b/);
  assert.match(meta,/2 unverified \(info\)/);
  assert.equal(routine.querySelector('.audit-routine-id').textContent,'script.dinner');
  const box = routine.querySelector('.audit-unverified');
  assert.equal(box.open,false);
  assert.match(box.querySelector('summary').textContent,/2 unverified checks - informational, not errors/);
  assert.equal(box.querySelectorAll('li code').length,2);
  const direct = [...routine.children].filter(node => node.tagName === 'P').map(node => node.textContent).join('\n');
  assert.match(direct,/error: missing_entity/);
  assert.doesNotMatch(direct,/unverified: template_not_evaluated/);
  assert.match(element.shadowRoot.querySelector('style').textContent,/\.audit-results \{ overflow-wrap:anywhere; \}/);
});

test('music start volume loads, validates and saves with the switches', async t => {
  const response = {settings:{reply_first:true, music_assistant_search:false},
    sources:{reply_first:'default', music_assistant_search:'default'},
    start_volume:{percent:30, source:'default'}};
  const {element, root, calls} = panel(t, response);
  await element.loadMusicSettings();
  const form = root.querySelector('.music-settings-form');
  const input = form.elements.namedItem('start_volume');
  assert.equal(input.disabled, false);
  assert.equal(input.value, '30');
  assert.match(root.querySelector('.music-settings-status').textContent, /Start volume: 30%/);
  input.value = '150';
  await element.saveMusicSettings();
  assert.equal(calls.filter(args => args[0] === 'POST').length, 0);
  assert.match(root.querySelector('.music-settings-status').textContent, /0 to 100/);
  input.value = '20';
  await element.saveMusicSettings();
  const post = calls.find(args => args[0] === 'POST');
  assert.equal(post[2].start_volume, 20);
  assert.equal(post[2].settings.reply_first, true);
});

test('music settings still save against an older server without a start volume', async t => {
  const response = {settings:{reply_first:true, music_assistant_search:true},
    sources:{reply_first:'saved', music_assistant_search:'saved'}};
  const {element, root, calls} = panel(t, response);
  await element.loadMusicSettings();
  const form = root.querySelector('.music-settings-form');
  assert.equal(form.elements.namedItem('start_volume').disabled, true);
  await element.saveMusicSettings();
  const post = calls.find(args => args[0] === 'POST');
  assert.equal('start_volume' in post[2], false);
  assert.match(root.querySelector('.music-settings-status').textContent, /saved/);
});

function heatingInfo(status = {}) {
  return {settings:{enabled:true, between:15, periods:[{days:[0, 1, 2, 3, 4], start:'06:30', end:'08:30', temperature:20}]},
    schedule:{temperature:20, period:true, until:'2026-12-10T08:30', next:15}, published_at:1, error:'',
    script_change:'  - variables:\n      desired: x',
    status:{mode:'heat', action:'heating', current:19.4, target:20, hold:false, hold_until:'', held:21,
      requested:20.5, requested_min:7, requested_max:25, requested_step:0.5, boost:false, boost_until:'',
      ha_schedule:18, declan_fresh:true, linked:true, ...status}};
}

test('heating controller shows the Hive and runs hold, resume and boost (FUT-90)', async t => {
  const info = heatingInfo();
  const {element, root, calls} = panel(t, {saved:true, heating:info});
  element.renderHeating(info);
  assert.equal(root.querySelector('.heating-current').textContent, '19.4°');
  assert.equal(root.querySelector('.heating-target').textContent, 'set to 20°C');
  assert.equal(root.querySelector('.heating-badge').className, 'heating-badge on');
  assert.match(root.querySelector('.heating-mode').textContent, /On Declan's schedule: 20°C until .*then 15°C\./);
  assert.equal(root.querySelector('.heating-set').textContent, '20.5°C');
  assert.equal(root.querySelector('.heating-resume').hidden, true);
  assert.equal(root.querySelector('.heating-stop-boost').hidden, true);
  assert.match(root.querySelector('.heating-script-state').textContent, /^Done/);
  element.nudgeHeating(1); element.nudgeHeating(1);
  assert.equal(root.querySelector('.heating-set').textContent, '21.5°C');
  for (let i = 0; i < 60; i += 1) element.nudgeHeating(1);
  assert.equal(root.querySelector('.heating-set').textContent, '25.0°C');
  element.nudgeHeating(-1);
  await element.heatingCommand('hold');
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1)[2])), {heating_control:{command:'hold', temperature:24.5}});
  assert.match(root.querySelector('.heating-control-status').textContent, /Holding at 24\.5°C/);
  await element.heatingCommand('boost');
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1)[2])), {heating_control:{command:'boost'}});

  element.renderHeating(heatingInfo({hold:true, held:22, boost:false, linked:false}));
  assert.match(root.querySelector('.heating-mode').textContent, /^Held at 22°C/);
  assert.equal(root.querySelector('.heating-resume').hidden, false);
  assert.equal(root.querySelector('.heating-set').textContent, '22.0°C');
  assert.equal(root.querySelector('.heating-script').open, true);
  element.renderHeating(heatingInfo({linked:false}));
  assert.match(root.querySelector('.heating-mode').textContent, /Home Assistant's schedule/);
  element.renderHeating(heatingInfo({boost:true}));
  assert.match(root.querySelector('.heating-mode').textContent, /^Boost/);
  assert.equal(root.querySelector('.heating-stop-boost').hidden, false);
  element.renderHeating(heatingInfo({declan_fresh:false}));
  assert.match(root.querySelector('.heating-mode').textContent, /Home Assistant's schedule: 18°C/);
  element.renderHeating({...heatingInfo(), status:null});
  assert.match(root.querySelector('.heating-mode').textContent, /Could not read the Hive/);
  assert.equal(root.querySelector('.heating-hold').disabled, true);
  element.renderHeating(undefined);
  assert.match(root.querySelector('.heating-mode').textContent, /Update Declan/);
});

test('heating schedule edits periods and saves them (FUT-90)', async t => {
  const info = heatingInfo();
  const {element, root, calls} = panel(t, {saved:true, heating:info});
  element.renderHeating(info);
  const form = root.querySelector('.heating-form');
  assert.equal(root.querySelectorAll('.heating-period').length, 1);
  element.addHeatingPeriod();
  const added = root.querySelectorAll('.heating-period')[1];
  for (const box of added.querySelectorAll('.heating-days input')) box.checked = ['5', '6'].includes(box.value);
  added.querySelector('.heating-start').value = '08:00';
  added.querySelector('.heating-end').value = '00:00';
  added.querySelector('.heating-temp').value = '20.5';
  form.elements.namedItem('between').value = '16';
  await element.saveHeating();
  const post = calls.find(args => args[0] === 'POST');
  assert.deepEqual(JSON.parse(JSON.stringify(post[2])), {save_heating:{enabled:true, between:16, periods:[
    {days:[0, 1, 2, 3, 4], start:'06:30', end:'08:30', temperature:20},
    {days:[5, 6], start:'08:00', end:'00:00', temperature:20.5}]}});
  assert.match(root.querySelector('.heating-status').textContent, /within a minute/);
  element.addHeatingPeriod();
  const empty = [...root.querySelectorAll('.heating-period')].at(-1);
  for (const box of empty.querySelectorAll('.heating-days input')) box.checked = false;
  await element.saveHeating();
  assert.equal(calls.filter(args => args[0] === 'POST').length, 1);
  assert.match(root.querySelector('.heating-status').textContent, /at least one day/);
});

test('Settings -> Paprika shows the count and last sync, and Sync now asks Declan', async t => {
  const synced = new Date(Date.now() - 5 * 60000).toISOString();
  const {element, root, calls} = panel(t, {paprika:{recipes:212, ready:true, syncing:false, last_synced:synced,
    reports_last_synced:true}});
  await element.loadPaprika();
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), ['POST', 'declan_two/household', {paprika_status:true}]);
  assert.equal(root.querySelector('.paprika-count').textContent, '212');
  assert.match(root.querySelector('.paprika-synced').textContent, /\(5 min ago\)$/);
  assert.equal(root.querySelector('.paprika-sync').disabled, false);
  element._hass.callApi = async (...args) => {calls.push(args);
    return {started:true, paprika:{recipes:212, ready:true, syncing:true, last_synced:synced, reports_last_synced:true}};};
  await element.loadPaprika(true);
  clearTimeout(element._paprikaTimer);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1)[2])), {paprika_sync:true});
  assert.equal(root.querySelector('.paprika-status').textContent, 'Syncing…');
  assert.equal(root.querySelector('.paprika-sync').disabled, true);
});

test('Settings -> Paprika with an older integration, and with Paprika unreachable', async t => {
  const {element, root} = panel(t, {paprika:{recipes:40, ready:true, syncing:false, last_synced:null,
    reports_last_synced:false, problem:'Update the Paprika integration in HACS to use Sync now.'}});
  await element.loadPaprika(true);
  clearTimeout(element._paprikaTimer);
  assert.match(root.querySelector('.paprika-synced').textContent, /Update the Paprika integration/);
  assert.match(root.querySelector('.paprika-status').textContent, /to use Sync now/);
  element._hass.callApi = async () => ({paprika:null});
  await element.loadPaprika();
  assert.match(root.querySelector('.paprika-status').textContent, /Can't reach Paprika/);
  assert.equal(root.querySelector('.paprika-count').textContent, '–');
});

test('Settings -> Paprika -> Find duplicates lists groups, ticks only same-name copies, and bins them one by one', async t => {
  const recipe = (uid, name, keep, extra = {}) => ({uid, name, rating:0, favourite:false, categories:[],
    total_time:'', ingredients:4, keep, ...extra});
  const {element, root, calls} = panel(t, {duplicates:{checked:120, complete:true, ready:true, groups:[
    {match:'name', recipes:[recipe('A1', 'Banana Bread', true, {favourite:true}), recipe('A2', 'Banana Bread (copy)', false)]},
    {match:'ingredients', recipes:[recipe('B1', 'Tikka', true), recipe('B2', '<img src=x onerror=alert(1)>', false)]}]}});
  await element.findDuplicates();
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), ['POST', 'declan_two/household', {paprika_duplicates:true}]);
  const ticks = [...root.querySelectorAll('.paprika-dupes input')];
  assert.deepEqual(ticks.map(box => [box.value, box.checked]), [['A1', false], ['A2', true], ['B1', false], ['B2', false]]);
  assert.equal(root.querySelector('.paprika-dupes img'), null, 'names are text, not HTML');
  assert.match(root.querySelector('.paprika-dupes-status').textContent, /2 possible duplicate groups in 120 recipes/);
  element.ownerDocument.defaultView.confirm = () => true;
  const job = (extra) => ({binning:{running:false, left:0, binned:[], skipped:[], waiting:0, problem:'', ...extra}});
  const replies = [job({running:true, left:1, waiting:40}), job({binned:['A2']})];
  element._hass.callApi = async (...args) => { calls.push(args); return replies.shift() || {paprika:null}; };
  await element.binDuplicates();
  clearTimeout(element._binTimer);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1)[2])), {paprika_bins:['A2']}, 'one press sends every ticked recipe');
  assert.match(root.querySelector('.paprika-dupes-status').textContent, /1 to go\. Paprika needs a breather, carrying on in 40 s/);
  await element.followBins();
  clearTimeout(element._binTimer);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.find(args => args[2] && args[2].paprika_bin_status)[2])), {paprika_bin_status:true});
  assert.equal(root.querySelectorAll('.paprika-dupe').length, 1, 'a group left with one recipe goes');
  assert.match(root.querySelector('.paprika-dupes-status').textContent, /Moved 1 to Paprika's trash/);
});

test('Find duplicates keeps what Paprika wouldn\'t bin flagged', async t => {
  const recipe = (uid, keep) => ({uid, name:'Soup', rating:0, favourite:false, categories:[], total_time:'', ingredients:3, keep});
  const {element, root} = panel(t, {duplicates:{checked:3, complete:true, ready:true, groups:[
    {match:'name', recipes:[recipe('S1', true), recipe('S2', false), recipe('S3', false)]}]}});
  await element.findDuplicates();
  element.ownerDocument.defaultView.confirm = () => true;
  element._hass.callApi = async () => ({binning:{running:false, left:0, binned:['S2'], skipped:['S3'], waiting:0,
    problem:'Paprika kept refusing. Try the rest again later.'}});
  await element.binDuplicates();
  assert.equal(root.querySelectorAll('.paprika-dupes input').length, 2);
  assert.match(root.querySelector('.paprika-dupes-status').textContent, /Moved 1.*1 couldn't be binned and are still flagged.*kept refusing/);
  element._hass.callApi = async () => ({duplicates:null});
  await element.findDuplicates();
  assert.match(root.querySelector('.paprika-dupes-status').textContent, /Can't reach Paprika/);
});

test('Settings -> Paprika shows how many duplicates the last sync found', async t => {
  const info = {recipes:212, ready:true, syncing:false, last_synced:null, reports_last_synced:true};
  const {element, root} = panel(t, {paprika:{...info, duplicates:null, maybe_duplicates:null, counting:true}});
  await element.loadPaprika();
  clearTimeout(element._paprikaTimer);
  assert.equal(root.querySelector('.paprika-dupe-count').textContent, 'Checking…');
  element._hass.callApi = async () => ({paprika:{...info, duplicates:7, maybe_duplicates:2, counting:false}});
  await element.loadPaprika();
  assert.equal(root.querySelector('.paprika-dupe-count').textContent, '7 copies (+2 maybe)');
  element._hass.callApi = async () => ({paprika:{...info, duplicates:0, maybe_duplicates:0, counting:false}});
  await element.loadPaprika();
  assert.equal(root.querySelector('.paprika-dupe-count').textContent, 'None');
});
