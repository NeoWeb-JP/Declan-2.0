/* Native Home Assistant panel shell. No direct backend calls or embedded secrets. */
const PERSONALITY_TRAITS = [
  ['sass', 'Sass', 'Attitude and sarcasm'],
  ['rudeness', 'Rudeness', 'Blunt and impatient, no please or thank you'],
  ['humour', 'Humour', 'How often he adds a joke'],
  ['slang', 'Saffa-ness', 'South African slang: 1 is plain English, 10 is full boet'],
  ['chattiness', 'Chattiness', '1 says "Done." and nothing else, 10 gives a running commentary'],
  ['swearing', 'Swearing', '1 is clean, 5 is "bloody", 10 is anything goes'],
  ['insults', 'Insults', '1 leaves you alone, 5 is "muppet", 10 gets personal'],
];
const PERSONALITY_DEFAULTS = {sass: 8, rudeness: 8, humour: 7, slang: 6, chattiness: 5, swearing: 9, insults: 8};

function personalitySliders(audience) {
  return PERSONALITY_TRAITS.map(([trait, label, hint]) => `
                      <label class="personality-slider">${label}
                        <span class="personality-row"><input type="range" min="1" max="10" step="1" name="${audience}.${trait}" aria-describedby="hint-${audience}-${trait}"><output for="${audience}.${trait}">5</output></span>
                        <small id="hint-${audience}-${trait}">${hint}</small>
                      </label>`).join('');
}


// Settings -> Household -> People and pets / Guests and home: [key, tidy, pattern, message].
const HOUSEHOLD_NAME = /^[A-Za-z][A-Za-z '-]{0,47}$/;
const HOUSEHOLD_NAME_PROBLEM = 'Names can only use letters, spaces, apostrophes and hyphens (up to 48), and must start with a letter.';
const tidyName = (value) => value.trim().replace(/\s+/g, ' ');
const HOUSEHOLD_NAMES = /^[A-Za-z][A-Za-z '-]{0,47}(?:, [A-Za-z][A-Za-z '-]{0,47}){0,7}$/;
const HOUSEHOLD_NAMES_PROBLEM = 'Pet names can only use letters, spaces, apostrophes and hyphens, up to 8 of each kind separated by commas.';
const tidyNames = (value) => value.split(',').map(tidyName).filter(Boolean).join(', ');
const tidyEntity = (value) => value.trim().toLowerCase();
const HOUSEHOLD_EXTRAS = [
  ['resident_one_name', tidyName, HOUSEHOLD_NAME, HOUSEHOLD_NAME_PROBLEM],
  ['resident_two_name', tidyName, HOUSEHOLD_NAME, HOUSEHOLD_NAME_PROBLEM],
  ['dogs', tidyNames, HOUSEHOLD_NAMES, HOUSEHOLD_NAMES_PROBLEM],
  ['cats', tidyNames, HOUSEHOLD_NAMES, HOUSEHOLD_NAMES_PROBLEM],
  ['chickens', tidyNames, HOUSEHOLD_NAMES, HOUSEHOLD_NAMES_PROBLEM],
  ['guest_mode_entity', tidyEntity, /^input_boolean\.[a-z0-9_]+$/, 'The Guest Mode helper must be an input_boolean entity ID, or empty.'],
  ['guest_register_entity', tidyEntity, /^input_text\.[a-z0-9_]+$/, 'The guest names helper must be an input_text entity ID, or empty.'],
  ['visitors_entity', tidyEntity, /^input_boolean\.[a-z0-9_]+$/, 'The visitors helper must be an input_boolean entity ID, or empty.'],
  ['weather_entity', tidyEntity, /^weather\.[a-z0-9_]{1,100}$/, 'Weather must be a weather entity ID like weather.forecast_home, or empty.'],
  ['indoor_entity', tidyEntity, /^(?:climate|sensor)\.[a-z0-9_]{1,100}$/, 'Indoor temperature must be a climate or sensor entity ID, or empty.'],
  ['reminder_notify', (value) => value.toLowerCase().replace(/\s+/g, '').replace(/^,+|,+$/g, ''),
    /^notify\.[a-z0-9_]{1,80}(?:,notify\.[a-z0-9_]{1,80}){0,9}$/, 'Reminder phones must be up to 10 notify services like notify.mobile_app_jaco, separated by commas.'],
  ['default_country', (value) => value.trim().toUpperCase(), /^[A-Z]{2}$/, 'The home country must be a two-letter code like GB, or empty.'],
];

class DeclanTwoNativePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this._hass = null;
    this._loaded = false;
    this._pending = false;
    this._updatePoll = null;
    this.shadowRoot.innerHTML = `
      <style>
        :host { display:block; min-height:100%; color:#e7f7ff;
          background:#060d14; font-family:system-ui,sans-serif; }
        * { box-sizing:border-box; }
        .wrap { max-width:960px; margin:auto; padding:16px clamp(12px,3vw,28px) 48px; }
        header { display:flex; align-items:center; gap:12px; flex-wrap:wrap; padding:8px 0 16px;
          border-bottom:1px solid #183341; }
        .brand { display:flex; align-items:center; gap:10px; flex:1; min-width:170px; }
        .orb { display:grid; place-items:center; width:38px; height:38px; border-radius:50%;
          border:1px solid #285267; background:radial-gradient(circle,#184860,#081722 74%);
          box-shadow:0 0 20px #369dcc33; color:#a1ccdf; font-weight:700; }
        h1 { margin:0; font:700 clamp(19px,4vw,24px) ui-monospace,monospace; letter-spacing:.12em; }
        h1 small { font-size:.6em; letter-spacing:.05em; }
        button { cursor:pointer; border:1px solid #315568; border-radius:9px;
          background:#102635; color:#c7f7ff; padding:10px 14px; font:inherit; }
        button:focus-visible { outline:2px solid #91e3ff; outline-offset:3px; }
        .tabs { display:flex; gap:8px; overflow-x:auto; padding:18px 0 6px; scrollbar-width:thin; }
        .tabs button { white-space:nowrap; flex-shrink:0; }
        .update-controls { display:flex; gap:10px; flex-wrap:wrap; align-items:center; margin:14px 0; }
        .updates-select, .audit-review-filter { min-width:0; max-width:100%; padding:10px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; }
        @media(max-width:520px) {
          .update-controls > button, .update-controls > select { flex:1 1 100%; width:100%; }
        }
        /* Manual tests on the Updates page. */
        .manual-tests { margin-top:22px; padding-top:18px; border-top:1px solid #28495b; min-width:0; }
        .manual-tests h3 { margin:0 0 8px; font-size:1rem; }
        .manual-tests-progress { margin:0; font-weight:600; }
        .manual-tests-group { margin:10px 0; padding:0 14px; border:1px solid #315568; border-radius:12px; background:#0e2230; min-width:0; }
        .manual-tests-group > summary { cursor:pointer; padding:14px 0; font-weight:650; }
        .manual-tests-group > summary span { color:#a1ccdf; font-weight:400; }
        .manual-tests-group > p { margin:0 0 10px; }
        .manual-tests-list { list-style:none; margin:0; padding:0; }
        .manual-test { padding:14px 0; border-top:1px solid #28495b; overflow-wrap:anywhere; }
        .manual-test p { margin:4px 0; line-height:1.45; }
        .manual-test-area { color:#9ddcf3; font-size:.82rem; font-weight:650; }
        .manual-test .manual-test-do { font-weight:600; }
        .manual-test .manual-test-earlier { color:#ffd27a; }
        .manual-test-actions { display:flex; gap:8px; flex-wrap:wrap; margin-top:10px; }
        .manual-test-actions button { min-height:44px; min-width:76px; }
        .manual-test-actions button[aria-pressed="true"] { font-weight:700; border-color:#76dbff; background:#184860; }
        .manual-test-actions button[data-result="pass"][aria-pressed="true"] { border-color:#8fe3a8; background:#1d4a35; }
        .manual-test-actions button[data-result="fail"][aria-pressed="true"] { border-color:#f0a078; background:#5a2f22; }
        .manual-test-failed label { display:grid; gap:6px; margin-top:10px; }
        .manual-test-failed textarea { width:100%; box-sizing:border-box; min-height:64px; padding:10px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; }
        .manual-test[hidden], .manual-test-failed[hidden], .manual-tests-content[hidden] { display:none; }
        /* Compact mobile-first navigation. Keep styles outside the update-controls media query. */
        header { display:flex; align-items:center; flex-wrap:nowrap; gap:9px; padding:5px 0 7px; border-bottom:0; }
        header .menu { display:grid; place-items:center; flex:0 0 34px; width:34px; height:34px; padding:0; font-size:17px; border-radius:9px; }
        .brand { display:flex; align-items:center; gap:8px; flex:1 1 auto; min-width:0; }
        .brand h1 { font:700 17px ui-monospace,monospace; letter-spacing:.055em; white-space:nowrap; }
        .brand h1 small { font-size:.68em; letter-spacing:0; }
        .declan-mark { display:grid; place-items:center; flex:0 0 28px; width:28px; height:28px; box-shadow:none; }
        .declan-mark svg { display:block; width:20px; height:20px; }
        header .connection-action { display:flex; flex:0 0 32px; align-items:center; justify-content:center; width:32px; height:32px; min-width:32px; padding:0; border:0; border-radius:50%; background:transparent; box-shadow:none; }
        .connection-dot { display:block; flex:0 0 9px; width:9px; height:9px; border-radius:50%; background:#a9b8c3; }
        .connection-action[data-status="connected"] .connection-dot { background:#58d4a2; box-shadow:0 0 7px #58d4a277; }
        .connection-action[data-status="error"] .connection-dot { background:#f0a078; }
        .connection-action-label { display:none; }
        .page-navigation { display:flex; align-items:center; gap:7px; padding:0 0 7px; }
        .page-navigation label { font-size:12px; font-weight:600; color:#a1ccdf; }
        .page-select { flex:1; min-width:0; min-height:34px; height:34px; padding:4px 26px 4px 9px; border:1px solid #315568; border-radius:8px; background:#102635; color:#e7f7ff; font:inherit; font-size:13px; }
        .page-select:focus-visible { outline:2px solid #91e3ff; outline-offset:2px; }
        @media(max-width:380px) { .brand h1 { font-size:15px; } .brand { gap:5px; } }
        .tabs button[aria-selected="true"] { background:#184860; border-color:#76dbff; }
        /* Navigation stays hidden until the settings icon is pressed. */
        .wrap { position:relative; }
        header { position:relative; }
        .page-menu-toggle { display:grid; place-items:center; flex:0 0 34px; width:34px; height:34px; padding:0; border-radius:9px; }
        .page-navigation[hidden] { display:none !important; }
        .page-navigation { position:absolute; right:12px; top:64px; z-index:30; display:grid; gap:4px; width:min(300px,calc(100% - 24px)); padding:8px; background:#102635; border:1px solid #315568; border-radius:12px; box-shadow:0 12px 30px #0009; }
        .page-choice { display:block; width:100%; text-align:left; border:0; background:transparent; padding:11px 12px; }
        .page-choice[aria-current="page"] { background:#184860; color:#eaffff; }
        .card { margin-top:14px; padding:22px; border:1px solid #1d3d51;
          background:#0b1a25; border-radius:14px; }
        .state { font-weight:600; }
        .muted { color:#a1ccdf; }
        .mono { font: .82rem ui-monospace,monospace; }
        .menu { display:none; }
        .panel[hidden] { display:none; }
        .panel h2 { margin:0 0 12px; font-size:1.1rem; }
        /* Overview: voice-first primary workspace, compact secondary connection information. */
        .overview-panel { display:grid; gap:16px; padding:0; border:0; background:transparent; }
        .overview-panel .card { margin-top:0; }
        .overview-chat { padding:24px; border-color:#386b83; background:linear-gradient(160deg,#102a3a,#0b1a25 70%); }
        .overview-chat-intro { display:flex; align-items:center; gap:14px; margin-bottom:22px; }
        .overview-chat-intro h2 { margin:0 0 5px; font-size:1.45rem; }
        .overview-chat-intro p { margin:0; }
        .overview-chat-icon { display:grid; place-items:center; width:50px; height:50px; flex:0 0 50px; border-radius:50%; border:1px solid #4c94b2; background:radial-gradient(circle,#235a75,#0d2636); font-weight:700; font-size:1.3rem; }
        .overview-chat .chat-form label { margin:0 0 8px; color:#c4e5f4; font-weight:600; }
        .overview-chat .chat-controls { margin:0 0 16px; }
        .overview-chat .chat-controls input { min-height:52px; }
        .overview-chat .chat-send { padding-inline:22px; border-color:#65c6e8; background:#19536b; color:#eaffff; font-weight:700; }
        .overview-voice-controls { display:flex; flex-wrap:wrap; gap:10px; }
        .overview-voice-controls button { min-height:48px; }
        .overview-voice-controls .mic-start { background:#194d62; border-color:#58a9c7; font-weight:650; }
        .overview-voice-controls button:disabled { opacity:.5; cursor:not-allowed; }
        .overview-chat .mic-status { font-size:.85rem; margin:12px 0 0; }
        .overview-chat .chat-replies:not(:empty) { border-top:1px solid #28495b; margin-top:18px; padding-top:8px; }
        .overview-connection { padding:18px 22px; background:#0b1a25; }
        .overview-connection-heading { display:flex; align-items:center; gap:10px; margin-bottom:8px; }
        .overview-connection-heading h2 { margin:0; font-size:1rem; }
        .overview-connection-indicator { width:9px; height:9px; border-radius:50%; background:#6b9aaf; }
        .overview-connection .state { font-size:.95rem; }
        .overview-connection .detail { margin:6px 0 0; font-size:.85rem; }
        .overview-update-actions { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
        .audit-toolbar, .audit-routine-actions { display:flex; flex-wrap:wrap; align-items:center; gap:12px 16px; margin:12px 0; }
        .audit-routine-actions label, .audit-stale-label { display:inline-flex; align-items:center; gap:8px; min-height:40px; padding:4px 0; }
        .audit-routine-actions input[type="checkbox"], .audit-stale-label input { margin:0; width:18px; height:18px; }
        .audit-results { overflow-wrap:anywhere; }
        .script-sync { margin:0 0 18px; padding:12px 14px; border:1px solid #28495b; border-radius:12px; background:#0d1f2b; }
        .script-sync-row { display:grid; gap:8px; padding:10px 0; border-top:1px solid #1d3a4a; min-width:0; }
        .script-sync-row:first-of-type { border-top:0; }
        .script-sync-state { font-weight:650; }
        .script-sync-state.ok { color:#8fe3a8; } .script-sync-state.warn { color:#ffd27a; }
        .script-sync-actions { display:flex; flex-wrap:wrap; gap:8px; }
        .script-sync pre { max-height:260px; overflow:auto; margin:0; padding:8px; background:#081822; border-radius:8px; font-size:.78rem; white-space:pre; }
        .audit-routine > summary { line-height:1.4; }
        .audit-routine-id, .audit-routine-meta { display:block; margin:2px 0 0 1.1em; font-weight:400; }
        .audit-routine-id { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:.8rem; color:#8fb7c9; }
        .audit-routine-meta { font-size:.85rem; color:#a1ccdf; }
        .audit-routine-meta .audit-error { color:#ff9b9b; font-weight:650; }
        .audit-routine-meta .audit-warning { color:#ffd27a; font-weight:650; }
        .audit-unverified { margin:10px 0; padding:8px 12px; border:1px solid #28495b; border-radius:9px; background:#0d1f2b; }
        .audit-unverified > summary { cursor:pointer; color:#a1ccdf; }
        .audit-unverified ul { margin:4px 0 8px; padding-left:18px; }
        .audit-unverified code { font-size:.8rem; color:#8fb7c9; }
        @media(max-width:520px) { .overview-chat { padding:18px; } .overview-chat-intro { gap:10px; } .overview-chat-intro h2 { font-size:1.25rem; } .overview-chat .chat-controls { flex-wrap:wrap; } .overview-chat .chat-controls input { flex:1 1 100%; } .overview-chat .chat-send { width:100%; } .overview-voice-controls button { flex:1 1 100%; } .overview-connection { padding:16px 18px; } }
        .turn { padding:14px 0; border-top:1px solid #1d3d51; overflow-wrap:anywhere; }
        .turn p { margin:6px 0; white-space:pre-wrap; }
        .turn .reply { color:#a1ccdf; }
        .chat-controls { display:flex; gap:8px; margin:8px 0 14px; }
        .chat-controls input { flex:1; min-width:0; padding:12px; border-radius:9px; border:1px solid #315568; background:#102635; color:#e7f7ff; font:inherit; }
        .intents-list { display:grid; gap:12px; margin:12px 0 18px; }
        .intents-search { display:grid; gap:7px; color:#c7e6f3; font-weight:600; max-width:420px; }
        .intents-search input { min-height:40px; }
        .intent-row { display:grid; gap:6px; min-width:0; }
        .intent-row strong, .intent-row .intent-provenance { overflow-wrap:anywhere; }
        .intent-row .intent-provenance { margin:0; font-size:.85rem; }
        .intent-row { display:grid; gap:8px; padding:12px; border:1px solid #315568; border-radius:9px; }
        .intent-row input { width:100%; min-width:0; padding:12px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; }
        .settings-spotify { margin-top:18px; padding:14px 16px; border:1px solid #1d3d51; border-radius:12px; background:#0e202d; }
        .settings-spotify summary { cursor:pointer; font-weight:600; padding:4px 0; }
        .spotify-form { display:grid; gap:16px; margin-top:18px; }
        .spotify-form label { display:grid; gap:7px; color:#c7e6f3; font-weight:600; }
        .spotify-form input { display:block; width:100%; min-width:0; padding:12px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; font-weight:400; }
        .spotify-form input:focus-visible { outline:2px solid #91e3ff; outline-offset:2px; }
        .spotify-form button { justify-self:start; }
        .spotify-save-status { margin:12px 0 0; overflow-wrap:anywhere; }
        @media(max-width:520px) { .settings-spotify { padding:12px; } .spotify-form button { width:100%; } }
        .chat-form label { display:block; margin-top:14px; }
        .settings-spotify { margin-top:18px; padding:14px 16px; border:1px solid #1d3d51; border-radius:12px; background:#0e202d; }
        .settings-spotify summary { cursor:pointer; font-weight:600; padding:4px 0; }
        .spotify-form { display:grid; gap:16px; margin-top:18px; }
        .spotify-form label { display:grid; gap:7px; color:#c7e6f3; font-weight:600; }
        .spotify-form input { display:block; width:100%; min-width:0; padding:12px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; font-weight:400; }
        .spotify-form input:focus-visible { outline:2px solid #91e3ff; outline-offset:2px; }
        .spotify-form button { justify-self:start; }
        .spotify-save-status { margin:12px 0 0; overflow-wrap:anywhere; }
        @media(max-width:520px) { .settings-spotify { padding:12px; } .spotify-form button { width:100%; } }
        .chat-replies { margin-bottom:18px; }
        .player-row { display:grid; grid-template-columns:minmax(120px,1fr) minmax(160px,2fr); gap:12px; align-items:center; padding:12px 0; border-top:1px solid #1d3d51; }
        .player-row select { width:100%; min-width:0; padding:10px; border-radius:9px; border:1px solid #315568; background:#102635; color:#e7f7ff; font:inherit; }
        @media(max-width:520px) { .player-row { grid-template-columns:1fr; gap:6px; } }
        .history-actions { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:12px; }
        .timeline-filter,.timeline-speaker { min-width:0; max-width:100%; padding:9px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; }
        /* History: distinct section cards, readable collapsed rows, touch-friendly controls. */
        .timeline-subsection { margin:10px 0; padding:10px 12px; border:1px solid #315568; border-radius:10px; }
        .timeline-subsection > summary { cursor:pointer; font-weight:600; color:#c6eaf5; }
        .timeline-subsection > p { overflow-wrap:anywhere; }
        .timeline-subsection > summary:focus-visible { outline:2px solid #91e3ff; outline-offset:3px; border-radius:4px; }
        .timeline-subsection > summary:focus:not(:focus-visible) { outline:none; }
        .training-form { display:flex; flex-wrap:wrap; align-items:end; gap:12px; margin-top:12px; }
        .training-form label { display:grid; flex:1 1 240px; gap:8px; min-width:0; color:#c6eaf5; }
        .training-form input { width:100%; min-width:0; min-height:44px; padding:10px 12px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; }
        .training-form input:focus-visible { outline:2px solid #91e3ff; outline-offset:2px; }
        .training-form input::placeholder { color:#a1ccdf; opacity:1; }
        .training-form button { min-height:44px; }
        .training-form input:disabled, .training-form button:disabled { opacity:.5; cursor:not-allowed; }
        @media(max-width:520px) { .training-form button { width:100%; } }
        .timeline-list { display:grid; gap:12px; min-width:0; }
        .timeline-group { min-width:0; overflow:hidden; border:1px solid #315568; border-radius:14px; background:#0e2230; }
        .timeline-group[open] { border-color:#47758b; background:#0b1d29; }
        .timeline-group > summary { display:flex; align-items:center; gap:12px; list-style:none; cursor:pointer; padding:16px; font-weight:700; color:#e7f7ff; min-height:56px; }
        .timeline-group > summary::-webkit-details-marker, .timeline-entry > summary::-webkit-details-marker { display:none; }
        .timeline-group > summary::before, .timeline-entry > summary::before { content:''; width:9px; height:9px; flex:0 0 9px; border-right:2px solid #9dc9db; border-bottom:2px solid #9dc9db; transform:rotate(-45deg); transition:transform .15s ease; }
        .timeline-group[open] > summary::before, .timeline-entry[open] > summary::before { transform:rotate(45deg); }
        .timeline-group > summary:focus-visible, .timeline-entry > summary:focus-visible { outline:2px solid #76dbff; outline-offset:-3px; border-radius:12px; }
        .timeline-group > summary .timeline-count { margin-left:auto; padding:4px 10px; border-radius:999px; background:#1c4053; color:#c9eaf8; font-size:.78rem; font-weight:700; }
        .timeline-group[open] > summary { border-bottom:1px solid #28495b; }
        .timeline-group > .timeline-row, .timeline-group > .timeline-entry { margin:10px 12px; }
        .timeline-entry { border:1px solid #29495a; border-radius:10px; background:#102938; overflow:hidden; }
        .timeline-entry > summary { display:flex; align-items:flex-start; gap:12px; padding:13px 14px; cursor:pointer; list-style:none; line-height:1.45; overflow-wrap:anywhere; font-weight:550; }
        .timeline-entry > summary::before { margin-top:5px; }
        .timeline-entry[open] > summary { border-bottom:1px solid #29495a; }
        .timeline-entry > .timeline-row { padding:14px; border:0; }
        .timeline-group > .timeline-row { padding:14px; border-radius:10px; background:#102938; border-top:0; }
        .timeline-group .timeline-controls { gap:10px; }
        .timeline-group .timeline-controls button { min-height:42px; }
        @media(max-width:520px) { .timeline-group > summary { padding:14px; } .timeline-group > .timeline-row, .timeline-group > .timeline-entry { margin:8px; } .timeline-entry > summary { padding:12px; font-size:.94rem; } .timeline-entry > .timeline-row { padding:12px; } }
        .settings-sections { display:grid; gap:14px; margin-top:20px; }
        .settings-section { min-width:0; border:1px solid #315568; border-radius:14px; background:#0e2230; overflow:hidden; }
        .settings-section[open] { border-color:#47758b; }
        .settings-section > summary { display:flex; align-items:center; gap:14px; list-style:none; cursor:pointer; padding:18px; min-height:72px; }
        .settings-section > summary::-webkit-details-marker { display:none; }
        .settings-section > summary::after { content:''; flex:0 0 9px; width:9px; height:9px; border-right:2px solid #9dc9db; border-bottom:2px solid #9dc9db; transform:rotate(-45deg); margin-left:auto; }
        .settings-section[open] > summary::after { transform:rotate(45deg); }
        .settings-section > summary:focus-visible { outline:2px solid #76dbff; outline-offset:-3px; }
        .settings-section-icon { display:grid; place-items:center; flex:0 0 40px; height:40px; border-radius:10px; background:#16394b; color:#9ddcf3; font-size:1.25rem; }
        .settings-section-title { display:grid; gap:4px; min-width:0; font-weight:700; font-size:1rem; color:#e7f7ff; }
        .settings-section-title small { color:#a1ccdf; font-size:.8rem; font-weight:400; line-height:1.35; }
        .settings-section-content { padding:18px; border-top:1px solid #28495b; display:grid; gap:16px; min-width:0; }
        .settings-section-content > p, .settings-subsection > p { margin:0; }
        .settings-section-content > button, .settings-subsection > button { justify-self:start; }
        .settings-subsection { display:grid; gap:12px; min-width:0; }
        .settings-subsection + .settings-subsection { padding-top:20px; border-top:1px solid #28495b; }
        .settings-subsection h3 { margin:0; font-size:1rem; }
        /* Playlist curation follows the native Settings form layout, including iPhone. */
        .settings-section--playlists .settings-section-content { gap:18px; }
        .settings-section--playlists .playlists-help { line-height:1.5; font-size:.9rem; }
        .settings-section--playlists .playlists-toolbar { display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:end; gap:12px; margin:0; min-width:0; }
        .settings-section--playlists .playlists-category-field,
        .settings-section--playlists .playlists-add-form label { display:grid; gap:8px; min-width:0; color:#c7e6f3; font-weight:600; }
        .settings-section--playlists select, .settings-section--playlists input {
          display:block; width:100%; min-width:0; min-height:44px; padding:10px 12px;
          border:1px solid #315568; border-radius:9px; background:#102635;
          color:#e7f7ff; font:inherit; font-weight:400; }
        .settings-section--playlists select:focus-visible, .settings-section--playlists input:focus-visible { outline:2px solid #91e3ff; outline-offset:2px; }
        .settings-section--playlists .playlists-refresh { min-height:44px; white-space:normal; }
        .settings-section--playlists .playlists-status { margin:0; font-size:.9rem; line-height:1.4; }
        .settings-section--playlists .playlists-list { display:grid; gap:10px; min-width:0; }
        .settings-section--playlists .playlists-list > p { margin:0; }
        .settings-section--playlists .playlists-list > h3 { margin:12px 0 0; font-size:1rem; }
        .settings-section--playlists .playlists-list .player-row {
          display:flex; flex-wrap:wrap; align-items:center; gap:8px; min-width:0;
          border:1px solid #28495b; border-radius:10px; padding:12px; background:#102635; }
        .settings-section--playlists .playlists-list .player-row > .mono { flex:1 1 100%; min-width:0; overflow-wrap:anywhere; font-size:.86rem; }
        .settings-section--playlists .playlist-entry-title { flex:1 1 100%; min-width:0; font-weight:650; }
        .settings-section--playlists .playlist-entry-link { flex:1 1 100%; color:#9ddcf3; font-size:.85rem; }
        .settings-section--playlists .playlists-list .player-row button { min-height:40px; }
        .settings-section--playlists .playlists-add-form { display:grid; gap:12px; min-width:0; margin:0; padding-top:16px; border-top:1px solid #28495b; }
        .settings-section--playlists .playlists-add-form button { justify-self:start; min-height:44px; }
        @media(max-width:520px) {
          .settings-section--playlists .playlists-toolbar { grid-template-columns:minmax(0,1fr); }
          .settings-section--playlists .playlists-refresh,
          .settings-section--playlists .playlists-add-form button { width:100%; }
          .settings-section--playlists .playlists-list .player-row button { flex:1 1 auto; }
        }
        .settings-section--logs .declan-log-controls { display:flex; gap:10px; flex-wrap:wrap; align-items:end; }
        .settings-section--logs .declan-log-controls label { display:grid; gap:6px; flex:1 1 130px; min-width:0; }
        .settings-section--logs .declan-log-controls select { min-height:44px; width:100%; background:#102635; color:#e7f7ff; border:1px solid #315568; border-radius:9px; padding:8px; font:inherit; }
        .settings-section--logs .declan-log-controls button { min-height:44px; }
        .settings-section--logs .declan-logs-output { max-height:380px; overflow:auto; padding:12px; background:#081924; border:1px solid #315568; border-radius:10px; white-space:pre-wrap; overflow-wrap:anywhere; font-size:.78rem; line-height:1.55; margin:0; }
        @media(max-width:520px) { .settings-section--logs .declan-log-controls button { flex:1 1 100%; } }
        .settings-section pre, .settings-section input { max-width:100%; }
        @media(max-width:520px) { .settings-section > summary { padding:14px; gap:10px; } .settings-section-content { padding:14px; } .settings-section-icon { flex-basis:34px; height:34px; } }
        .timeline-row { border-top:1px solid #1d3d51; padding:14px 0; overflow-wrap:anywhere; }
        .timeline-row p { margin:6px 0; white-space:pre-wrap; }
        .timeline-row--pending { border-left:3px solid #e6b85c; padding-left:12px; }
        .timeline-row--confirmed { border-left:3px solid #5bbba7; padding-left:12px; }
        .timeline-row--rejected { border-left:3px solid #8295a0; padding-left:12px; }
        .timeline-status-label { display:inline-flex; align-items:center; border-radius:6px; padding:3px 8px; font-size:.8rem; font-weight:700; letter-spacing:.01em; }
        .timeline-status-label--pending { color:#ffe0a0; background:#624719; }
        .timeline-status-label--confirmed { color:#b5f5e4; background:#164d44; }
        .timeline-status-label--rejected { color:#e0e7ed; background:#36434b; }
        .timeline-heading { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:6px; }
        .timeline-heading .muted { font-size:.8rem; }
        .timeline-controls { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-top:8px; }
        .timeline-row details { margin-top:8px; color:#a1ccdf; }
        .timeline-row summary,.timeline-management summary { cursor:pointer; padding:7px 0; }
        .timeline-management { border-top:1px solid #1d3d51; margin-top:16px; }
        .timeline-management-body { padding:12px 0; }
        @media(max-width:520px) { .timeline-controls button { padding:8px 10px; } }
        @media(max-width:800px) { .menu {display:inline-flex;} .wrap {padding:12px 12px 40px;} }
      
        /* AI Settings use the same cards, spacing and form controls as other native Settings. */
        .understanding { display:grid; gap:10px; margin:0 0 18px; padding:14px; border:1px solid rgba(100,200,233,.25); border-radius:12px; min-width:0; }
        .understanding h3 { margin:0; font-size:1rem; color:#e7f7ff; }
        .understanding p { margin:0; line-height:1.5; overflow-wrap:anywhere; }
        .understanding ol { margin:0; padding-left:22px; display:grid; gap:4px; }
        .understanding li { overflow-wrap:anywhere; }
        .understanding .understanding-headline { font-size:1.05rem; font-weight:650; color:#c7e6f3; }
        .command-style-form { display:grid; gap:10px; min-width:0; margin-top:14px; }
        .command-style-form label { display:grid; gap:7px; color:#c7e6f3; font-weight:600; }
        .command-style-form select { max-width:100%; min-height:40px; }
        .command-style-form button { justify-self:start; min-height:44px; }
        .household-form { display:grid; gap:10px; min-width:0; }
        .household-form label { display:grid; gap:7px; min-width:0; color:#c7e6f3; font-weight:600; }
        .household-form select { width:100%; max-width:100%; min-height:40px; }
        .household-form button { justify-self:start; min-height:44px; }
        .household-form .household-toggle { display:flex; align-items:center; gap:10px; }
        .quiet-now[hidden], .calendar-mute[hidden], .quiet-now [hidden], .calendar-mute [hidden] { display:none; }
        .quiet-now-status, .calendar-mute-status { margin:0 0 8px; font-weight:600; }
        .quiet-now button, .calendar-mute button, .calendar-mute select { min-height:44px; }
        .quiet-hours { margin-bottom:14px; }
        .joint-theme-form { margin-top:12px; }
        .quiet-form { display:grid; gap:10px; min-width:0; }
        .quiet-form label { display:grid; gap:7px; min-width:0; color:#c7e6f3; font-weight:600; }
        .quiet-form .muted { margin:0; }
        .quiet-form button { justify-self:start; min-height:44px; }
        .quiet-form output { min-width:9ch; }
        .quiet-times { display:flex; flex-wrap:wrap; gap:14px; }
        .quiet-form [hidden] { display:none; }
        .quiet-form .household-toggle { display:flex; align-items:center; gap:10px; }
        .quiet-rooms { display:grid; gap:10px; min-width:0; margin:0; padding:10px 12px; border:1px solid rgba(145,227,255,.18); border-radius:10px; }
        .quiet-rooms legend { color:#c7e6f3; font-weight:650; padding:0 6px; }
        .quiet-rooms-list { display:grid; gap:10px; min-width:0; }
        .clip-picker { grid-column:1 / -1; display:grid; gap:8px; min-width:0; padding:10px; border:1px solid rgba(145,227,255,.18); border-radius:10px; }
        .clip-picker[hidden] { display:none; }
        .clip-picker ul { list-style:none; display:grid; gap:6px; max-height:280px; overflow:auto; margin:0; padding:0; }
        .clip-picker li button { width:100%; min-height:44px; text-align:left; overflow-wrap:anywhere; }
        .clip-picker-actions { display:flex; flex-wrap:wrap; gap:8px; }
        .clip-picker-actions button { min-height:44px; }
        .household-form input[type=number] { max-width:8rem; min-height:40px; }
        .renewals-form, .renewals-connect-form { display:grid; gap:10px; min-width:0; margin:10px 0; }
        .renewals-form label, .renewals-connect-form label { display:grid; gap:7px; min-width:0; color:#c7e6f3; font-weight:600; }
        .renewals-form .household-toggle { display:flex; align-items:center; gap:10px; }
        .renewals-form button, .renewals-connect-form button, .renewals-check { justify-self:start; min-height:44px; }
        .renewals-list select { max-width:16rem; min-height:40px; }
        .paprika-facts { display:grid; grid-template-columns:max-content 1fr; gap:8px 16px; margin:0; }
        .paprika-facts dt { color:#a1ccdf; font-weight:600; }
        .paprika-facts dd { margin:0; color:#e7f7ff; }
        .paprika-actions { display:flex; flex-wrap:wrap; align-items:center; gap:12px; }
        .paprika-sync { min-height:44px; }
        .paprika-browse { color:#91e3ff; }
        .paprika-find, .paprika-bin { min-height:44px; }
        .paprika-dupes { display:grid; gap:12px; margin:0; padding:0; list-style:none; }
        .paprika-dupe { display:grid; gap:6px; padding:12px; border:1px solid rgba(145,227,255,.25); border-radius:12px; }
        .paprika-dupe-why { color:#a1ccdf; font-size:.9em; }
        .paprika-dupe label { display:flex; align-items:center; gap:10px; min-height:36px; color:#e7f7ff; }
        .paprika-dupe-meta { color:#a1ccdf; font-size:.85em; }
        .heating-control { display:grid; gap:14px; min-width:0; margin:12px 0; padding:16px; border:1px solid rgba(145,227,255,.25); border-radius:14px; background:rgba(145,227,255,.05); }
        .heating-reading { display:flex; flex-wrap:wrap; align-items:baseline; gap:6px 16px; }
        .heating-current { font-size:3rem; font-weight:700; line-height:1; color:#e8f7fd; font-variant-numeric:tabular-nums; }
        .heating-target { color:#c7e6f3; font-weight:600; }
        .heating-badge { display:inline-block; padding:3px 10px; border-radius:999px; border:1px solid rgba(145,227,255,.35); font-size:.85rem; font-weight:700; }
        .heating-badge.on { background:rgba(255,150,80,.2); border-color:#ff9a57; color:#ffd2b3; }
        .heating-mode { font-weight:600; }
        .heating-setter { display:flex; flex-wrap:wrap; align-items:center; gap:10px; }
        .heating-setter button { min-width:44px; min-height:44px; font-size:1.2rem; font-weight:700; }
        .heating-setter output { min-width:5.5rem; text-align:center; font-size:1.6rem; font-weight:700; font-variant-numeric:tabular-nums; }
        .heating-setter .heating-hold { font-size:1rem; }
        .heating-control-status:empty { display:none; }
        .heating-actions { display:flex; flex-wrap:wrap; gap:10px; }
        .heating-actions button { min-height:44px; }
        .heating-actions button[hidden] { display:none; }
        .heating-form { display:grid; gap:10px; min-width:0; margin:10px 0; }
        .heating-form .household-toggle { display:flex; align-items:center; gap:10px; color:#c7e6f3; font-weight:600; }
        .heating-form > button { justify-self:start; min-height:44px; }
        .heating-between { display:flex; flex-wrap:wrap; align-items:center; gap:10px; color:#c7e6f3; font-weight:600; }
        .heating-between input { min-height:40px; max-width:6rem; }
        .heating-periods { display:grid; gap:10px; min-width:0; }
        .heating-period { display:flex; flex-wrap:wrap; align-items:center; gap:10px; min-width:0; padding:10px 12px; border:1px solid rgba(145,227,255,.18); border-radius:10px; }
        .heating-days { display:flex; flex-wrap:wrap; gap:4px; }
        .heating-days label { display:flex; align-items:center; justify-content:center; min-width:36px; min-height:40px; border:1px solid rgba(145,227,255,.3); border-radius:8px; cursor:pointer; font-weight:600; }
        .heating-days input { position:absolute; opacity:0; width:1px; height:1px; }
        .heating-days label:has(input:checked) { background:rgba(145,227,255,.25); border-color:#91e3ff; }
        .heating-days label:has(input:focus-visible) { outline:2px solid #91e3ff; outline-offset:2px; }
        .heating-field { display:flex; align-items:center; gap:6px; white-space:nowrap; }
        .heating-period input[type=time] { min-height:40px; }
        .heating-period input[type=number] { max-width:6rem; min-height:40px; }
        .heating-script pre { overflow-x:auto; padding:10px; border-radius:8px; background:rgba(0,0,0,.3); font-size:.8rem; }
        .personality-form { display:grid; gap:12px; min-width:0; margin-top:10px; }
        .personality-columns { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:14px; min-width:0; }
        .personality-columns fieldset { display:grid; gap:10px; min-width:0; margin:0; padding:10px 12px; border:1px solid rgba(145,227,255,.18); border-radius:10px; }
        .personality-columns legend { color:#c7e6f3; font-weight:650; padding:0 6px; }
        .personality-slider { display:grid; gap:4px; min-width:0; color:#c7e6f3; font-weight:600; }
        .personality-slider small { color:#8fb3c4; font-weight:400; }
        .personality-row { display:flex; align-items:center; gap:10px; min-width:0; }
        .personality-row input[type=range] { flex:1; min-width:0; min-height:32px; }
        .personality-row output { min-width:2ch; text-align:right; font-variant-numeric:tabular-nums; }
        .personality-buttons { display:flex; flex-wrap:wrap; gap:10px; }
        .personality-buttons button { min-height:44px; }
        .fresh-lines-list { display:grid; gap:8px; margin-top:10px; min-width:0; }
        .fresh-line { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:10px; align-items:center; padding:8px 10px; border:1px solid rgba(145,227,255,.18); border-radius:10px; }
        .fresh-line small { display:block; color:#8fb3c4; }
        .fresh-line span { overflow-wrap:anywhere; }
        .fresh-line[hidden] { display:none; }
        .theme-row .theme-last { grid-column:1 / -1; }
        .music-settings-form { display:grid; gap:12px; min-width:0; }
        .music-settings-form .music-toggle { display:flex; align-items:center; gap:10px; min-width:0; line-height:1.45; color:#c7e6f3; font-weight:650; }
        .music-settings-form input[type=checkbox] { width:18px; height:18px; flex:0 0 18px; margin:0; accent-color:#64c8e9; }
        .music-settings-form .muted { margin:0 0 4px 28px; line-height:1.55; font-size:.9rem; }
        .music-settings-form .music-save { justify-self:start; min-height:44px; }
        @media(max-width:520px) { .music-settings-form .music-save { width:100%; } .music-settings-form .muted { margin-left:0; } }
        .ai-settings-form { display:grid; gap:16px; min-width:0; }
        .chat-settings-form { display:grid; gap:12px; min-width:0; margin:18px 0; }
        .chat-settings-form h3 { margin:0; font-size:1rem; color:#e7f7ff; }
        .chat-settings-form .ai-field { display:grid; gap:7px; color:#c7e6f3; font-weight:600; max-width:240px; }
        .chat-settings-form .ai-toggle { display:flex; gap:10px; align-items:center; color:#c7e6f3; font-weight:650; }
        .chat-settings-form button { justify-self:start; min-height:44px; }
        .ai-settings-form .ai-field { display:grid; gap:7px; min-width:0; color:#c7e6f3; font-weight:600; }
        .ai-settings-form .ai-field input, .ai-settings-form .ai-field select,
        .ai-key-form input { display:block; width:100%; min-width:0; min-height:44px; padding:10px 12px; border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff; font:inherit; font-weight:400; }
        .ai-settings-form input:focus-visible, .ai-settings-form select:focus-visible { outline:2px solid #91e3ff; outline-offset:2px; }
        .ai-settings-form input[type=checkbox] { width:18px; height:18px; flex:0 0 18px; margin:0; accent-color:#64c8e9; }
        .ai-settings-form .ai-toggle, .ai-options label, .ai-domain-grid label { display:flex; align-items:center; gap:10px; min-width:0; line-height:1.45; color:#c7e6f3; }
        .ai-settings-form .ai-toggle { font-weight:650; }
        .ai-domains { min-width:0; margin:0; padding:14px; border:1px solid #315568; border-radius:10px; }
        .ai-domains legend { padding:0 7px; font-weight:650; color:#c7e6f3; }
        .ai-domain-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px; }
        .ai-options { display:grid; gap:14px; }
        .ai-settings-form > .muted { margin:0; line-height:1.55; font-size:.9rem; }
        .ai-settings-form .ai-save { justify-self:start; min-height:44px; }
        .ai-key-section { margin:0; }
        .ai-key-form { min-width:0; }
        @media(max-width:520px) { .ai-domain-grid { grid-template-columns:1fr; } .ai-settings-form .ai-save { width:100%; } }
        /* Form baseline: every text field, number, date, search and dropdown gets the theme and never
           grows wider than its card. :where() keeps specificity at zero, so section styles still win. */
        :where(input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=color]):not([type=file]), select, textarea) {
          box-sizing:border-box; max-width:100%; min-width:0; min-height:44px; padding:10px 12px;
          border:1px solid #315568; border-radius:9px; background:#102635; color:#e7f7ff;
          font:inherit; font-weight:400; color-scheme:dark;
        }
        :where(input, select, textarea):focus-visible { outline:2px solid #91e3ff; outline-offset:2px; }
        :where(input, textarea)::placeholder { color:#a1ccdf; opacity:1; }
        :where(select) { text-overflow:ellipsis; }
        /* Grid and flex items default to their content's width; a long option would widen the whole card. */
        :where(label, form, fieldset, details) { min-width:0; }
        .settings-section-content > *, .settings-subsection > * { min-width:0; max-width:100%; }
        /* Long IDs (media-source://..., entity IDs) wrap instead of running off the card. */
        .settings-section-content p, .settings-section-content label, .panel p { overflow-wrap:anywhere; }
        .panel a, .settings-section a { color:#91e3ff; text-underline-offset:3px; }
        .panel a:visited, .settings-section a:visited { color:#b9a8ff; }
        /* iOS draws date fields at a fixed native width and ignores width:100% unless the native look is off. */
        input[type=date] { -webkit-appearance:none; appearance:none; display:block; width:100%; text-align:left; }
        input[type=date]::-webkit-date-and-time-value { text-align:left; }
        input[type=search] { -webkit-appearance:none; appearance:none; }
        /* A label wrapping a long dropdown must not size itself to the longest option. */
        .update-controls > label { display:grid; gap:7px; flex:1 1 100%; min-width:0; color:#c7e6f3; font-weight:600; }
        .update-controls > label > select { width:100%; }
        .chat-settings-form .ai-field { max-width:100%; }
        .chat-settings-form .ai-field input { width:100%; max-width:240px; }
        .command-style-form { display:grid; gap:10px; min-width:0; }
        .command-style-form label { display:grid; gap:7px; min-width:0; color:#c7e6f3; font-weight:600; }
        .command-style-form select { width:100%; }
        .command-style-form .muted { margin:0; line-height:1.55; overflow-wrap:anywhere; }
        .command-style-form button { justify-self:start; min-height:44px; }
        .intents-search { max-width:100%; }
        .intents-search input { width:100%; max-width:420px; }
        @media(max-width:520px) { .command-style-form button { width:100%; } }
</style>
      <div class="wrap">
        <header>
          <button class="menu" type="button" aria-label="Open Home Assistant sidebar">☰</button>
          <div class="brand"><span class="orb declan-mark" aria-hidden="true"><svg viewBox="0 0 48 48" width="32" height="32" fill="none"><path d="M14 8h11c10 0 17 7 17 16s-7 16-17 16H14V8Z" stroke="currentColor" stroke-width="4"/><path d="M21 16h4c5 0 8 3 8 8s-3 8-8 8h-4V16Z" fill="currentColor"/></svg></span><h1>DECLAN <small>2.0</small></h1></div>
          <button class="refresh connection-action" type="button" aria-label="Check Declan connection" title="Check Declan connection"><span class="connection-dot" aria-hidden="true"></span><span class="connection-action-label">Check status</span></button>
          <button class="page-menu-toggle" type="button" aria-label="Open Declan pages" aria-controls="declan-pages" aria-expanded="false" title="Pages and settings"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06-2 2-.06-.06A1.7 1.7 0 0 0 15.86 18l-.06.02V21h-3v-.1a1.7 1.7 0 0 0-1.3-1.65 1.7 1.7 0 0 0-1.86.33l-.07.07-2-2 .07-.07A1.7 1.7 0 0 0 7.98 15.7L7.96 15H5v-3h.1a1.7 1.7 0 0 0 1.65-1.3 1.7 1.7 0 0 0-.33-1.86l-.07-.07 2-2 .07.07A1.7 1.7 0 0 0 10.3 7.2L11 7V4h3v.1a1.7 1.7 0 0 0 1.3 1.65 1.7 1.7 0 0 0 1.86-.33l.07-.07 2 2-.07.07A1.7 1.7 0 0 0 18.8 9.3L19 10h2v3h-.1A1.7 1.7 0 0 0 19.4 15Z"/></svg></button>
        </header>
        <nav id="declan-pages" class="page-navigation" aria-label="Declan pages" hidden>
          <button type="button" class="page-choice" data-page="overview">Overview</button>
          <button type="button" class="page-choice" data-page="conversations">History</button>
          <button type="button" class="page-choice" data-page="players">Media players</button>
          <button type="button" class="page-choice" data-page="audit">Home Assistant Audit</button>
          <button type="button" class="page-choice" data-page="responses">Responses</button>
          <button type="button" class="page-choice" data-page="settings">Settings</button>
          <button type="button" class="page-choice" data-page="updates">Updates</button>
        </nav>
        <section class="panel overview-panel" id="panel-overview" role="region" aria-label="Declan page">
          <div class="overview-chat card">
            <div class="overview-chat-intro"><span class="overview-chat-icon" aria-hidden="true">D</span><div><h2 class="overview-chat-heading">Talk to Declan</h2><p class="muted">Ask a question, give a command or start speaking.</p></div></div>
            <form class="chat-form" aria-label="Chat with Declan">
              <label for="native-chat-input">Your message</label>
              <div class="chat-controls"><input id="native-chat-input" maxlength="1000" required placeholder="What can I help with?" autocomplete="off"><button class="chat-send" type="submit">Send</button></div>
            </form>
            <div class="overview-voice-controls"><button class="mic-start" type="button">🎙 Speak to Declan</button><button class="mic-stop" type="button" disabled>Stop and transcribe</button></div>
            <p class="mic-status muted" role="status" aria-live="polite">Voice messages can be up to 20 seconds.</p>
            <p class="chat-status muted" role="status" aria-live="polite"></p>
            <div class="chat-replies" aria-label="Current chat"></div>
          </div>
          <div class="overview-connection card">
            <div class="overview-connection-heading"><h2>Connection status</h2><span class="overview-connection-indicator" aria-hidden="true"></span></div>
            <div class="state" role="status" aria-live="polite">Waiting for Home Assistant…</div>
            <p class="detail muted">Checking the Declan backend through Home Assistant.</p>
            <p class="overview-update-status muted" role="status" aria-live="polite">Updates have not been checked.</p>
            <div class="overview-update-actions"><button type="button" class="overview-update-check">Check for updates</button><button type="button" class="overview-update-open">Open Updates</button></div>
          </div>
        </section>
        <section class="card panel" id="panel-conversations" role="region" aria-label="Declan page" hidden>
          <h2>Chat History</h2>
          <div class="understanding" aria-label="How well Declan understood requests">
            <h3>Understanding</h3>
            <p class="understanding-headline" role="status" aria-live="polite">Open History to load the last four weeks.</p>
            <p class="understanding-weeks muted"></p>
            <div class="understanding-phrases"></div>
            <p class="understanding-voice-match muted"></p>
            <p class="understanding-conversation muted"></p>
          </div>
          <div class="history-actions"><button class="timeline-refresh" type="button">Refresh</button></div>
          <p class="timeline-status muted" role="status" aria-live="polite">Open History to load the last seven days.</p>
          <div class="timeline-list" aria-label="Requests from the last 7 days"></div>
        </section>
        <section class="panel card" id="panel-responses" hidden>
          <h2>Responses</h2>
          <p class="muted">Choose an everyday command or Home Assistant routine. Edit its sass, Guest Mode and failure responses. Command replies keep the factual result or error. Changes take effect after saving.</p>
          <div class="update-controls">
            <label>Response for <select class="responses-routine updates-select" aria-label="Routine or command"><option value="">Select a command or routine</option></select></label>
            <button type="button" class="responses-reload">Reload responses</button>
            <button type="button" class="responses-save" disabled>Save responses</button>
          </div>
          <p class="responses-status muted" role="status" aria-live="polite"></p>
          <div class="responses-editor"></div>
        </section>
        <section class="card panel" id="panel-audit" role="region" aria-label="Home Assistant Audit" hidden>
          <h2>Home Assistant Audit</h2>
          <p class="muted">Read-only snapshot of loaded scripts, automations and entities. No routines are run or changed. Finished traces do not verify device success. Retained traces may describe older configuration.</p>
          <div class="script-sync">
            <h3>Declan scripts and automations</h3>
            <p class="muted">Your scripts and automations, compared with the versions that came with this Declan release. Home Assistant is the master copy. "Apply in Home Assistant" backs up the file first. Security, backup and webhook automations are not included, because the repo is public. CAR_ID and similar names stand in for your private IDs.</p>
            <button type="button" class="script-sync-refresh">Check now</button>
            <p class="script-sync-status muted" role="status" aria-live="polite"></p>
            <div class="script-sync-list"></div>
          </div>
          <button type="button" class="audit-refresh">Refresh audit</button>
          <div class="audit-toolbar"><label>Show <select class="audit-review-filter"><option value="unreviewed">Unreviewed routines</option><option value="all">All routines</option><option value="reviewed">Reviewed</option></select></label>
          <label class="audit-stale-label"><input type="checkbox" class="audit-show-stale"> Show stale entity records</label></div>
          <p class="audit-status" role="status" aria-live="polite">Open this page to inspect Home Assistant.</p>
          <label>Search names, entities or findings <input class="audit-search" type="search" style="width:100%;padding:10px;margin:10px 0;background:#102635;color:#e7f7ff;border:1px solid #315568;border-radius:9px"></label>
          <button type="button" class="audit-search-clear" hidden>Clear search</button>
          <p class="audit-filter-status" aria-live="polite"></p>
          <div class="audit-results"></div>
        </section>
        <section class="card panel" id="panel-players" role="region" aria-label="Declan page" hidden>
          <h2>Approved media players</h2>
          <p class="muted">Choose which Music Assistant player Declan may use for each Home Assistant area. Players that are offline are hidden. Save to apply changes.</p>
          <div class="history-actions"><button type="button" class="players-refresh">Refresh players</button><button type="button" class="players-save" disabled>Save mappings</button></div>
          <p class="players-status muted" role="status" aria-live="polite">Open this tab to load areas and players.</p>
          <div class="players-list"></div>
        </section>
        <section class="card panel" id="panel-settings" role="region" aria-label="Declan page" hidden>
          <h2>Settings</h2>
          <div class="settings-sections">
          <details class="settings-section settings-section--ai">
            <summary><span class="settings-section-icon" aria-hidden="true">✦</span><span class="settings-section-title">AI Intelligence<small>OpenAI fallback, permissions and spending</small></span></summary>
            <div class="settings-section-content">
              <form class="ai-settings-form">
                <label class="ai-toggle"><input type="checkbox" name="enabled"><span>Enable OpenAI fallback</span></label>
                <label class="ai-field"><span>Model ID</span> <input name="model" maxlength="80" list="ai-model-examples" required></label>
                <datalist id="ai-model-examples"><option value="gpt-5-mini"></option><option value="gpt-6-luna"></option></datalist>
                <label class="ai-field"><span>Input price (USD per million tokens)</span><input name="input_usd_per_million" inputmode="decimal"></label>
                <label class="ai-field"><span>Output price (USD per million tokens)</span><input name="output_usd_per_million" inputmode="decimal"></label>
                <label class="ai-field"><span>Reasoning setting supported by this model</span><select name="reasoning_effort"><option value="">Do not send a reasoning setting</option><option value="none">None</option><option value="minimal">Minimal</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
                <label class="ai-field"><span>Model lifecycle</span><select name="model_status"><option value="active">Active</option><option value="deprecated">Deprecated (plan a replacement)</option><option value="retired">Retired (block AI requests)</option></select></label>
                <label class="ai-field"><span>Stop using this model on (UTC, optional)</span><input name="retire_on" type="date"></label>
                <p class="ai-model-notice muted" role="status"></p>
                <p class="muted">Verify current standard text prices and model capabilities with OpenAI. These are owner-maintained estimates, not a provider bill. Changing model clears prices so they must be reviewed; Declan never switches models automatically.</p>
                <label class="ai-field"><span>Monthly budget (USD)</span> <input name="monthly_budget_usd" inputmode="decimal" required></label>
                <label class="ai-field"><span>Maximum per request (USD)</span> <input name="request_ceiling_usd" inputmode="decimal" required></label>
                <label class="ai-field"><span>Maximum actions</span> <input name="max_actions" type="number" min="1" max="8" required></label>
                <fieldset class="ai-domains"><legend>AI permitted device categories</legend><div class="ai-domain-grid">
                  <label><input type="checkbox" name="domain_light"> Lights</label>
                  <label><input type="checkbox" name="domain_switch"> Switches</label>
                  <label><input type="checkbox" name="domain_fan"> Fans</label>
                  <label><input type="checkbox" name="domain_cover"> Covers</label>
                </div></fieldset>
                <p class="muted">Sensitive mapped routines use Declan’s existing confirmation flow. AI cannot directly run scripts or garage/gate controls. Use Home Assistant directly for these covers; saying yes to AI does not authorise them. Ambiguous requests trigger clarification.</p>
                <div class="ai-options"><label><input type="checkbox" name="diagnostics"> Record diagnostics</label>
                <label><input type="checkbox" name="show_proposals"> Show AI proposals in History</label></div>
                <button class="ai-save" type="submit">Save AI settings</button>
              </form>
              <p class="ai-settings-status muted" role="status" aria-live="polite">Open Settings to load AI configuration.</p><p class="ai-usage muted">Monthly usage unavailable.</p>
              <form class="chat-settings-form">
                <h3>Conversation</h3>
                <label class="ai-toggle"><input type="checkbox" name="chat_enabled"><span>Let Declan understand everyday speech</span></label>
                <p class="muted">When a request isn't an exact command ("it's dark in here", "put some music on", "what can you do?"), Declan works out what you mean using the room you're in, your exposed devices, music rooms and routines. He then acts, asks a short question ("the spots or the pendant?") or answers. Exact commands stay instant and local. Devices change only through the same checks as other commands. Sensitive routines still need a spoken yes, and garage/gate covers stay blocked. Uses the model and API key above; each request counts towards the monthly AI budget and the budget below.</p>
                <p class="muted"><a href="https://github.com/NeoWeb-JP/Declan-2.0/blob/main/docs/talking-to-declan.md" target="_blank" rel="noopener noreferrer">Talking to Declan: example phrases and how Conversation behaves</a></p>
                <label class="ai-field"><span>Monthly conversation budget (USD)</span><input name="chat_budget" inputmode="decimal" required></label>
                <button type="submit">Save conversation settings</button>
                <p class="chat-settings-status muted" role="status" aria-live="polite"></p>
              </form>
              <details class="settings-spotify ai-key-section"><summary>Replace OpenAI API key</summary>
                <form class="ai-key-form spotify-form" autocomplete="off">
                  <label>New OpenAI API key <input type="password" name="api_key" autocomplete="new-password" minlength="19" maxlength="260" required></label>
                  <button type="submit">Replace API key</button>
                </form>
                <p class="ai-key-status muted" role="status" aria-live="polite"></p>
              </details>
            </div>
          </details>

            <details class="settings-section settings-section--voice">
              <summary><span class="settings-section-icon" aria-hidden="true">◉</span><span class="settings-section-title">Voice &amp; learning<small>Command style and learned commands</small></span></summary>
              <div class="settings-section-content">
                <div class="settings-subsection"><h3>Voice commands</h3><p class="muted">Who is talking comes from Kiosk Satellite Ground Control's Voice Match.</p>
                  <form class="command-style-form">
                    <label>Voice command style<select name="style">
                      <option value="any">Any wording (default)</option>
                      <option value="question">Must start with a question ("can you…", "could you…")</option>
                      <option value="my_bru">Must end with "my bru"</option>
                      <option value="either">Either a question or "my bru"</option>
                    </select></label>
                    <p class="muted">Applies to satellites and Echo Shows only, not typed chat. A command in another style is ignored silently: nothing runs and Declan stops listening. "Stop", "cancel", yes/no answers, real questions ("what time is it") and replies to Declan's own questions always work.</p>
                    <button type="submit">Save command style</button>
                    <p class="command-style-status muted" role="status" aria-live="polite"></p>
                  </form>
                </div>
                <div class="settings-subsection"><h3>Learned commands</h3><p class="muted">Every phrase Declan has learned, however old, with when and how it was last trained. Edit the command or forget the phrase.</p>
                  <label class="intents-search">Search learned phrases<input type="search" class="intents-filter" maxlength="120" autocomplete="off"></label>
                  <button class="intents-refresh" type="button">Refresh learned commands</button>
                  <p class="intents-status muted" role="status" aria-live="polite"></p>
                  <div class="intents-list" aria-label="Learned commands"></div>
                </div>
              </div>
            </details>
            <details class="settings-section settings-section--music">
              <summary><span class="settings-section-icon" aria-hidden="true">♪</span><span class="settings-section-title">Music behaviour<small>Reply speed, start volume and who searches for music</small></span></summary>
              <div class="settings-section-content">
                <form class="music-settings-form">
                  <label class="music-toggle"><input type="checkbox" name="reply_first"> Reply as soon as music is requested</label>
                  <p class="muted">Declan says "Starting…" once Music Assistant accepts the request and checks playback in the background. A failed start is announced on the speaker. Turn off to wait until playback is confirmed (slower).</p>
                  <label class="music-toggle"><input type="checkbox" name="music_assistant_search"> Let Music Assistant search for music</label>
                  <p class="muted">"Play X" is sent to Music Assistant with the speaker that heard you, or the room, everywhere, upstairs or downstairs. Declan's Spotify search, curated playlists, saved links and disliked list are skipped. Radio and moving the current queue are unchanged.</p>
                  <label class="ai-field music-start-volume"><span>Start volume (%)</span><input name="start_volume" type="number" min="0" max="100" step="1" inputmode="numeric"></label>
                  <p class="muted">Before music starts, any speaker louder than this is turned down to it. Quieter speakers are left alone. 0 turns this off.</p>
                  <button class="music-save" type="submit">Save music settings</button>
                </form>
                <p class="music-settings-status muted" role="status" aria-live="polite">Open Settings to load music settings.</p>
                <details class="blocked-artists"><summary>Blocked artists</summary>
                  <p class="muted">Artists blocked by saying "don't play this artist again". Declan skips them whenever they come up.</p>
                  <div class="fresh-lines-list blocked-artists-list" aria-label="Blocked artists"></div>
                </details>
              </div>
            </details>
            <details class="settings-section settings-section--household">
              <summary><span class="settings-section-icon" aria-hidden="true">⌂</span><span class="settings-section-title">Household<small>Quiet hours and volume, personality, people and pets, guests, fresh sass, Christmas and the guest Wi-Fi</small></span></summary>
              <div class="settings-section-content">
                <details class="quiet-hours" open><summary>Quiet hours and volume</summary>
                  <p class="muted">In quiet hours Declan speaks more quietly, and doesn't make routine announcements, use the intercom or play entrance themes. Smoke, carbon monoxide and security announcements still come through.</p>
                  <div class="quiet-now" hidden>
                    <p class="quiet-now-status" role="status" aria-live="polite"></p>
                    <div class="history-actions">
                      <button type="button" class="quiet-now-on">Quiet time now</button>
                      <button type="button" class="quiet-now-off">End quiet time</button>
                      <button type="button" class="quiet-now-normal">Back to normal hours</button>
                    </div>
                  </div>
                  <form class="quiet-form">
                    <div class="quiet-times quiet-times-field">
                      <label>From<input name="quiet_start" type="time" required></label>
                      <label>Until<input name="quiet_end" type="time" required></label>
                    </div>
                    <p class="muted quiet-times-field">Set both to the same time for no quiet hours. The morning greeting and all-day calendar events start at 07:00, or when quiet hours end if that's later. By voice: "quiet time now", "quiet time for 2 hours", "end quiet time", "no quiet hours tonight", "when are quiet hours?".</p>
                    <label class="household-toggle quiet-weekend-field"><input type="checkbox" name="quiet_weekend"> Different times on Friday and Saturday nights</label>
                    <div class="quiet-times quiet-weekend-times">
                      <label>Weekend from<input name="quiet_weekend_start" type="time" required></label>
                      <label>Weekend until<input name="quiet_weekend_end" type="time" required></label>
                    </div>
                    <label class="quiet-times-field">Declan's voice<span class="personality-row"><input name="quiet_voice" type="range" min="5" max="100" step="5"><output></output></span></label>
                    <p class="muted quiet-times-field">How loud his voice is in quiet hours, compared with the daytime.</p>
                    <label>Satellite volume<span class="personality-row"><input name="quiet_volume" type="range" min="0" max="100" step="5"><output></output></span></label>
                    <p class="muted">Each Kiosk Satellite's Assistant volume (voice, announcements, chimes and timers; not the music) goes down to this in quiet hours, then back to what it was. If someone changes it during the night, theirs is kept. The two add up: if Declan is too quiet, turn his voice up first.</p>
                    <fieldset class="quiet-rooms" name="quiet_rooms"><legend>Rooms with their own volume</legend>
                      <p class="muted">Tick a room to give it its own level. The others use the satellite volume above.</p>
                      <div class="quiet-rooms-list"></div>
                    </fieldset>
                    <button type="submit">Save quiet hours</button>
                  </form>
                  <p class="quiet-status muted" role="status" aria-live="polite"></p>
                </details>
                <form class="household-form">
                  <label>Guest tone<select name="guest_tone">
                    <option value="home">Same as the household: full sass (default)</option>
                    <option value="polite">Polite guest lines</option>
                  </select></label>
                  <p class="muted">Applies while Guest Mode is on or visitors are present. It only changes Declan's wording: sensitive routines still ask for confirmation and private answers stay private.</p>
                  <div class="guest-welcome-field">
                    <label class="household-toggle"><input type="checkbox" name="guest_welcome"> Welcome guests when Guest Mode comes on</label>
                    <p class="muted">Once, on the satellites where people are: what to say to Declan, the name of the guest Wi-Fi (the password only when someone asks) and tonight's quiet hours. If it's quiet hours or nobody's home, he waits until it isn't, for up to 12 hours.</p>
                    <button type="button" class="guest-welcome-now">Say it now</button>
                  </div>
                  <label>Rest used lines for (days)<input name="shelve_days" type="number" min="0" max="30" step="1" inputmode="numeric"></label>
                  <p class="muted">Once Declan has said a sass line, roast or response, he won't use it again for this many days. 0 turns this off.</p>
                  <label class="household-toggle"><input type="checkbox" name="fresh_lines"> Write new lines when a category runs low</label>
                  <p class="muted">Declan asks the AI for a batch of short, rude, South African lines in the background, never while you wait. It has its own small monthly budget. Delete any you don't like below.</p>
                  <label>Christmas mode<select name="christmas">
                    <option value="auto">Automatic: 1 December to 2 January (default)</option>
                    <option value="on">On</option>
                    <option value="off">Off</option>
                  </select></label>
                  <p class="muted">Christmas lines, Christmas music for "play some music" (add playlists to the Christmas category), cooking timers, "how many sleeps till Christmas?", and a quieter Boxing Day. Saying "Christmas mode on" or "off" changes this too.</p>
                  <label>Guest Wi-Fi name<input name="wifi_name" type="text" maxlength="63" autocomplete="off"></label>
                  <label>Guest Wi-Fi password<input name="wifi_password" type="text" maxlength="63" autocomplete="off" spellcheck="false"></label>
                  <p class="muted">When anyone asks "what's the Wi-Fi password?" Declan reads these out (and they appear in History). Use a guest network. Leave empty to keep it secret.</p>
                  <label>Shopping list<input name="shopping_list" type="text" maxlength="105" autocomplete="off" spellcheck="false" placeholder="todo.shopping_list"></label>
                  <p class="muted">Leave empty to use Declan's own shopping list: sorted into supermarket aisles, open to everyone on the Shopping page in the sidebar, and shown in Home Assistant as todo.declan_shopping_list. The pantry adds things that run low to it. To use a Home Assistant to-do list instead, enter its entity ID here, for example todo.shopping.</p>
                  <fieldset class="household-people"><legend>People and pets</legend>
                    <label>First person's name (the cook)<input name="resident_one_name" type="text" maxlength="48" autocomplete="off"></label>
                    <label>Second person's name<input name="resident_two_name" type="text" maxlength="48" autocomplete="off"></label>
                    <p class="muted">The first person is the cook: the one who keeps offering to warm the chickens up in the oven. The second person is the one Declan teases about it.</p>
                    <label>Dogs<input name="dogs" type="text" maxlength="128" autocomplete="off" placeholder="Scout, Rex"></label>
                    <label>Cats<input name="cats" type="text" maxlength="128" autocomplete="off"></label>
                    <label>Chickens<input name="chickens" type="text" maxlength="128" autocomplete="off" placeholder="Henrietta, Mabel, Doris"></label>
                    <p class="muted">Used in Declan's lines, for example "Scout would like breakfast". Separate several pets with commas (up to 8 of each); Declan picks a different dog or cat each time and names the whole flock of chickens. Letters, spaces, apostrophes and hyphens only. Leave a box empty and Declan says "the dog", "the cat", "the chickens", "the cook" or "your partner".</p>
                  </fieldset>
                  <fieldset class="household-helpers"><legend>Guests and home</legend>
                    <label>Guest Mode helper<input name="guest_mode_entity" type="text" maxlength="128" autocomplete="off" spellcheck="false" placeholder="input_boolean.guest_mode"></label>
                    <label>Guest names helper<input name="guest_register_entity" type="text" maxlength="128" autocomplete="off" spellcheck="false" placeholder="input_text.guests_in_charge"></label>
                    <label>Visitors present helper<input name="visitors_entity" type="text" maxlength="128" autocomplete="off" spellcheck="false" placeholder="input_boolean.visitors_present"></label>
                    <label>Weather<input name="weather_entity" type="text" maxlength="108" autocomplete="off" spellcheck="false" placeholder="weather.forecast_home"></label>
                    <label>Indoor temperature<input name="indoor_entity" type="text" maxlength="108" autocomplete="off" spellcheck="false" placeholder="climate.home"></label>
                    <label>Send reminders to phones<input name="reminder_notify" type="text" maxlength="900" autocomplete="off" spellcheck="false" placeholder="notify.mobile_app_jaco, notify.mobile_app_edd"></label>
                    <label>Home country<input name="default_country" type="text" maxlength="2" autocomplete="off" spellcheck="false" placeholder="GB"></label>
                    <p class="muted">Home Assistant entity IDs. The weather is used for forecasts, washing weather and the morning briefing; the indoor temperature for "how warm is it inside?". Reminders also go to these phones (up to 10, separated by commas). The home country is the two-letter code used when a place name is in more than one country. Leave one empty to use declan.env or the built-in default.</p>
                  </fieldset>
                  <button type="submit">Save household settings</button>
                </form>
                <p class="household-status muted" role="status" aria-live="polite">Open Settings to load household settings.</p>
                <details class="personality"><summary>Personality</summary>
                  <p class="muted">How Declan talks, set separately for the household and for guests. Guests means Guest Mode is on or visitors are present. Saving a change makes Declan forget the lines he wrote for the old settings, so the new personality takes over straight away. Your own edited lines are kept. This only changes his wording: sensitive routines still ask for confirmation and private answers stay private.</p>
                  <form class="personality-form">
                    <div class="personality-columns">
                      <fieldset><legend>Household</legend>${personalitySliders('household')}
                      </fieldset>
                      <fieldset><legend>Guests</legend>${personalitySliders('guests')}
                      </fieldset>
                    </div>
                    <div class="personality-buttons">
                      <button type="submit">Save personality</button>
                      <button type="button" class="personality-defaults">Back to Declan's defaults</button>
                      <button type="button" class="personality-copy">Copy household to guests</button>
                    </div>
                  </form>
                  <p class="personality-status muted" role="status" aria-live="polite"></p>
                </details>
                <details class="whereabouts"><summary>Where things are</summary>
                  <p class="muted">What people told Declan ("the spare key is in the hall drawer"). Ask "where's the spare key?". Guests can't see or add these.</p>
                  <p class="whereabouts-status muted" role="status" aria-live="polite"></p>
                  <div class="fresh-lines-list whereabouts-list" aria-label="Where things are"></div>
                </details>
                <details class="pantry"><summary>Pantry</summary>
                  <p class="muted">What's in the cupboard, by voice: "we've got 6 tins of chopped tomatoes", "I've used a tin of tomatoes", "we're out of rice", "keep at least 4 tins of tomatoes", "what's running low?". When something drops below its minimum or runs out, Declan puts it on the shopping list. Say "stop counting rice" to remove an item.</p>
                  <p class="pantry-status muted" role="status" aria-live="polite"></p>
                  <div class="fresh-lines-list pantry-list" aria-label="Pantry"></div>
                </details>
                <details class="usuals"><summary>The usual</summary>
                  <p class="muted">Say "the usual" and Declan runs that room's usual for the time of day, or its "any time" usual. Each step is something you'd say to Declan, like "lamps to 40%" or "play chill music". You can also say "my usual for the lounge in the evening is lamps to 40% and play chill music". Guests can ask for the usual but not change it.</p>
                  <form class="usual-form">
                    <label>Room<input name="room" type="text" maxlength="40" autocomplete="off" required placeholder="lounge"></label>
                    <label>When<select name="window">
                      <option value="any">Any time</option>
                      <option value="morning">Morning (5am to noon)</option>
                      <option value="afternoon">Afternoon (noon to 5pm)</option>
                      <option value="evening">Evening (5pm to 10pm)</option>
                      <option value="night">Night (10pm to 5am)</option>
                    </select></label>
                    <label>Steps, one per line (up to 5)<textarea name="steps" rows="3" maxlength="420" required placeholder="lamps to 40%&#10;play chill music"></textarea></label>
                    <button type="submit">Save the usual</button>
                  </form>
                  <p class="usuals-status muted" role="status" aria-live="polite"></p>
                  <div class="fresh-lines-list usuals-list" aria-label="The usual"></div>
                </details>
                <details class="themes"><summary>Entrance themes</summary>
                  <p class="muted">When someone gets home (their phone, from Home Assistant's People), their clip plays once on the entrance satellite. Upload a short clip (about 10 seconds) to Home Assistant's Media, then press Choose and pick it. It waits after the phone gets home, so you're out of the car first. Never during quiet hours or while music is playing in that room. In Guest mode only the people ticked for it get theirs.</p>
                  <form class="theme-satellite-form">
                    <label>Entrance satellite<input name="satellite" type="text" maxlength="100" autocomplete="off" placeholder="assist_satellite.hallway"></label>
                    <button type="submit">Save satellite</button>
                  </form>
                  <form class="theme-delay-form">
                    <label>Wait before playing (seconds)<input name="delay" type="number" min="0" max="120" step="1" inputmode="numeric"></label>
                    <button type="submit">Save wait</button>
                  </form>
                  <form class="joint-theme-form fresh-line">
                    <span>Joint theme</span>
                    <label><input name="enabled" type="checkbox"> On</label>
                    <input name="media_id" type="text" maxlength="300" autocomplete="off" spellcheck="false" aria-label="Joint theme clip" placeholder="media-source://media_source/local/themes/together.mp3">
                    <button type="submit">Save</button>
                    <button type="button" class="joint-theme-try">Try it</button>
                  </form>
                  <p class="muted joint-theme-help">Plays once, instead of your own themes, when two or more people ticked <strong>Joint theme</strong> below get home within the wait above. If only one phone connects in that time, that person's theme plays. Their own themes need to be on.</p>
                  <p class="themes-status muted" role="status" aria-live="polite"></p>
                  <div class="fresh-lines-list themes-list" aria-label="Entrance themes"></div>
                </details>
                <details class="house-info"><summary>Car</summary>
                  <p class="muted">For "is the car charged?", "is it plugged in?", "start charging the car" and a line about the car in the sunrise wake-up. The Pod Point charger is found automatically. Starting or stopping charging always asks for a spoken yes, and guests can't do it.</p>
                  <form class="house-info-form">
                    <label>Car name<input name="car_name" type="text" maxlength="30" autocomplete="off" placeholder="the car"></label>
                    <label>Car battery sensor<input name="car_battery" type="text" maxlength="110" autocomplete="off" spellcheck="false" placeholder="sensor.car_battery"></label>
                    <label class="household-toggle"><input type="checkbox" name="car_in_sunrise"> Mention the car at sunrise wake-up</label>
                    <button type="submit">Save car</button>
                  </form>
                  <p class="house-info-status muted" role="status" aria-live="polite"></p>
                </details>
                <details class="house-info icloud-calendars"><summary>iCloud calendars</summary>
                  <p class="muted">Declan reads your iCloud calendars himself, so the briefing, calendar announcements and bin night keep working when Home Assistant's iCloud or CalDAV integration logs out. Use an app-specific password, not your Apple ID password: on appleid.apple.com go to Sign-In and Security → App-Specific Passwords, make one called Declan and paste it here. It doesn't expire unless you change your Apple ID password or revoke it.</p>
                  <form class="icloud-form">
                    <label>Apple ID email<input name="apple_id" type="email" maxlength="260" autocomplete="off" spellcheck="false" placeholder="you@icloud.com"></label>
                    <label>App-specific password<input name="password" type="password" maxlength="19" autocomplete="new-password" spellcheck="false" placeholder="xxxx-xxxx-xxxx-xxxx"></label>
                    <fieldset class="icloud-calendars-list" hidden><legend>Calendars Declan reads</legend></fieldset>
                    <p class="muted">Chosen calendars show as icloud.name (for the Calendars and Bin collections boxes below) and in Home Assistant as calendar.declan_icloud_name for automations. Reload the Declan 2.0 integration after changing which calendars are chosen.</p>
                    <button type="submit">Save and check with iCloud</button>
                    <button type="button" class="icloud-forget secondary">Forget the sign-in</button>
                  </form>
                  <p class="icloud-status muted" role="status" aria-live="polite"></p>
                </details>
                <details class="house-info"><summary>Morning briefing, calendar announcements and morning greeting</summary>
                  <p class="muted">"What's my day look like?" (and after Good Morning, if ticked): the weather, bins when they go out today or tomorrow, today's calendar, tonight's dinner from the Paprika meal plan and the car, in about 15 seconds. Guests only get the weather and bins. Anything missing or not answering is skipped.</p>
                  <div class="calendar-mute" hidden>
                    <p class="calendar-mute-status" role="status" aria-live="polite"></p>
                    <div class="history-actions">
                      <select class="calendar-mute-length" aria-label="Mute calendar announcements for">
                        <option value="tonight">Until the morning</option>
                        <option value="1">1 day</option>
                        <option value="3">3 days</option>
                        <option value="7">1 week</option>
                        <option value="14">2 weeks</option>
                      </select>
                      <button type="button" class="calendar-mute-on">Mute announcements</button>
                      <button type="button" class="calendar-mute-off">Unmute</button>
                    </div>
                  </div>
                  <form class="house-info-form briefing-form">
                    <fieldset><legend>Include</legend>
                      <label class="household-toggle"><input type="checkbox" name="briefing_weather"> Weather</label>
                      <label class="household-toggle"><input type="checkbox" name="briefing_bins"> Bins</label>
                      <label class="household-toggle"><input type="checkbox" name="briefing_calendar"> Calendar</label>
                      <label class="household-toggle"><input type="checkbox" name="briefing_dinner"> Dinner (Paprika meal plan)</label>
                      <label class="household-toggle"><input type="checkbox" name="briefing_car"> Car</label>
                    </fieldset>
                    <label>Calendars<input name="calendars" type="text" maxlength="600" autocomplete="off" spellcheck="false" placeholder="Empty: all calendars, e.g. icloud.family, calendar.work"></label>
                    <label>Bin collections<input name="bins" type="text" maxlength="110" autocomplete="off" spellcheck="false" placeholder="calendar.bins or sensor.recycling"></label>
                    <label class="household-toggle"><input type="checkbox" name="briefing_in_good_morning"> Add the briefing after Good Morning</label>
                    <label class="household-toggle"><input type="checkbox" name="calendar_announcements"> Announce calendar events (15 minutes before you need to leave, using Waze drive time from home when the event has a location; all-day events at 19:00 the day before and 07:00 on the day). Off while Guest mode is on or nobody's home.</label>
                    <label class="household-toggle"><input type="checkbox" name="morning_greeting"> Morning greeting: the first face a Kiosk Satellite recognises after 07:00 gets a good morning, today's calendar and weather, and an offer of music everywhere</label>
                    <label class="household-toggle"><input type="checkbox" name="announce_where_people_are"> Only announce in rooms where someone is (presence, occupancy or motion sensors in the last 10 minutes; rooms without sensors always hear it, and every room does if nobody's seen)</label>
                    <label class="household-toggle"><input type="checkbox" name="leave_now"> "Time to go" when it's time to leave for an event with a drive, and a warning if traffic adds 10 minutes or more</label>
                    <label class="household-toggle"><input type="checkbox" name="bin_night"> Bin night: at 19:00 the evening before a collection, say which bins go out</label>
                    <label>Morning music<input name="morning_music" type="text" maxlength="60" autocomplete="off" placeholder="something good"></label>
                    <button type="submit">Save briefing</button>
                  </form>
                  <p class="briefing-status muted" role="status" aria-live="polite"></p>
                </details>
                <details class="heating"><summary>Heating</summary>
                  <p class="muted">Controls your Hive through your Home Assistant "Hive heating control" script, which stays the only thing that sets the Hive. Hold keeps a temperature until the hold timer runs out; Boost is 30 minutes at 22°C.</p>
                  <div class="heating-control" aria-label="Heating controller">
                    <div class="heating-reading">
                      <span class="heating-current" aria-label="Temperature in the house">--</span>
                      <span class="heating-target"></span>
                      <span class="heating-badge"></span>
                    </div>
                    <p class="heating-mode" role="status" aria-live="polite"></p>
                    <div class="heating-setter">
                      <button type="button" class="heating-down" aria-label="Colder">−</button>
                      <output class="heating-set" aria-live="polite">20°C</output>
                      <button type="button" class="heating-up" aria-label="Warmer">+</button>
                      <button type="button" class="heating-hold">Hold</button>
                    </div>
                    <div class="heating-actions">
                      <button type="button" class="heating-resume">Back to schedule</button>
                      <button type="button" class="heating-boost">Boost 30 min</button>
                      <button type="button" class="heating-stop-boost">Stop boost</button>
                    </div>
                    <p class="heating-control-status muted" role="status" aria-live="polite"></p>
                  </div>
                  <details class="heating-schedule"><summary>Schedule</summary>
                    <p class="heating-schedule-now muted"></p>
                    <form class="heating-form">
                      <label class="household-toggle"><input type="checkbox" name="heating_enabled"> Use this schedule (off: Home Assistant's own schedule)</label>
                      <div class="heating-between">Between periods<input name="between" type="number" min="5" max="32" step="0.5" aria-label="Temperature between periods">°C</div>
                      <div class="heating-periods" aria-label="Heating periods"></div>
                      <button type="button" class="heating-add">Add period</button>
                      <button type="submit">Save schedule</button>
                    </form>
                    <p class="heating-status muted" role="status" aria-live="polite"></p>
                  </details>
                  <details class="heating-script"><summary>Home Assistant script change</summary>
                    <p class="heating-script-state muted"></p>
                    <p class="muted">One-off: in Home Assistant open Settings, Automations &amp; scenes, Scripts, Hive heating control, the three dots, Edit in YAML. Replace the second <code>variables:</code> step (the one with <code>desired:</code>) with this, and save. The script then follows Declan's schedule while Declan is running, and Home Assistant's own schedule if Declan has been quiet for 5 minutes or this schedule is switched off.</p>
                    <pre class="heating-script-yaml"></pre>
                  </details>
                </details>
                <details class="fresh-lines"><summary>Lines Declan wrote</summary>
                  <p class="fresh-lines-status muted" role="status" aria-live="polite"></p>
                  <div class="fresh-lines-list" aria-label="Lines Declan wrote"></div>
                </details>
              </div>
            </details>
            <details class="settings-section settings-section--neoweb">
              <summary><span class="settings-section-icon" aria-hidden="true">◎</span><span class="settings-section-title">NeoWeb<small>Client domain renewals from 20i and QuickBooks</small></span></summary>
              <div class="settings-section-content renewals">
                <h3>Domain renewals</h3>
                <p class="muted">Once a day after 09:00, Declan checks every domain in your 20i reseller account against QuickBooks, so none expires without being invoiced, paid and renewed. Reminders at 30, 14 and 7 days before expiry and on expiry day go to the phone below only; on expiry day it's also said on the satellites (not in Guest mode, not when nobody's home, not in quiet hours). Domains covered by a recurring invoice that goes out before they expire need nothing. Declan only reads: he never renews, invoices or charges anything. Ask "any renewals due?", "what's due for Crowmarsh?" or "ignore example dot co dot uk".</p>
                <form class="renewals-form">
                  <label class="household-toggle"><input type="checkbox" name="renewals_enabled"> Check domain renewals</label>
                  <label>Your phone<input name="notify" type="text" maxlength="90" autocomplete="off" spellcheck="false" placeholder="notify.mobile_app_your_phone"></label>
                  <label>20i General API key<input name="twentyi_key" type="password" maxlength="300" autocomplete="new-password" spellcheck="false"></label>
                  <label>QuickBooks Client ID (Production)<input name="client_id" type="text" maxlength="100" autocomplete="off" spellcheck="false"></label>
                  <label>QuickBooks Client secret (Production)<input name="client_secret" type="password" maxlength="300" autocomplete="new-password" spellcheck="false"></label>
                  <label>QuickBooks redirect address<input name="redirect_uri" type="url" maxlength="300" autocomplete="off" spellcheck="false" placeholder="https://yourdomain.co.uk/declan-quickbooks"></label>
                  <label>Domains being left to lapse<textarea name="ignore" rows="3" spellcheck="false" placeholder="One per line, e.g. example.co.uk"></textarea></label>
                  <button type="submit">Save domain renewals</button>
                </form>
                <p class="muted">Connecting QuickBooks: add the redirect address above to your Intuit app (Settings, Redirect URIs, Production). It can be any https address on your own website; the page doesn't need to exist. Click Connect QuickBooks, sign in and pick your company, then copy the whole address from the browser's address bar and paste it here.</p>
                <form class="renewals-connect-form">
                  <button type="button" class="renewals-connect">Connect QuickBooks</button>
                  <label>Address you landed on<input name="callback" type="text" maxlength="3000" autocomplete="off" spellcheck="false" placeholder="https://yourdomain.co.uk/declan-quickbooks?code=…&amp;state=…&amp;realmId=…"></label>
                  <button type="submit">Finish connecting</button>
                </form>
                <button type="button" class="renewals-check">Check now</button>
                <p class="renewals-status muted" role="status" aria-live="polite"></p>
                <div class="fresh-lines-list renewals-list" aria-label="Domains due"></div>
              </div>
            </details>
            <details class="settings-section settings-section--paprika">
              <summary><span class="settings-section-icon" aria-hidden="true">🍴</span><span class="settings-section-title">Paprika<small>Recipe count, last sync and Sync now</small></span></summary>
              <div class="settings-section-content paprika">
                <p class="muted">Declan reads your recipes through Home Assistant's Paprika integration (Recipe search on). It checks Paprika for new or changed recipes every 15 minutes; Sync now checks straight away, and only fetches recipes that changed.</p>
                <dl class="paprika-facts">
                  <dt>Recipes</dt><dd class="paprika-count">–</dd>
                  <dt>Last synced</dt><dd class="paprika-synced">–</dd>
                  <dt>Duplicates</dt><dd class="paprika-dupe-count">–</dd>
                </dl>
                <div class="paprika-actions">
                  <button type="button" class="paprika-sync">Sync now</button>
                  <a class="paprika-browse" href="/declan-recipe?browse" target="_top">Browse recipes</a>
                  <button type="button" class="paprika-find">Find duplicates</button>
                </div>
                <p class="paprika-status muted" role="status" aria-live="polite">Open this section to check Paprika.</p>
                <div class="paprika-duplicates" hidden>
                  <p class="muted">Tick the copies to bin. They go to Paprika's own trash, so you can restore them in the Paprika app until you empty it. Same-name copies are ticked for you (keeping the favourite, best rated or fullest one); same-ingredient matches are only a guess, so nothing in those is ticked.</p>
                  <ul class="paprika-dupes"></ul>
                  <button type="button" class="paprika-bin" hidden>Move ticked to Paprika's trash</button>
                  <p class="paprika-dupes-status muted" role="status" aria-live="polite"></p>
                </div>
              </div>
            </details>
            <details class="settings-section">
              <summary><span class="settings-section-icon" aria-hidden="true">♫</span><span class="settings-section-title">Spotify integration<small>Connection status and API credentials</small></span></summary>
              <div class="settings-section-content">
                <p class="muted">Credentials remain saved unless you explicitly replace both values.</p>
                <p class="spotify-status muted" role="status" aria-live="polite">Open Settings to check Spotify configuration.</p>
                <button class="settings-refresh" type="button">Refresh settings status</button>
                <details class="settings-spotify"><summary>Replace Spotify API credentials</summary>
                  <form class="spotify-form" autocomplete="off"><label>Client ID <input class="spotify-client-id" type="text" maxlength="256" required autocomplete="off"></label><label>New client secret <input class="spotify-client-secret" type="password" maxlength="256" required autocomplete="new-password"></label><button type="submit">Replace credentials</button></form>
                  <p class="spotify-save-status muted" role="status" aria-live="polite"></p>
                </details>
              </div>
            </details>
            <details class="settings-section settings-section--playlists">
              <summary><span class="settings-section-icon" aria-hidden="true">♫</span><span class="settings-section-title">Spotify playlists<small>Browse and curate 25 playlists per category</small></span></summary>
              <div class="settings-section-content">
                <p class="muted playlists-help">Discovery refresh is manual only, using Refresh inside each category. Your playlists and liked playlists are protected; disliked playlists stay blocked. Remove takes a playlist out of the current category (discovery may add it again). Delete excludes it from future discovery in this category.</p>
                <p class="playlists-status muted" role="status" aria-live="polite">Expand this section to load your Spotify categories.</p>
                <form class="playlists-add-form playlists-global-add">
                  <label>Spotify playlist URL<input name="playlist" required autocomplete="off" placeholder="https://open.spotify.com/playlist/…" /></label>
                  <label>Genre<select name="category" required aria-label="Choose playlist genre"></select></label>
                  <button type="submit">Add playlist</button>
                </form>
                <form class="playlists-add-form playlists-new-genre">
                  <label>Add a genre<input name="genre" required maxlength="40" autocomplete="off" placeholder="e.g. Blues" /></label>
                  <button type="submit">Add genre</button>
                </form>
                <div class="playlists-list" aria-label="Playlists grouped by category"></div>
              </div>
            </details>
            <details class="settings-section">
              <summary><span class="settings-section-icon" aria-hidden="true">⇩</span><span class="settings-section-title">Backup &amp; recovery<small>Export, restore and preview configuration</small></span></summary>
              <div class="settings-section-content">
                <div class="settings-subsection"><h3>Configuration backup</h3><p class="muted">Download non-secret settings or the previous import recovery snapshot. Spotify secrets are excluded.</p>
                  <div class="history-actions"><button class="settings-export" type="button">Export settings</button><button class="settings-recovery" type="button">Download recovery snapshot</button></div><p class="settings-document-status muted" role="status" aria-live="polite"></p>
                </div>
                <div class="settings-subsection"><h3>Import configuration</h3><p class="muted">Choose a Declan settings JSON export and preview changes before applying. Spotify credentials are never imported.</p>
                  <input class="settings-import-file" type="file" accept=".json,application/json" aria-label="Choose Declan settings file">
                  <div class="history-actions"><button class="settings-import-preview" type="button">Preview import</button><button class="settings-import-apply" type="button" disabled>Apply reviewed import</button></div>
                  <p class="settings-import-status muted" role="status" aria-live="polite"></p><pre class="settings-import-summary mono" style="white-space:pre-wrap;overflow-wrap:anywhere"></pre>
                  <p class="muted">A successful import saves a recovery snapshot of the previous settings.</p>
                </div>
              </div>
            </details>
            <details class="settings-section settings-section--logs">
              <summary><span class="settings-section-icon" aria-hidden="true">≡</span><span class="settings-section-title">Declan logs<small>Recent backend events, Spotify errors and troubleshooting</small></span></summary>
              <div class="settings-section-content">
                <p class="muted">Recent Declan backend messages only. No Home Assistant startup noise. Log entries are kept in memory until the backend restarts.</p>
                <div class="declan-log-controls">
                  <label>Minimum level
                    <select class="declan-log-level"><option value="ALL">All</option><option value="INFO">Info</option><option value="WARNING">Warnings</option><option value="ERROR">Errors</option></select>
                  </label>
                  <button class="declan-logs-refresh" type="button">Refresh logs</button>
                  <button class="declan-logs-copy" type="button">Copy logs</button>
                </div>
                <p class="declan-logs-status muted" role="status" aria-live="polite"></p>
                <pre class="declan-logs-output mono" aria-label="Declan backend log entries"></pre>
              </div>
            </details>
            <details class="settings-section">
              <summary><span class="settings-section-icon" aria-hidden="true">⚙</span><span class="settings-section-title">Diagnostics<small>Connection and troubleshooting information</small></span></summary>
              <div class="settings-section-content"><button class="settings-diagnostics" type="button">Load recent diagnostics</button><button class="settings-diagnostics-copy" type="button">Copy diagnostics</button><p class="settings-diagnostics-status muted" role="status" aria-live="polite"></p><pre class="settings-diagnostics-output mono" style="white-space:pre-wrap;overflow-wrap:anywhere"></pre></div>
            </details>
          </div>
        </section>
        <section class="card panel" id="panel-updates" role="region" aria-label="Declan page" hidden>
          <h2>Backend updates</h2>
          <p class="muted">The Declan backend runs on Proxmox. HACS updates this Home Assistant integration separately.</p>
          <p class="update-version muted">Backend version: checking…</p>
          <p class="integration-version muted">Integration version: checking…</p>
          <label><input class="update-prereleases" type="checkbox"> Include prerelease versions</label>
          <div class="update-controls"><button class="updates-check" type="button">Check for updates</button>
          <select class="updates-select" aria-label="Backend release"><option value="">Check for releases first</option></select>
          <button class="updates-install" type="button" disabled>Install selected release</button></div>
          <p class="updates-status muted" role="status" aria-live="polite">Open Updates to check backend status.</p>
          <p class="updates-recovery muted" hidden></p>
          <button class="updates-refresh" type="button">Refresh installation status</button>
          <div class="manual-tests">
            <h3>Manual tests</h3>
            <p class="muted">Run these in the house after an update. Results are kept for each release, so a new release starts with a clean list.</p>
            <p class="manual-tests-progress" role="status" aria-live="polite">Open Updates to load the tests.</p>
            <div class="manual-tests-content" hidden>
              <div class="update-controls">
                <label>Show <select class="manual-tests-filter updates-select"><option value="all">All tests</option><option value="todo">Still to do</option><option value="fail">Failed</option></select></label>
                <button class="manual-tests-copy" type="button">Copy failures</button>
                <button class="manual-tests-clear" type="button">Start again</button>
              </div>
              <p class="manual-tests-status muted" role="status" aria-live="polite"></p>
              <div class="manual-tests-groups"></div>
            </div>
          </div>
        </section>
      </div>`;
    try {
      this.bindPanelEvent('.refresh', 'click', () => this.refresh());
      this.bindPanelEvent('.mic-start', 'click', () => this.startMicrophone());
      this.bindPanelEvent('.mic-stop', 'click', () => this._micFollowUp ? this.cancelMicrophone() : this.stopMicrophone());
      this.bindPanelEvent('.settings-refresh', 'click', () => this.loadSettingsStatus());
      this.bindPanelEvent('.quiet-form', 'submit', event => {
        event.preventDefault(); void this.saveQuiet();
      });
      this.bindPanelEvent('.quiet-form', 'input', () => { this.showQuietLevels(); });
      for (const change of ['on', 'off', 'normal']) {
        this.bindPanelEvent(`.quiet-now-${change}`, 'click', () => { void this.changeQuietNow(change); });
      }
      this.bindPanelEvent('.calendar-mute-on', 'click', () => {
        const length = this.shadowRoot.querySelector('.calendar-mute-length').value;
        void this.changeCalendarMute(length === 'tonight' ? length : Number(length));
      });
      this.bindPanelEvent('.calendar-mute-off', 'click', () => { void this.changeCalendarMute(0); });
      this.bindPanelEvent('.guest-welcome-now', 'click', () => { void this.sayGuestWelcome(); });
      this.addClipPicker(this.shadowRoot.querySelector('.joint-theme-form'), this.shadowRoot.querySelector('.joint-theme-try'));
      this.bindPanelEvent('.joint-theme-form', 'submit', event => {
        event.preventDefault(); void this.saveJointTheme();
      });
      this.bindPanelEvent('.joint-theme-try', 'click', () => { void this.tryTheme('joint', 'the joint theme'); });
      this.bindPanelEvent('.household-form', 'submit', event => {
        event.preventDefault(); void this.saveHousehold();
      });
      this.bindPanelEvent('.personality-form', 'submit', event => {
        event.preventDefault(); void this.savePersonality();
      });
      this.bindPanelEvent('.personality-form', 'input', event => {
        const output = event.target?.parentElement?.querySelector('output');
        if (output) output.textContent = event.target.value;
      });
      this.bindPanelEvent('.personality-defaults', 'click', () => {
        this.setPersonality({household: PERSONALITY_DEFAULTS, guests: PERSONALITY_DEFAULTS});
        this.shadowRoot.querySelector('.personality-status').textContent = 'Defaults filled in. Save to use them.';
      });
      this.bindPanelEvent('.personality-copy', 'click', () => {
        const current = this.readPersonality();
        this.setPersonality({household: current.household, guests: current.household});
        this.shadowRoot.querySelector('.personality-status').textContent = 'Guests now match the household. Save to use them.';
      });
      this.bindPanelEvent('.house-info-form:not(.briefing-form)', 'submit', event => {
        event.preventDefault(); void this.saveHouseInfo();
      });
      this.bindPanelEvent('.briefing-form', 'submit', event => {
        event.preventDefault(); void this.saveBriefing();
      });
      this.bindPanelEvent('.icloud-form', 'submit', event => {
        event.preventDefault(); void this.saveICloud();
      });
      this.bindPanelEvent('.icloud-forget', 'click', () => { void this.saveICloud(true); });
      this.bindPanelEvent('.renewals-form', 'submit', event => {
        event.preventDefault(); void this.saveRenewals();
      });
      this.bindPanelEvent('.renewals-connect', 'click', () => { void this.connectQuickBooks(); });
      this.bindPanelEvent('.renewals-connect-form', 'submit', event => {
        event.preventDefault(); void this.finishQuickBooks();
      });
      this.bindPanelEvent('.renewals-check', 'click', () => { void this.checkRenewals(); });
      this.bindPanelEvent('.settings-section--paprika', 'toggle', event => {
        if (event.target.open) void this.loadPaprika(); else clearTimeout(this._paprikaTimer);
      });
      this.bindPanelEvent('.paprika-sync', 'click', () => { void this.loadPaprika(true); });
      this.bindPanelEvent('.paprika-find', 'click', () => { void this.findDuplicates(); });
      this.bindPanelEvent('.paprika-bin', 'click', () => { void this.binDuplicates(); });
      this.bindPanelEvent('.heating-form', 'submit', event => {
        event.preventDefault(); void this.saveHeating();
      });
      this.bindPanelEvent('.heating-add', 'click', () => { this.addHeatingPeriod(); });
      this.bindPanelEvent('.heating-down', 'click', () => { this.nudgeHeating(-1); });
      this.bindPanelEvent('.heating-up', 'click', () => { this.nudgeHeating(1); });
      this.bindPanelEvent('.heating-hold', 'click', () => { void this.heatingCommand('hold'); });
      this.bindPanelEvent('.heating-resume', 'click', () => { void this.heatingCommand('resume'); });
      this.bindPanelEvent('.heating-boost', 'click', () => { void this.heatingCommand('boost'); });
      this.bindPanelEvent('.heating-stop-boost', 'click', () => { void this.heatingCommand('stop_boost'); });
      this.bindPanelEvent('.theme-delay-form', 'submit', event => {
        event.preventDefault(); void this.saveThemeDelay();
      });
      this.bindPanelEvent('.theme-satellite-form', 'submit', event => {
        event.preventDefault(); void this.saveThemeSatellite();
      });
      this.bindPanelEvent('.usual-form', 'submit', event => {
        event.preventDefault(); void this.saveUsual();
      });
      this.bindPanelEvent('.command-style-form', 'submit', event => {
        event.preventDefault(); void this.saveCommandStyle();
      });
      this.bindPanelEvent('.music-settings-form', 'submit', event => {
        event.preventDefault(); void this.saveMusicSettings();
      });
      this.bindPanelEvent('.chat-settings-form', 'submit', event => {
        event.preventDefault(); void this.saveChatSettings();
      });
      this.bindPanelEvent('.ai-settings-form', 'submit', event => {
        event.preventDefault(); void this.saveAISettings();
      });
      this.bindPanelEvent('.ai-settings-form [name="model"]', 'input', () => {
        const form = this.shadowRoot.querySelector('.ai-settings-form');
        for (const key of ['input_usd_per_million', 'output_usd_per_million', 'retire_on']) form.elements.namedItem(key).value = '';
        form.elements.namedItem('reasoning_effort').value = '';
        form.elements.namedItem('model_status').value = 'active';
        this.shadowRoot.querySelector('.ai-model-notice').textContent = 'Model changed. Enter verified prices and capabilities before saving.';
      });
      this.bindPanelEvent('.ai-key-form', 'submit', event => {
        event.preventDefault(); void this.saveAIKey();
      });
      this._settingsImportPreview = null;
      this.bindPanelEvent('.settings-import-file', 'change', () => this.resetSettingsImport());
      this.bindPanelEvent('.settings-import-preview', 'click', () => this.previewSettingsImport());
      this.bindPanelEvent('.settings-import-apply', 'click', () => this.applySettingsImport());
      this.bindPanelEvent('.settings-export', 'click', () => this.downloadSettings('export'));
      this.bindPanelEvent('.settings-recovery', 'click', () => this.downloadSettings('recovery'));
      this.bindPanelEvent('.settings-diagnostics', 'click', () => this.loadDiagnostics());
      this.bindPanelEvent('.settings-diagnostics-copy', 'click', () => this.copyDiagnostics());
      this.bindPanelEvent('.declan-logs-refresh', 'click', () => this.loadDeclanLogs());
      this.bindPanelEvent('.declan-log-level', 'change', () => this.renderDeclanLogs());
      this.bindPanelEvent('.declan-logs-copy', 'click', () => this.copyDeclanLogs());
      this.bindPanelEvent('.settings-section--logs', 'toggle', event => { if (event.target.open) void this.loadDeclanLogs(); });
      this.bindPanelEvent('.spotify-form', 'submit', event => {
        event.preventDefault(); void this.replaceSpotifyCredentials();
      });
      this.bindPanelEvent('.chat-form', 'submit', event => {
        event.preventDefault();
        void this.sendChat();
      });
      this.bindPanelEvent('.timeline-refresh', 'click', () => { void this.loadTimeline(); void this.loadUnderstanding(); });
      this.bindPanelEvent('.intents-refresh', 'click', () => this.loadLearnedIntents());
      this.bindPanelEvent('.intents-filter', 'input', () => this.filterLearnedIntents());

      this.bindPanelEvent('.settings-section--playlists', 'toggle', event => {
        if (event.target.open) void this.loadPlaylists();
      });
      this.bindPanelEvent('.playlists-list', 'click', event => {
        const button = event.target.closest('button');
        if (!button) return;
        const category = button.closest('details[data-playlist-category]')?.dataset.playlistCategory;
        if (!category) return;
        if (button.classList.contains('playlists-refresh')) void this.refreshPlaylists(category);
        else if (button.dataset.playlistOperation)
          void this.updatePlaylist(button.dataset.playlistOperation, button.dataset.playlistUri, category);
      });
      this.bindPanelEvent('.playlists-global-add', 'submit', event => {
        event.preventDefault();
        const form = event.target;
        void this.updatePlaylist('add', form.elements.playlist.value, form.elements.category.value);
      });
      this.bindPanelEvent('.playlists-new-genre', 'submit', event => {
        event.preventDefault();
        void this.addPlaylistGenre(event.target.elements.genre.value);
      });
      this.bindPanelEvent('.players-refresh', 'click', () => this.loadPlayers());
      this.bindPanelEvent('.players-save', 'click', () => this.savePlayers());
      this.bindPanelEvent('.updates-check', 'click', () => this.checkUpdates());
      this.bindPanelEvent('.overview-update-check', 'click', () => this.checkConnectionUpdates());
      this.bindPanelEvent('.overview-update-open', 'click', () => this.selectTab('updates'));
      this.bindPanelEvent('.updates-install', 'click', () => this.installUpdate());
      this.bindPanelEvent('.updates-refresh', 'click', () => this.loadUpdateStatus());
      this.bindPanelEvent('.manual-tests-filter', 'change', () => this.showManualTestProgress());
      this.bindPanelEvent('.manual-tests-copy', 'click', () => this.copyManualTestFailures());
      this.bindPanelEvent('.manual-tests-clear', 'click', () => this.clearManualTests());
      this.bindPanelEvent('.update-prereleases', 'change', () => {
        this.shadowRoot.querySelector('#panel-updates .updates-select').replaceChildren(new Option('Check for releases first', ''));
        this.shadowRoot.querySelector('.updates-install').disabled = true;
      });
      this.bindPanelEvent('#panel-updates .updates-select', 'change', () => {
        this.shadowRoot.querySelector('.updates-install').disabled = !this.shadowRoot.querySelector('#panel-updates .updates-select').value;
      });

      this.bindPanelEvent('.history-refresh', 'click', () => this.loadHistory());
      this.bindPanelEvent('.audit-refresh', 'click', () => this.loadHAAudit());
      this.bindPanelEvent('.script-sync-refresh', 'click', () => this.loadScriptSync());
      this.bindPanelEvent('.audit-search', 'input', () => this.renderHAAudit());
      this.bindPanelEvent('.audit-search-clear', 'click', () => {
        this.shadowRoot.querySelector('.audit-search').value = '';
        this.renderHAAudit();
      });
      this.bindPanelEvent('.audit-review-filter', 'change', () => this.renderHAAudit());
      this.bindPanelEvent('.audit-show-stale', 'change', () => this.renderHAAudit());
      this.bindPanelEvent('.history-more', 'click', () => this.loadHistory(this._historyCursor));
      this.bindPanelEvent('.page-menu-toggle', 'click', () => {
        const nav = this.shadowRoot.querySelector('.page-navigation');
        nav.hidden = !nav.hidden;
        this.shadowRoot.querySelector('.page-menu-toggle').setAttribute('aria-expanded', String(!nav.hidden));
      });
      this.shadowRoot.querySelectorAll('.page-choice').forEach(button => button.addEventListener('click', () => this.selectTab(button.dataset.page)));
      this.bindPanelEvent('.responses-routine', 'change', () => void this.chooseResponseRoutine());
      this.bindPanelEvent('.responses-reload', 'click', () => void this.loadResponseRoutines(true));
      this.bindPanelEvent('.responses-save', 'click', () => void this.saveResponses());
      this.shadowRoot.addEventListener('keydown', event => {
        if (event.key === 'Escape') this.closePageMenu();
      });
      this.bindPanelEvent('.menu', 'click', () => {
        this.dispatchEvent(new Event('hass-toggle-menu', {bubbles:true, composed:true}));
      });
    } catch (error) {
      this.showStartupError(error);
    }
  }


  bindPanelEvent(selector, eventName, handler) {
    const element = this.shadowRoot.querySelector(selector);
    if (!element) {
      console.error('[Declan] Missing panel control:', selector);
      return;
    }
    element.addEventListener(eventName, handler);
  }

  showStartupError(error) {
    console.error('[Declan] Panel startup failed:', error);
    const host = this.shadowRoot;
    const message = document.createElement('div');
    message.setAttribute('role', 'alert');
    message.style.cssText = 'margin:16px;padding:16px;border:2px solid #e6b85c;border-radius:12px;background:#302517;color:#fff;white-space:pre-wrap';
    message.textContent = 'Declan panel could not start. Check the browser console for details. ' + String(error?.message || error);
    host.prepend(message);
  }


  connectedCallback() {
    // Apply the same tab visibility state on initial mount as on user navigation.
    // HA may attach the panel before the hass setter supplies backend state.
    try {
      this.selectTab('overview');
    } catch (error) {
      this.showStartupError(error);
    }
  }

  closePageMenu() {
    const nav = this.shadowRoot.querySelector('.page-navigation');
    nav.hidden = true;
    this.shadowRoot.querySelector('.page-menu-toggle').setAttribute('aria-expanded', 'false');
  }

  selectTab(name) {
    this.closePageMenu();
    this.shadowRoot.querySelectorAll('.page-choice').forEach(button => {
      if (button.dataset.page === name) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
    this.shadowRoot.querySelectorAll('.panel').forEach(panel => {
      panel.hidden = panel.id !== 'panel-' + name;
    });
    if (name === 'conversations' && !this._timelineLoaded) void this.loadTimeline();
    if (name === 'conversations') void this.loadUnderstanding();
    if (name === 'players' && !this._playersLoaded) void this.loadPlayers();
    if (name === 'audit') { void this.loadHAAudit(); void this.loadScriptSync(); }
    if (name === 'responses' && !this._responseRoutinesLoaded) void this.loadResponseRoutines();
    if (name === 'settings') { void this.loadSettingsStatus(); void this.loadAISettings(); void this.loadChatSettings(); void this.loadMusicSettings(); void this.loadCommandStyle(); void this.loadHousehold(); void this.loadICloud(); void this.loadLearnedIntents(); }
    if (name === 'updates') void this.openUpdatesPage();
    else this.stopUpdatePolling();

  }

  responseBusy(value) {
    this._responsesPending = value;
    this.shadowRoot.querySelectorAll('#panel-responses button, #panel-responses select, #panel-responses textarea').forEach(el => { el.disabled = value; });
    this.shadowRoot.querySelector('.responses-save').disabled = value || !this._responseProfile || !this._responsesDirty;
  }

  responseChanged() {
    this._responsesDirty = true;
    this.shadowRoot.querySelector('.responses-save').disabled = false;
    this.shadowRoot.querySelector('.responses-status').textContent = 'Unsaved changes.';
  }

  async loadResponseRoutines(reload = false) {
    if (!this._hass || this._responsesPending) return;
    if (this._responsesDirty && !window.confirm('Discard unsaved response changes and reload?')) return;
    this.responseBusy(true);
    const status = this.shadowRoot.querySelector('.responses-status');
    status.textContent = 'Loading response categories…';
    try {
      const result = await this._hass.callApi('GET', 'declan_two/management/routine-responses');
      if (!Array.isArray(result.routines)) throw new Error('Invalid routine list');
      const select = this.shadowRoot.querySelector('.responses-routine');
      select.replaceChildren(new Option('Select a command or routine', ''));
      for (const [label, rows] of [['Everyday commands', result.commands || []], ['Home Assistant routines', result.routines]]) {
        const group = document.createElement('optgroup'); group.label = label;
        [...rows].sort((a, b) => a.name.localeCompare(b.name)).forEach(row => {
          group.append(new Option(label === 'Everyday commands' ? row.name : `${row.name} (${row.entity_id})`, row.entity_id));
        });
        select.append(group);
      }
      this._responseRoutinesLoaded = true;
      this._responseEntity = '';
      this._responseProfile = null;
      this._responsesDirty = false;
      this.shadowRoot.querySelector('.responses-editor').replaceChildren();
      status.textContent = result.routine_error ? 'Everyday commands are available. Home Assistant routines could not be loaded; reload to retry.' : 'Select a command or routine to edit its responses.';
    } catch (error) {
      status.textContent = 'Could not load response categories. Use Reload responses to retry.';
    } finally { this.responseBusy(false); }
  }

  async chooseResponseRoutine() {
    if (this._responsesPending) return;
    const select = this.shadowRoot.querySelector('.responses-routine');
    if (this._responsesDirty && !window.confirm('Discard unsaved changes for this response category?')) {
      select.value = this._responseEntity || '';
      return;
    }
    const entity = select.value;
    this._responseProfile = null;
    this._responseEntity = entity;
    this._responsesDirty = false;
    this.shadowRoot.querySelector('.responses-editor').replaceChildren();
    if (!entity) { this.responseBusy(false); return; }
    this.responseBusy(true);
    const status = this.shadowRoot.querySelector('.responses-status');
    status.textContent = 'Loading responses…';
    try {
      const result = await this._hass.callApi('POST', 'declan_two/management/routine-responses', {entity_id: entity});
      if (!result.profile || typeof result.expected !== 'string') throw new Error('Invalid responses');
      this._responseProfile = result.profile;
      this._responseExpected = result.expected;
      this.renderResponseEditor();
      status.textContent = 'Edit, add or delete lines, then save. Empty command lists remove banter but keep the factual result. Routine action lists use Default when empty.';
    } catch (error) {
      status.textContent = 'Could not load responses. Select the command or routine again to retry.';
    } finally { this.responseBusy(false); }
  }

  parseResponseBatch(text, existing) {
    if (text.length > 120000) throw new Error('The pasted list is too large.');
    let source = text.trim();
    // Also accept the quoted, comma-separated brace list used in the UI example.
    if (source.startsWith('{') && source.endsWith('}')) source = '[' + source.slice(1, -1) + ']';
    let values;
    try { values = JSON.parse(source); }
    catch { throw new Error('Paste a JSON list such as ["Response one", "Response two"].'); }
    if (!Array.isArray(values) || !values.length || values.length > 100) throw new Error('Paste a list of 1 to 100 responses.');
    if (values.some(line => typeof line !== 'string' || !line.trim() || line.trim().length > 1000 || /[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(line))) {
      throw new Error('Each response must be text containing 1 to 1000 characters.');
    }
    const seen = new Set(existing.map(line => line.trim()));
    const added = [];
    for (const value of values) {
      const line = value.trim();
      if (!seen.has(line)) { added.push(line); seen.add(line); }
    }
    if (existing.length + added.length > 100) throw new Error('This list can hold at most 100 responses. Nothing was added.');
    return {added, skipped: values.length - added.length};
  }

  renderResponseEditor() {
    const host = this.shadowRoot.querySelector('.responses-editor');
    host.replaceChildren();
    const profile = this._responseProfile;
    const command = this._responseEntity?.startsWith('command:');
    const sections = command ? [
      ['completed', 'Command result', 'Spoken with the verified result or information. The factual result is always kept.'],
      ['failure', 'Failures and incomplete results', 'Optional line before a lighting error or incomplete result. The actual error is always kept.']
    ] : [
      ['requested', 'Routine requested', 'Spoken when Home Assistant accepts a background request. These lines should describe a request, rather than claim completion.'],
      ['completed', 'Routine finished', 'Spoken after the routine finishes. A finished trace does not verify individual devices.'],
      ['failure', 'Failures and incomplete results', 'Optional responses for failed, partial, cancelled or unverified runs. The actual error or diagnostic is always included.']
    ];
    const failureCommands = new Set(["lights_on", "lights_off", "brightness", "full_brightness", "mixed_lighting", "lights_status"]);
    for (const [phase, title, explanation] of sections.filter(([phase]) => !command || phase !== "failure" || failureCommands.has(this._responseEntity.slice(8)))) {
      const section = document.createElement('details');
      section.className = 'card';
      const summary = document.createElement('summary');
      summary.textContent = title;
      section.append(summary);
      const help = document.createElement('p'); help.className = 'muted'; help.textContent = explanation; section.append(help);
      for (const [mode, label] of [['sass', 'Sass'], ['guest', 'Guest Mode']]) {
        const tone = document.createElement('details'); tone.className = 'card';
        const heading = document.createElement('summary'); heading.textContent = label; tone.append(heading);
        const filterLabel = document.createElement('label'); filterLabel.textContent = 'Response for ';
        const filter = document.createElement('select'); filter.className = 'updates-select'; filter.setAttribute('aria-label', `${title}, ${label}, action`);
        for (const action of (command ? ['default'] : ['default', 'start', 'end', 'toggle'])) filter.append(new Option(action === 'default' ? 'Default' : action[0].toUpperCase() + action.slice(1), action));
        if (!profile[phase][mode].default.length && profile[phase][mode].start.length) filter.value = 'start';
        filterLabel.append(filter); filterLabel.hidden = command; tone.append(filterLabel);
        const rows = document.createElement('div'); tone.append(rows);
        const render = () => {
          rows.replaceChildren();
          const lines = profile[phase][mode][filter.value];
          const count = document.createElement('p'); count.className = 'muted'; count.textContent = `${lines.length} responses`; rows.append(count);
          lines.forEach((line, index) => {
            const row = document.createElement('div'); row.className = 'turn';
            const input = document.createElement('textarea'); input.value = line; input.rows = 3; input.maxLength = 1000;
            input.style.cssText = 'width:100%;padding:10px;background:#102635;color:#e7f7ff;border:1px solid #315568;border-radius:9px;font:inherit;resize:vertical';
            input.setAttribute('aria-label', `${label} ${phase} ${filter.value} response ${index + 1}`);
            input.addEventListener('input', () => { lines[index] = input.value; this.responseChanged(); });
            const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Delete response';
            remove.addEventListener('click', () => { lines.splice(index, 1); this.responseChanged(); render(); });
            row.append(input, remove); rows.append(row);
          });
          const add = document.createElement('button'); add.type = 'button'; add.textContent = 'Add response'; add.disabled = lines.length >= 100;
          add.addEventListener('click', () => { lines.push(''); this.responseChanged(); render(); [...rows.querySelectorAll('textarea')].at(-1)?.focus(); });
          rows.append(add);
        };
        const bulk = document.createElement('details'); bulk.className = 'card';
        const bulkHeading = document.createElement('summary'); bulkHeading.textContent = 'Add responses in bulk'; bulk.append(bulkHeading);
        const bulkHelp = document.createElement('p'); bulkHelp.className = 'muted';
        bulkHelp.textContent = 'Paste a JSON list to add responses to the action selected above. Existing responses stay in place and duplicates are skipped. Review the individual responses, then save.'; bulk.append(bulkHelp);
        const bulkInput = document.createElement('textarea'); bulkInput.className = 'responses-bulk-input'; bulkInput.rows = 6; bulkInput.maxLength = 120000;
        bulkInput.placeholder = '["Response one", "Response two"]';
        bulkInput.setAttribute('aria-label', `${title}, ${label} bulk responses`);
        bulkInput.style.cssText = 'width:100%;padding:10px;background:#102635;color:#e7f7ff;border:1px solid #315568;border-radius:9px;font:inherit;resize:vertical';
        const importButton = document.createElement('button'); importButton.type = 'button'; importButton.className = 'responses-import'; importButton.textContent = 'Add pasted responses';
        const bulkStatus = document.createElement('p'); bulkStatus.className = 'responses-import-status muted'; bulkStatus.setAttribute('role', 'status'); bulkStatus.setAttribute('aria-live', 'polite');
        importButton.addEventListener('click', () => {
          try {
            const lines = profile[phase][mode][filter.value];
            const {added, skipped} = this.parseResponseBatch(bulkInput.value, lines);
            if (added.length) { lines.push(...added); this.responseChanged(); render(); }
            bulkInput.value = '';
            bulkStatus.textContent = `${added.length} responses added to ${filter.value}. ${skipped} duplicates skipped. Review the list, then save responses.`;
          } catch (error) { bulkStatus.textContent = error.message; }
        });
        bulk.append(bulkInput, importButton, bulkStatus); tone.append(bulk);
        filter.addEventListener('change', () => { bulkStatus.textContent = ''; render(); }); render(); section.append(tone);
      }
      host.append(section);
    }
  }

  async saveResponses() {
    if (this._responsesPending || !this._responseProfile) return;
    const status = this.shadowRoot.querySelector('.responses-status');
    const profile = JSON.parse(JSON.stringify(this._responseProfile));
    for (const phase of Object.values(profile)) for (const mode of Object.values(phase)) for (const [action, lines] of Object.entries(mode)) {
      mode[action] = lines.map(line => line.trim());
      if (mode[action].some(line => !line || line.length > 1000) || new Set(mode[action]).size !== lines.length) {
        status.textContent = 'Responses must contain 1 to 1000 characters. Remove blank or duplicate lines before saving.'; return;
      }
    }
    this.responseBusy(true); status.textContent = 'Saving responses…';
    try {
      const result = await this._hass.callApi('POST', 'declan_two/management/routine-responses', {
        entity_id: this._responseEntity, profile, expected: this._responseExpected
      });
      if (result.saved !== true || typeof result.expected !== 'string') throw new Error('Save not confirmed');
      this._responseProfile = profile; this._responseExpected = result.expected; this._responsesDirty = false;
      this.renderResponseEditor();
      status.textContent = 'Responses saved. Declan will use these lists on the next request.';
    } catch (error) {
      const detail = error?.body?.error;
      status.textContent = typeof detail === 'string' ? detail : 'Could not save responses. Your edits are kept here; retry saving.';
    } finally { this.responseBusy(false); }
  }

  async loadHAAudit() {
    if (!this._hass || this._auditPending) return;
    const button = this.shadowRoot.querySelector('.audit-refresh');
    const status = this.shadowRoot.querySelector('.audit-status');
    this._auditPending = true;
    button.disabled = true;
    this._auditReport = null;
    this.shadowRoot.querySelector('.audit-results').replaceChildren();
    status.textContent = 'Inspecting current Home Assistant sources…';
    try {
      const report = await this._hass.callApi('GET', 'declan_two/ha-audit');
      if (report.read_only !== true || !Array.isArray(report.routines) || !Array.isArray(report.entities)) throw new Error('Invalid audit response');
      this._auditReport = report;
      const counts = report.summary || {};
      status.textContent = `Snapshot ${report.generated_at} (${report.coverage || 'coverage unknown'}): ${counts.scripts} scripts, ${counts.automations} automations, ${counts.entities} entities. ${counts.error} errors, ${counts.warning} warnings, ${counts.unverified} unverified findings. ` + (report.gaps || []).join('; ');
      this.renderHAAudit();
    } catch (error) {
      this._auditReport = null;
      this.shadowRoot.querySelector('.audit-results').replaceChildren();
      const code = Number(error?.status_code || error?.status || 0);
      const explanation = code === 401 ? 'Your Home Assistant session has expired. Sign in again.'
        : code === 403 ? 'Home Assistant administrator access is required.'
        : code === 404 ? 'The audit endpoint is not loaded. Restart Home Assistant after updating the Declan integration.'
        : code === 503 ? 'The audit collector failed. Check the Home Assistant log for the audit error type.'
        : code >= 500 ? 'Home Assistant could not complete the audit. Check its logs for the collector error.'
        : error?.message === 'Invalid audit response' ? 'The audit returned an invalid response. Update the Declan integration and reload this page.'
        : 'Could not reach the audit endpoint. Check your Home Assistant connection and retry.';
      status.textContent = `Audit unavailable${code ? ' (HTTP ' + code + ')' : ''}. ${explanation} No current findings are available.`;
    } finally {
      this._auditPending = false;
      button.disabled = false;
    }
  }

  renderHAAudit() {
    const root = this.shadowRoot.querySelector('.audit-results');
    root.replaceChildren();
    const report = this._auditReport;
    if (!report) return;
    const query = this.shadowRoot.querySelector('.audit-search').value.trim().toLowerCase();
    const reviewFilter = this.shadowRoot.querySelector('.audit-review-filter').value;
    const showStale = this.shadowRoot.querySelector('.audit-show-stale').checked;
    const routines = report.routines.filter(item => showStale || !item.stale);
    const reviewed = routines.filter(item => item.reviewed).length;
    this.shadowRoot.querySelector('.audit-filter-status').textContent =
      `${reviewed} reviewed, ${routines.length - reviewed} unreviewed routines.` +
      (query ? ' Search is active and hides non-matching routines. Clear search to see the full list.' : '');
    this.shadowRoot.querySelector('.audit-search-clear').hidden = !query;
    const matches = item => JSON.stringify(item).toLowerCase().includes(query);
    const addText = (parent, tag, text) => {
      const element = document.createElement(tag);
      element.textContent = text;
      parent.append(element);
      return element;
    };
    for (const [title, rows] of [['Scripts & automations', report.routines], ['Entities', report.entities]]) {
      const matching = rows.filter(matches).filter(item => showStale || !item.stale).filter(item => title === 'Entities' || reviewFilter === 'all' || (reviewFilter === 'reviewed' ? item.reviewed : !item.reviewed));
      const group = document.createElement('details');
      group.className = 'settings-spotify';
      addText(group, 'summary', `${title} (${matching.length})`);
      addText(group, 'p', 'Showing up to 50 matches. Use search to narrow the list.');
      for (const item of matching.slice(0, 50)) {
        const details = document.createElement('details');
        details.className = 'timeline-subsection audit-routine';
        const findings = item.findings || [];
        const problems = findings.filter(finding => finding.severity !== 'unverified');
        const unverified = findings.filter(finding => finding.severity === 'unverified');
        const summary = document.createElement('summary');
        details.append(summary);
        addText(summary, 'span', item.name).className = 'audit-routine-name';
        if (item.name !== item.entity_id) addText(summary, 'span', item.entity_id).className = 'audit-routine-id';
        const meta = addText(summary, 'span', `${item.state || 'no state'}${item.disabled ? ' · disabled' : ''}`);
        meta.className = 'audit-routine-meta';
        const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
        if (item.findings) {
          for (const severity of ['error', 'warning']) {
            const total = problems.filter(finding => finding.severity === severity).length;
            if (total) {
              meta.append(' · ');
              addText(meta, 'span', plural(total, severity)).className = 'audit-' + severity;
            }
          }
          if (!problems.length) meta.append(findings.length ? ' · No static issues found' : ' · No static issues found; device success unverified');
          if (unverified.length) meta.append(` · ${unverified.length} unverified (info)`);
          meta.append(item.reviewed ? ' · Reviewed' : ' · Unreviewed');
          if (item.review_changed) {
            addText(meta, 'span', ' - Changed since review');
            addText(details, 'p', 'Configuration or findings changed since this review. Your Reviewed flag is kept. Review the current findings and untick Reviewed if you want to reopen this item.');
          }
          if (item.stale) addText(details, 'p', 'Stale entity record: Home Assistant has no loaded routine definition for this entity.');
          const actions = document.createElement('div');
          actions.className = 'audit-routine-actions';
          details.append(actions);
          const label = addText(actions, 'label', 'Reviewed');
          const checkbox = document.createElement('input');
          checkbox.type = 'checkbox';
          checkbox.checked = item.reviewed === true;
          checkbox.disabled = !item.fingerprint;
          label.prepend(checkbox);
          checkbox.addEventListener('change', () => this.setAuditReviewed(item, checkbox));
          if (item.yaml_available) {
            const download = addText(actions, 'button', 'Download YAML');
            download.type = 'button';
            download.className = 'audit-yaml-download';
            download.addEventListener('click', () => this.downloadAuditYaml(item, download));
          }
          if (!item.stale && typeof item.editor_path === 'string' && /^\/config\/(script|automation)\/edit\/[^/?#]+$/.test(item.editor_path)) {
            const edit = addText(actions, 'button', 'Edit YAML');
            edit.type = 'button';
            edit.className = 'audit-yaml-edit';
            edit.title = 'Open the Home Assistant editor. Choose the three-dot menu, then Edit in YAML.';
            edit.addEventListener('click', () => this.openAuditEditor(item));
          }
          if (item.reviewed) {
            const when = item.reviewed_at ? new Date(item.reviewed_at) : null;
            addText(details, 'p', `Reviewed · ${when && !Number.isNaN(when.getTime()) ? when.toLocaleString() : item.reviewed_at || ''}`);
          }
        }
        for (const finding of problems) addText(details, 'p', `${finding.severity}: ${finding.code} (${finding.path}). ${finding.recommendation}`);
        if (unverified.length) {
          const box = document.createElement('details');
          box.className = 'audit-unverified';
          addText(box, 'summary', `${plural(unverified.length, 'unverified check')} - informational, not errors`);
          addText(box, 'p', 'The audit only reads configuration. It never runs templates or touches devices, so anything Home Assistant works out at run time cannot be checked here. Confirm these by opening a recent run in Home Assistant Traces.');
          const groups = new Map();
          for (const finding of unverified) {
            if (!groups.has(finding.code)) groups.set(finding.code, []);
            groups.get(finding.code).push(finding);
          }
          for (const [code, rows] of groups) {
            addText(box, 'p', `${code} (${rows.length}). ${rows[0].recommendation}`);
            const list = document.createElement('ul');
            for (const row of rows) {
              const li = document.createElement('li');
              addText(li, 'code', row.path);
              list.append(li);
            }
            box.append(list);
          }
          details.append(box);
        }
        if (item.background_result) {
          const job = item.background_result;
          addText(details, 'p', `Background request ${job.job_id}: ${job.outcome} · ${job.updated_at}`);
          for (const step of job.steps || []) addText(details, 'p', `${step.target || step.path || step.entity_id || 'Step'}: ${step.status}`);
          if (job.reason) addText(details, 'p', `Background result: ${job.reason}`);
        }
        for (const dependency of item.dependencies || []) addText(details, 'p', `${dependency.kind}: ${dependency.id}`);
        for (const run of item.executions || []) {
          addText(details, 'p', `Run ${run.run_id}: ${run.status} · ${run.start || 'unknown time'} · Last step: ${run.last_step || 'unknown'}`);
          for (const step of run.steps || []) addText(details, 'p', `${step.path}: ${step.status}`);
          if (run.steps_truncated) addText(details, 'p', 'Showing first 100 observed action paths. Review the full trace in Home Assistant.');
        }
        group.append(details);
      }
      root.append(group);
    }
  }

  openAuditEditor(item) {
    const path = item.editor_path;
    if (item.stale || typeof path !== 'string' || !/^\/config\/(script|automation)\/edit\/[^/?#]+$/.test(path)) return;
    window.history.pushState({from:window.location.pathname + window.location.search}, '', path);
    window.dispatchEvent(new CustomEvent('location-changed', {detail:{replace:false}}));
  }

  async loadScriptSync() {
    if (!this._hass) return;
    const status = this.shadowRoot.querySelector('.script-sync-status');
    const list = this.shadowRoot.querySelector('.script-sync-list');
    status.textContent = 'Checking scripts and automations…';
    try {
      const data = await this._hass.callApi('GET', 'declan_two/script-sync');
      this.renderScriptSync(Array.isArray(data.scripts) ? data.scripts : []);
    } catch {
      list.replaceChildren();
      status.textContent = 'Could not compare them. Update the Declan integration if this persists.';
    }
  }

  renderScriptSync(rows) {
    const status = this.shadowRoot.querySelector('.script-sync-status');
    const list = this.shadowRoot.querySelector('.script-sync-list');
    const labels = {
      in_sync: ['In sync', 'ok'],
      ha_changed: ['Changed in Home Assistant: send this YAML to update the repo', 'warn'],
      repo_changed: ['Updated by Declan: apply it in Home Assistant', 'warn'],
      both_changed: ['Changed in both: Home Assistant wins', 'warn'],
      different: ['Different from the repo: Home Assistant wins', 'warn'],
      missing: ['Not in Home Assistant yet', 'warn'],
    };
    list.replaceChildren();
    const waiting = rows.filter(row => row.state !== 'in_sync').length;
    status.textContent = rows.length ? (waiting ? `${waiting} of ${rows.length} need attention.` : `All ${rows.length} are in sync.`) : 'Nothing to compare.';
    for (const row of rows) {
      const item = document.createElement('div'); item.className = 'script-sync-row';
      const title = document.createElement('strong'); title.textContent = `${row.alias} (${row.entity_id})`;
      const [text, tone] = labels[row.state] || [row.state, 'warn'];
      const state = document.createElement('span'); state.className = `script-sync-state ${tone}`; state.textContent = text;
      const actions = document.createElement('div'); actions.className = 'script-sync-actions';
      if (['repo_changed', 'missing', 'different', 'both_changed'].includes(row.state)) {
        const apply = document.createElement('button'); apply.type = 'button'; apply.textContent = 'Apply in Home Assistant';
        apply.addEventListener('click', () => { void this.scriptSyncAction(row, 'apply', apply); });
        actions.append(apply);
      }
      if (['ha_changed', 'different', 'both_changed'].includes(row.state)) {
        const keep = document.createElement('button'); keep.type = 'button'; keep.textContent = "Keep Home Assistant's version";
        keep.addEventListener('click', () => { void this.scriptSyncAction(row, 'keep_ha', keep); });
        const copy = document.createElement('button'); copy.type = 'button'; copy.textContent = 'Copy Home Assistant YAML';
        copy.addEventListener('click', async () => {
          try { await navigator.clipboard.writeText(row.ha_yaml); status.textContent = `Copied ${row.entity_id}. Paste it to Claude to update the repo.`; }
          catch { status.textContent = 'Could not copy. Select the YAML below instead.'; }
        });
        actions.append(copy, keep);
      }
      item.append(title, state, actions);
      if (row.diff) {
        const details = document.createElement('details'); const summary = document.createElement('summary');
        summary.textContent = 'Differences (repo → Home Assistant)';
        const pre = document.createElement('pre'); pre.textContent = row.diff;
        details.append(summary, pre); item.append(details);
      }
      list.append(item);
    }
  }

  async scriptSyncAction(row, action, button) {
    const status = this.shadowRoot.querySelector('.script-sync-status');
    if (action === 'apply' && !window.confirm(`Replace ${row.entity_id} in Home Assistant with the Declan version? ${row.entity_id.startsWith('automation.') ? 'automations.yaml' : 'scripts.yaml'} is backed up first.`)) return;
    button.disabled = true;
    try {
      const result = await this._hass.callApi('POST', 'declan_two/script-sync', {action, file: row.file});
      status.textContent = action === 'apply'
        ? `Applied ${row.entity_id}.` + (result.backup ? ` Backup: ${result.backup}` : '')
        : `Kept Home Assistant's version of ${row.entity_id}.`;
      await this.loadScriptSync();
    } catch (error) {
      const reason = error && error.body && typeof error.body.error === 'string' ? error.body.error : '';
      status.textContent = reason || (action === 'apply'
        ? 'Could not apply it. If the file was changed, its backup sits next to it. Check the Home Assistant log.'
        : 'Could not save that choice.');
    } finally {
      button.disabled = false;
    }
  }

  async downloadAuditYaml(item, button) {
    button.disabled = true;
    const status = this.shadowRoot.querySelector('.audit-status');
    try {
      const data = await this._hass.callApi('GET', 'declan_two/ha-audit/yaml?entity_id=' + encodeURIComponent(item.entity_id));
      if (data.entity_id !== item.entity_id || typeof data.yaml !== 'string' || !data.yaml.trim()) throw new Error('Invalid YAML response');
      const url = URL.createObjectURL(new Blob([data.yaml], {type:'application/yaml;charset=utf-8'}));
      const link = document.createElement('a');
      link.href = url;
      link.download = item.entity_id + '.yaml';
      this.shadowRoot.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      status.textContent = 'Downloaded the current loaded Home Assistant YAML for ' + item.entity_id + '.';
    } catch {
      status.textContent = 'Could not download YAML. Refresh the audit and check that the routine is still loaded.';
    } finally {
      button.disabled = false;
    }
  }

  async setAuditReviewed(item, checkbox) {
    const desired = checkbox.checked;
    checkbox.disabled = true;
    const status = this.shadowRoot.querySelector('.audit-status');
    try {
      const saved = await this._hass.callApi('POST', 'declan_two/ha-audit/reviews', {
        entity_id:item.entity_id, fingerprint:item.fingerprint, reviewed:desired
      });
      if (saved.entity_id !== item.entity_id || saved.reviewed !== desired) throw new Error('Invalid review response');
      item.reviewed = saved.reviewed;
      item.reviewed_at = saved.reviewed_at;
      item.review_changed = false;
      this.renderHAAudit();
      status.textContent = desired ? 'Marked reviewed. Hidden from Unreviewed routines.' : 'Marked unreviewed.';
    } catch (error) {
      checkbox.checked = item.reviewed === true;
      checkbox.disabled = false;
      status.textContent = Number(error?.status_code || error?.status) === 409
        ? 'This routine changed since the audit. Refresh and review the current version.'
        : 'Could not save the review flag. Your previous status has been kept.';
    }
  }

  renderScriptDiscovery() {
    const root = this.shadowRoot.querySelector('.routine-discovery');
    const count = this.shadowRoot.querySelector('.routines-discovery-count');
    if (!root || !count) return;
    const scripts = (this._scriptDiscovery || []).map(item => ({
      entity_id: item.entity_id,
      attributes: {friendly_name: item.name, area_id: item.area},
      declanSafe: item.safe,
      declanReason: item.reason
    })).sort((a, b) => (a.attributes?.friendly_name || a.entity_id).localeCompare(b.attributes?.friendly_name || b.entity_id));
    const query = (this.shadowRoot.querySelector('.routine-search')?.value || '').trim().toLowerCase();
    const matches = scripts.filter(entity => {
      const area = entity.attributes?.area_id || '';
      return [entity.entity_id, entity.attributes?.friendly_name || '', area].join(' ').toLowerCase().includes(query);
    });
    const visible = matches.slice(0, 40);
    root.replaceChildren();
    count.textContent = scripts.length + ' scripts discovered · ' + matches.length + ' matching' +
      (matches.length > visible.length ? ' · showing first ' + visible.length + ', refine your search' : '');
    for (const entity of visible) {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 0;border-bottom:1px solid #315568';
      const label = document.createElement('div');
      const title = document.createElement('strong');
      title.textContent = entity.attributes?.friendly_name || entity.entity_id;
      const id = document.createElement('div');
      id.className = 'muted';
      id.textContent = entity.entity_id;
      const availability = document.createElement('div');
      availability.className = 'muted';
      availability.textContent = 'Available to Declan automatically';
      label.append(title, id, availability);
      row.append(label);
      root.append(row);
    }
  }

  addRoutineRow(name = '', item = {}) {
    const root = this.shadowRoot.querySelector('.routine-entries');
    const row = document.createElement('div');
    row.className = 'settings-subsection routine-entry';
    row.style.cssText = 'border:1px solid #315568;border-radius:12px;padding:14px;margin-bottom:12px';
    const fields = [
      ['name', 'Routine key', name],
      ['script', 'HA script entity ID', item.script || ''],
      ['remote', 'Optional projector remote entity ID', item.remote || ''],
      ['phrases', 'Trigger phrases (one per line)', (item.phrases || []).join('\n')],
      ['fields', 'Script parameters (JSON object)', JSON.stringify(item.fields || {})]
    ];
    for (const [key, label, value] of fields) {
      const wrapper = document.createElement('label');
      wrapper.textContent = label;
      wrapper.style.cssText = 'display:grid;gap:5px;margin-bottom:12px';
      const input = key === 'phrases' || key === 'fields' ? document.createElement('textarea') : document.createElement('input');
      input.dataset.field = key;
      input.value = value;
      if (key === 'script' || key === 'remote') {
        const datalist = document.createElement('datalist');
        datalist.id = 'routine-scripts-' + Math.random().toString(36).slice(2);
        const scripts = Object.values(this._hass?.states || {}).filter(entity => entity.entity_id?.startsWith(key + '.'));
        for (const entity of scripts) {
          const option = document.createElement('option');
          option.value = entity.entity_id;
          option.label = entity.attributes?.friendly_name || entity.entity_id;
          datalist.append(option);
        }
        input.setAttribute('list', datalist.id);
        wrapper.append(datalist);
      }
      input.style.cssText = 'width:100%;background:#091923;color:#e7f7ff;border:1px solid #315568;border-radius:8px;padding:9px';
      wrapper.append(input);
      row.append(wrapper);
    }
    const label = document.createElement('label');
    label.textContent = 'Require confirmation ';
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.dataset.field = 'sensitive';
    checkbox.checked = item.sensitive === true;
    label.append(checkbox);
    row.append(label);
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = 'Remove';
    remove.addEventListener('click', () => row.remove());
    row.append(remove);
    root.append(row);
  }

  async loadRoutines() {
    const status = this.shadowRoot.querySelector('.routines-status');
    try {
      try {
        const discovered = await this._hass.callApi('GET', 'declan_two/script-discovery');
        this._scriptDiscovery = discovered.inspection === 'complete' ? discovered.scripts : [];
      } catch {
        this._scriptDiscovery = [];
      }
      this.renderScriptDiscovery();
      status.textContent = this._scriptDiscovery.length
        ? 'Discovered ' + this._scriptDiscovery.length + ' scripts. No approval or mapping required.'
        : 'Home Assistant script discovery unavailable. Check the Declan connection.';
    } catch (error) {
      status.textContent = 'Could not load Home Assistant scripts: ' + (error?.body?.error || error?.body?.status || error?.message || 'Unknown error');
    }
  }

  async saveRoutines() {
    const status = this.shadowRoot.querySelector('.routines-status');
    try {
      const routines = {};
      for (const row of this.shadowRoot.querySelectorAll('.routine-entry')) {
        const field = key => row.querySelector('[data-field="' + key + '"]');
        const name = field('name').value.trim();
        if (!name) throw new Error('Enter a routine key.');
        if (!field('script').value.trim() && !field('remote').value.trim()) continue;
        const key = name === 'movie_time' ? 'movie' : name === 'good_morning' ? 'morning' : name === 'good_night' ? 'night' : name;
        if (Object.hasOwn(routines, key)) throw new Error('Duplicate routine key: ' + key);
        if (!field('script').value.trim()) throw new Error('Select an HA script for ' + name + '.');
        routines[key] = {
          script: field('script').value.trim(),
          remote: field('remote').value.trim(),
          phrases: field('phrases').value.split('\n').map(x => x.trim().toLowerCase()).filter(Boolean),
          fields: JSON.parse(field('fields').value),
          sensitive: field('sensitive').checked
        };
      }
      const result = await this._hass.callApi('POST', 'declan_two/management/routines', {routines});
      if (!result.saved) throw new Error('Save not confirmed');
      status.textContent = 'Routine mappings saved.';
    } catch (error) {
      const detail = error?.body?.error || error?.body?.status || error?.message || error?.status || 'Unknown error';
      status.textContent = 'Could not save routines: ' + (typeof detail === 'string' ? detail : JSON.stringify(detail));
    }
  }

  async openUpdatesPage() {
    void this.loadManualTests();
    // Read installation state first; do not check releases during an installation.
    await this.loadUpdateStatus();
    if (!this.isConnected || !this.shadowRoot.querySelector('#panel-updates') ||
        this.shadowRoot.querySelector('#panel-updates').hidden) return;
    if (this.shadowRoot.querySelector('.updates-check').disabled) return;
    await this.checkUpdates();
  }

  stopUpdatePolling() {
    if (this._updatePoll !== null) {
      clearTimeout(this._updatePoll);
      this._updatePoll = null;
    }
  }

  disconnectedCallback() {
    this.cancelMicrophone();
    this.stopUpdatePolling();
  }

  scheduleUpdatePoll() {
    this.stopUpdatePolling();
    if (!this.isConnected || !this.shadowRoot.querySelector('#panel-updates') ||
        this.shadowRoot.querySelector('#panel-updates').hidden) return;
    this._updatePoll = setTimeout(() => {
      this._updatePoll = null;
      void this.loadUpdateStatus();
    }, 4000);
  }

  async loadUpdateStatus() {
    const status = this.shadowRoot.querySelector('.updates-status');
    const recovery = this.shadowRoot.querySelector('.updates-recovery');
    this.stopUpdatePolling();
    try {
      const data = await this._hass.callApi('GET', 'declan_two/updates');
      this.shadowRoot.querySelector('.update-version').textContent = 'Backend version: ' + (data.current || 'unknown');
      if (data.integration_version) this.shadowRoot.querySelector('.integration-version').textContent = 'Integration version: ' + data.integration_version;
      // A release that has just finished installing has its own list of tests.
      if (this._manualTests && data.current && data.current !== this._updateVersion && this._updateVersion) void this.loadManualTests();
      if (data.current) this._updateVersion = data.current;
      const state = data.state || 'idle';
      const labels = {
        idle: 'Ready to check for releases.',
        installing: 'Installing the selected release. Please wait.',
        restarting: 'Restarting Declan and checking its health.',
        failed: 'Installation failed. Check backend logs and confirm the previous release is healthy.'
      };
      const steps = {
        'check-release': 'checking the release', clone: 'downloading the release', 'verify-tag': 'verifying the release tag',
        'create-venv': 'creating the Python environment', 'install-dependencies': 'installing dependencies',
        'check-crypto-runtime': 'checking the voice encryption runtime', 'check-voice-data': 'checking voice data and key',
        'check-server-starts': 'test-starting the new release', 'link-data': 'linking the data folder',
        'snapshot-data': 'backing up data', activate: 'switching releases', validate: 'validating the request'
      };
      const failedStep = state === 'failed' && typeof data.failed_step === 'string' ?
        ' It stopped while ' + (steps[data.failed_step] || data.failed_step) + '.' : '';
      status.textContent = data.enabled ? (labels[state] || 'Updater: ' + state) + failedStep +
        (data.version ? ' (' + data.version + ')' : '') +
        (data.error ? ' — ' + data.error : '') : 'Backend updater is not enabled on this installation.';
      recovery.hidden = state !== 'failed';
      recovery.textContent = state === 'failed' ?
        'The updater may have restored the previous release. Confirm backend health before trying again; do not repeatedly reinstall.' : '';
      this.shadowRoot.querySelector('.updates-check').disabled = !data.enabled ||
        state === 'installing' || state === 'restarting';
      if (state === 'installing' || state === 'restarting') this.scheduleUpdatePoll();
      this.shadowRoot.querySelector('.updates-install').disabled = !data.enabled ||
        data.state === 'installing' || data.state === 'restarting' ||
        !this.shadowRoot.querySelector('#panel-updates .updates-select').value;
    } catch (error) {
      status.textContent = 'Cannot read backend update status. Check the connection and administrator permissions.';
      recovery.hidden = false;
      recovery.textContent = 'The backend may be restarting. Refresh the status after reconnecting; do not assume installation succeeded.';
    }
  }

  async loadManualTests() {
    const progress = this.shadowRoot.querySelector('.manual-tests-progress');
    const content = this.shadowRoot.querySelector('.manual-tests-content');
    try {
      const data = await this._hass.callApi('GET', 'declan_two/manual-tests');
      if (!Array.isArray(data?.groups) || typeof data.version !== 'string' || !data.results || !data.earlier) throw new Error('Invalid manual tests');
      this._manualTests = data;
      this.renderManualTests();
      content.hidden = false;
    } catch (error) {
      this._manualTests = null;
      content.hidden = true;
      progress.textContent = [403, 404].includes(error?.status_code)
        ? 'Update the Declan backend and integration to use the manual tests.'
        : 'Could not load the manual tests. Open Updates again to retry.';
    }
  }

  renderManualTests() {
    const holder = this.shadowRoot.querySelector('.manual-tests-groups');
    const wasOpen = new Set([...holder.querySelectorAll('details[open]')].map(group => group.dataset.group));
    const first = !holder.children.length;
    const add = (parent, tag, className, text) => {
      const element = document.createElement(tag);
      if (className) element.className = className;
      if (text) element.textContent = text;
      parent.append(element);
      return element;
    };
    holder.replaceChildren();
    for (const [index, group] of this._manualTests.groups.entries()) {
      const details = add(holder, 'details', 'manual-tests-group');
      details.dataset.group = group.id;
      details.open = first ? index === 0 : wasOpen.has(group.id);
      const summary = add(details, 'summary', '', group.title + ' ');
      add(summary, 'span', 'manual-tests-count');
      add(details, 'p', 'muted', group.when);
      const list = add(details, 'ul', 'manual-tests-list');
      for (const test of group.tests) {
        const row = add(list, 'li', 'manual-test');
        row.dataset.test = test.id;
        add(row, 'span', 'manual-test-area', test.area);
        add(row, 'p', 'manual-test-do', test.do);
        add(row, 'p', '', 'Should happen: ' + test.expect);
        if (test.note) add(row, 'p', 'muted', test.note);
        const earlier = this._manualTests.earlier[test.id];
        if (earlier?.result === 'fail') {
          add(row, 'p', 'manual-test-earlier', `Failed on ${earlier.version}` + (earlier.note ? `: ${earlier.note}` : ''));
        }
        const actions = add(row, 'div', 'manual-test-actions');
        actions.setAttribute('role', 'group');
        actions.setAttribute('aria-label', 'Result for: ' + test.do);
        for (const [result, label] of [['pass', 'Pass'], ['fail', 'Fail'], ['skipped', 'Skip']]) {
          const button = add(actions, 'button', '', label);
          button.type = 'button'; button.dataset.result = result;
          button.addEventListener('click', () => {
            // Pressing the chosen result again puts the test back to not done.
            const chosen = this._manualTests.results[test.id]?.result === result ? null : result;
            void this.saveManualTest(row, chosen);
          });
        }
        const failed = add(row, 'div', 'manual-test-failed');
        if (test.if_it_fails) add(failed, 'p', 'muted', 'Where to look: ' + test.if_it_fails);
        const label = add(failed, 'label', '', 'What went wrong?');
        const note = add(label, 'textarea', 'manual-test-note');
        note.maxLength = 500; note.rows = 2;
        note.value = this._manualTests.results[test.id]?.note || '';
        note.addEventListener('change', () => {
          if (this._manualTests.results[test.id]?.result === 'fail') void this.saveManualTest(row, 'fail');
        });
      }
    }
    this.showManualTestProgress();
  }

  showManualTestProgress() {
    if (!this._manualTests) return;
    const {groups, results, version} = this._manualTests;
    const filter = this.shadowRoot.querySelector('.manual-tests-filter').value;
    const totals = {pass:0, fail:0, skipped:0, todo:0};
    for (const group of groups) {
      const details = this.shadowRoot.querySelector(`.manual-tests-group[data-group="${group.id}"]`);
      let done = 0, failures = 0;
      for (const test of group.tests) {
        const result = results[test.id]?.result || 'todo';
        totals[result] += 1;
        if (result !== 'todo') done += 1;
        if (result === 'fail') failures += 1;
        const row = details.querySelector(`.manual-test[data-test="${test.id}"]`);
        row.hidden = filter !== 'all' && filter !== result;
        row.querySelector('.manual-test-failed').hidden = result !== 'fail';
        for (const button of row.querySelectorAll('.manual-test-actions button')) {
          button.setAttribute('aria-pressed', String(button.dataset.result === result));
        }
      }
      details.querySelector('.manual-tests-count').textContent = `${done} of ${group.tests.length} done` + (failures ? `, ${failures} failed` : '');
    }
    this.shadowRoot.querySelector('.manual-tests-progress').textContent =
      `${version}: ${totals.pass} passed, ${totals.fail} failed, ${totals.skipped} skipped, ${totals.todo} to do`;
    this.shadowRoot.querySelector('.manual-tests-copy').disabled = !totals.fail;
    this.shadowRoot.querySelector('.manual-tests-clear').disabled = !(totals.pass + totals.fail + totals.skipped);
  }

  async saveManualTest(row, result) {
    const test = row.dataset.test;
    const status = this.shadowRoot.querySelector('.manual-tests-status');
    const buttons = [...row.querySelectorAll('.manual-test-actions button')];
    for (const button of buttons) button.disabled = true;
    status.textContent = '';
    try {
      const data = await this._hass.callApi('POST', 'declan_two/manual-tests',
        {test, result, note: result === 'fail' ? row.querySelector('.manual-test-note').value.trim() : ''});
      if (data.version !== this._manualTests?.version) { await this.loadManualTests(); return; }
      // Only this test's answer: another save may still be on its way.
      if (data.results[test]) this._manualTests.results[test] = data.results[test];
      else delete this._manualTests.results[test];
      this.showManualTestProgress();
    } catch {
      status.textContent = 'That result was not saved. Try again.';
    } finally {
      for (const button of buttons) button.disabled = false;
    }
  }

  async copyManualTestFailures() {
    const {groups, results, version} = this._manualTests;
    const status = this.shadowRoot.querySelector('.manual-tests-status');
    const lines = groups.flatMap(group => group.tests).filter(test => results[test.id]?.result === 'fail').map(test =>
      `- ${test.area}: ${test.do}\n  Should happen: ${test.expect}` + (results[test.id].note ? `\n  What happened: ${results[test.id].note}` : ''));
    try {
      await navigator.clipboard.writeText(`Declan ${version}, failed manual tests:\n${lines.join('\n')}`);
      status.textContent = `Copied ${lines.length} failed ${lines.length === 1 ? 'test' : 'tests'}.`;
    } catch {
      status.textContent = 'This browser would not copy. Choose Failed above to see them together.';
    }
  }

  async clearManualTests() {
    const status = this.shadowRoot.querySelector('.manual-tests-status');
    if (!window.confirm(`Clear every manual test result for ${this._manualTests.version}? Other releases are kept.`)) return;
    try {
      this._manualTests = await this._hass.callApi('POST', 'declan_two/manual-tests', {clear:true});
      this.renderManualTests();
      status.textContent = 'Cleared.';
    } catch {
      status.textContent = 'The results were not cleared. Try again.';
    }
  }

  newerBackendRelease(candidate, current) {
    const parse = value => typeof value === 'string' ? value.trim().match(/^v?(\d+)\.(\d+)\.(\d+)(?:-([A-Za-z0-9.-]+))?$/) : null;
    const next = parse(candidate), installed = parse(current);
    if (!next || !installed) return false;
    for (let index = 1; index <= 3; index++) {
      if (Number(next[index]) !== Number(installed[index])) return Number(next[index]) > Number(installed[index]);
    }
    if (!next[4] || !installed[4]) return Boolean(!next[4] && installed[4]);
    const left = next[4].split('.'), right = installed[4].split('.');
    for (let index = 0; index < Math.max(left.length, right.length); index++) {
      if (left[index] === right[index]) continue;
      if (left[index] === undefined || right[index] === undefined) return right[index] === undefined;
      const leftNumeric = /^\d+$/.test(left[index]), rightNumeric = /^\d+$/.test(right[index]);
      if (leftNumeric && rightNumeric) return Number(left[index]) > Number(right[index]);
      if (leftNumeric !== rightNumeric) return rightNumeric;
      return left[index] > right[index];
    }
    return false;
  }

  renderConnectionUpdates(data) {
    const status = this.shadowRoot.querySelector('.overview-update-status');
    const current = data.current;
    if (!Array.isArray(data.versions) || typeof current !== 'string' || !/^v?\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?$/.test(current)) {
      status.textContent = 'Could not determine update availability. Open Updates for details.';
      return;
    }
    const newer = data.versions.filter(version => this.newerBackendRelease(version, current));
    const latest = newer.reduce((best, version) => !best || this.newerBackendRelease(version, best) ? version : best, null);
    status.textContent = latest ? `Update available: ${latest}. Open Updates to review and install.`
      : data.versions.length ? 'Backend is up to date for the selected release channel.' : 'No eligible releases found. Open Updates for details.';
  }

  async checkConnectionUpdates() {
    if (!this._hass || this._overviewUpdatePending) return;
    const button = this.shadowRoot.querySelector('.overview-update-check');
    const status = this.shadowRoot.querySelector('.overview-update-status');
    this._overviewUpdatePending = true;
    button.disabled = true;
    status.textContent = 'Checking for backend updates…';
    try {
      const state = await this._hass.callApi('GET', 'declan_two/updates');
      if (!state || typeof state.enabled !== 'boolean') throw new Error('Invalid update status');
      if (!state.enabled) {
        status.textContent = 'Backend updater is not enabled. Open Updates for details.';
        return;
      }
      if (state.state === 'installing' || state.state === 'restarting') {
        status.textContent = 'Backend update in progress. Open Updates to follow progress.';
        return;
      }
      const data = await this._hass.callApi('POST', 'declan_two/updates', {
        operation:'check', include_prereleases:this.shadowRoot.querySelector('.update-prereleases').checked
      });
      this.renderConnectionUpdates(data);
    } catch {
      status.textContent = 'Update check unavailable. Open Updates to retry.';
    } finally {
      this._overviewUpdatePending = false;
      button.disabled = false;
    }
  }

  async checkUpdates() {
    const status = this.shadowRoot.querySelector('.updates-status');
    const select = this.shadowRoot.querySelector('#panel-updates .updates-select');
    const button = this.shadowRoot.querySelector('.updates-check');
    button.disabled = true;
    select.replaceChildren(new Option('Checking…', ''));
    this.shadowRoot.querySelector('.updates-install').disabled = true;
    try {
      const data = await this._hass.callApi('POST', 'declan_two/updates', {
        operation: 'check', include_prereleases: this.shadowRoot.querySelector('.update-prereleases').checked
      });
      const versions = Array.isArray(data.versions) ? data.versions.filter(version => typeof version === 'string' && version.trim()) : [];
      select.replaceChildren();
      for (const version of versions) select.add(new Option(version, version));
      if (versions.length) {
        // The updater returns releases newest first; select the first eligible release.
        select.selectedIndex = 0;
        this.shadowRoot.querySelector('.updates-install').disabled = false;
        status.textContent = 'Latest eligible release ' + select.value + ' selected. Ready to install.';
      } else {
        select.add(new Option('No eligible releases', ''));
        this.shadowRoot.querySelector('.updates-install').disabled = true;
        status.textContent = 'No eligible releases found.';
      }
      this.shadowRoot.querySelector('.update-version').textContent = 'Backend version: ' + (data.current || 'unknown');
      this.renderConnectionUpdates(data);
    } catch (error) {
      select.replaceChildren(new Option('Check failed', ''));
      status.textContent = 'Release check failed: ' + (error?.message || 'backend unavailable');
    } finally { button.disabled = false; }
  }

  async installUpdate() {
    const select = this.shadowRoot.querySelector('#panel-updates .updates-select');
    const version = select.value;
    if (!version || !window.confirm('Install Declan backend release ' + version +
      '? The backend may restart and automatically roll back if its health check fails.')) return;
    const button = this.shadowRoot.querySelector('.updates-install');
    const status = this.shadowRoot.querySelector('.updates-status');
    button.disabled = true;
    try {
      await this._hass.callApi('POST', 'declan_two/updates', {
        operation: 'install', version,
        include_prereleases: this.shadowRoot.querySelector('.update-prereleases').checked
      });
      status.textContent = 'Installation queued. Refresh installation status to follow progress.';
      void this.loadUpdateStatus();
    } catch (error) {
      status.textContent = 'Install not queued: ' + (error?.message || 'backend unavailable');
    }
  }

  set hass(value) {
    this._hass = value;
    if (!this._loaded && value) {
      this._loaded = true;
      void this.refresh();
    }
  }





  async refreshPlaylists(category) {
    if (this._playlistsPending || !this._hass || !category) return;
    const status = this.shadowRoot.querySelector('.playlists-status');
    this._playlistsPending = true;
    status.textContent = 'Searching Spotify for ' + category.replace(/_/g, ' ') + ' playlists…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/music-playlists',
                                                {category, operation: 'refresh'});
      if (!response || !response.categories) throw new Error('Discovery did not start');
      for (let attempt = 0; attempt < 30; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        const current = await this._hass.callApi('GET', 'declan_two/music-playlists');
        if (!current || !current.categories) throw new Error('Discovery status unavailable');
        if (!current.refresh?.running) {
          this._playlistCatalogue = current.categories;
          this.renderPlaylists(category);
          status.textContent = current.refresh?.error
            ? 'Spotify search failed for ' + category + '. Existing playlists were kept. ' + current.refresh.error
            : 'Spotify discovery finished for ' + category + ': ' +
              (current.categories[category]?.playlists?.length || 0) + ' of 25 playlists. Other categories preserved.';
          return;
        }
      }
      status.textContent = 'Spotify discovery is still running. Check again shortly.';
    } catch {
      status.textContent = 'Could not refresh ' + category + '. Check the Declan connection.';
    } finally {
      this._playlistsPending = false;
    }
  }

  async loadPlaylists() {
    if (this._playlistsPending || !this._hass || typeof this._hass.callApi !== 'function') return;
    this._playlistsPending = true;
    const status = this.shadowRoot.querySelector('.playlists-status');
    status.textContent = 'Loading playlists from Home Assistant…';
    try {
      const data = await this._hass.callApi('GET', 'declan_two/music-playlists');
      if (!data || !data.categories || typeof data.categories !== 'object') throw new Error('Invalid playlist response');
      this._playlistCatalogue = data.categories;
      this._playlistPreferences = data.preferences || {};
      this.renderPlaylists();
    } catch {
      status.textContent = 'Could not load Spotify playlists. Check the Declan 2.0 connection and try again.';
    } finally {
      this._playlistsPending = false;
    }
  }

  renderPlaylists(openCategory = null) {
    const status = this.shadowRoot.querySelector('.playlists-status');
    const list = this.shadowRoot.querySelector('.playlists-list');
    const catalogue = this._playlistCatalogue || {};
    const previouslyOpen = new Set(Array.from(list.querySelectorAll('details[open][data-playlist-category]'))
      .map(node => node.dataset.playlistCategory));
    if (openCategory) previouslyOpen.add(openCategory);
    list.replaceChildren();
    const genreSelect = this.shadowRoot.querySelector('.playlists-global-add select[name="category"]');
    const previousGenre = genreSelect.value;
    genreSelect.replaceChildren();
    for (const category of Object.keys(catalogue)) {
      const option = document.createElement('option');
      option.value = category;
      option.textContent = category.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
      genreSelect.append(option);
    }
    if (catalogue[previousGenre]) genreSelect.value = previousGenre;
    for (const [category, data] of Object.entries(catalogue)) {
      const playlists = Array.isArray(data.playlists) ? data.playlists : [];
      const details = document.createElement('details');
      details.className = 'settings-subsection playlist-category-accordion';
      details.dataset.playlistCategory = category;
      details.open = previouslyOpen.has(category);
      const summary = document.createElement('summary');
      const label = category.replace(/_/g, ' ').replace(/\b\w/g, letter => letter.toUpperCase());
      summary.textContent = label + ' (' + playlists.length + '/25)';
      details.append(summary);
      if (category === 'sexy_time') {
        const note = document.createElement('p');
        note.className = 'muted';
        note.textContent = 'Sexy Time only plays playlists you added here or starred (★ Favourite). '
          + 'Ones Declan found himself are skipped until you star them. With none approved, it plays the built-in Sexy Time playlist.';
        details.append(note);
      }
      const refresh = document.createElement('button');
      refresh.type = 'button';
      refresh.className = 'playlists-refresh';
      refresh.textContent = 'Refresh ' + label;
      details.append(refresh);
      if (!playlists.length) {
        const empty = document.createElement('p');
        empty.className = 'muted';
        empty.textContent = 'No playlists saved yet.';
        details.append(empty);
      }
      for (const uri of playlists) {
        const row = document.createElement('div');
        row.className = 'player-row';
        const title = document.createElement('span');
        title.className = 'playlist-entry-title';
        title.style.overflowWrap = 'anywhere';
        const name = data.titles?.[uri];
        title.textContent = name || uri;
        row.append(title);
        const plays = document.createElement('span');
        plays.className = 'muted';
        plays.textContent = 'Plays: ' + (this._playlistPreferences?.play_counts?.[uri] || 0);
        row.append(plays);
        const favourite = (this._playlistPreferences?.favourites || []).includes(uri);
        if (category === 'sexy_time' && !favourite && !(data.manual || []).includes(uri)
            && !(data.favourites || []).includes(uri)) {
          const unapproved = document.createElement('span');
          unapproved.className = 'muted playlist-unapproved';
          unapproved.textContent = 'Not approved';
          row.append(unapproved);
        }
        const favouriteButton = document.createElement('button');
        favouriteButton.type = 'button';
        favouriteButton.dataset.playlistOperation = favourite ? 'unfavourite' : 'favourite';
        favouriteButton.dataset.playlistUri = uri;
        favouriteButton.textContent = favourite ? '★ Favourite' : '☆ Favourite';
        favouriteButton.setAttribute('aria-pressed', String(favourite));
        row.append(favouriteButton);
        const dislikeButton = document.createElement('button');
        dislikeButton.type = 'button';
        dislikeButton.dataset.playlistOperation = 'dislike';
        dislikeButton.dataset.playlistUri = uri;
        dislikeButton.textContent = 'Dislike / never play';
        row.append(dislikeButton);
        if (name) {
          const link = document.createElement('a');
          link.href = uri.replace('spotify://playlist/', 'https://open.spotify.com/playlist/');
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.className = 'playlist-entry-link';
          link.textContent = 'Open in Spotify';
          row.append(link);
        }
        if ((data.manual || []).includes(uri)) {
          const pinned = document.createElement('span');
          pinned.textContent = 'Your playlist · protected from refresh';
          row.append(pinned);
        } else if (favourite || (data.favourites || []).includes(uri)) {
          const pinned = document.createElement('span');
          pinned.textContent = 'Liked · protected from refresh';
          row.append(pinned);
        }
        for (const [operation, action] of [['remove', 'Remove'], ['delete', 'Delete / exclude']]) {
          const button = document.createElement('button');
          button.type = 'button';
          button.dataset.playlistOperation = operation;
          button.dataset.playlistUri = uri;
          button.textContent = action;
          button.setAttribute('aria-label', action + ' ' + uri);
          row.append(button);
        }
        details.append(row);
      }
      if (Array.isArray(data.excluded) && data.excluded.length) {
        const heading = document.createElement('h3');
        heading.textContent = 'Excluded from discovery';
        details.append(heading);
        for (const uri of data.excluded) {
          const row = document.createElement('div');
          row.className = 'player-row';
          const title = document.createElement('span');
          title.textContent = uri;
          title.style.overflowWrap = 'anywhere';
          const button = document.createElement('button');
          button.type = 'button';
          button.textContent = 'Restore';
          button.dataset.playlistOperation = (this._playlistPreferences?.disliked_playlists || []).includes(uri) ? 'restore' : 'remove';
          button.dataset.playlistUri = uri;
          row.append(title, button);
          details.append(row);
        }
      }
      list.append(details);
    }
    const dislikedPlaylists = this._playlistPreferences?.disliked_playlists || [];
    const blockedPlaylists = document.createElement('details');
    blockedPlaylists.className = 'settings-subsection playlist-category-accordion';
    blockedPlaylists.dataset.playlistCategory = 'disliked_playlists';
    blockedPlaylists.open = previouslyOpen.has('disliked_playlists') || openCategory === 'disliked_playlists';
    const blockedHeading = document.createElement('summary');
    blockedHeading.textContent = 'Disliked playlists (' + dislikedPlaylists.length + ')';
    blockedPlaylists.append(blockedHeading);
    for (const uri of dislikedPlaylists) {
      const row = document.createElement('div');
      row.className = 'player-row';
      const label = document.createElement('span');
      label.textContent = uri;
      const restore = document.createElement('button');
      restore.type = 'button';
      restore.textContent = 'Restore playlist';
      restore.dataset.playlistOperation = 'restore';
      restore.dataset.playlistUri = uri;
      row.append(label, restore);
      blockedPlaylists.append(row);
    }
    list.append(blockedPlaylists);
    const dislikedSongs = this._playlistPreferences?.disliked_songs || [];
    const songs = document.createElement('details');
    songs.className = 'settings-subsection playlist-category-accordion';
    songs.dataset.playlistCategory = 'disliked_songs';
    songs.open = previouslyOpen.has('disliked_songs') || openCategory === 'disliked_songs';
    const heading = document.createElement('summary');
    heading.textContent = 'Disliked songs (' + dislikedSongs.length + ')';
    songs.append(heading);
    for (const uri of dislikedSongs) {
      const row = document.createElement('div');
      row.className = 'player-row';
      const label = document.createElement('span');
      label.textContent = uri;
      const restore = document.createElement('button');
      restore.type = 'button';
      restore.textContent = 'Restore song';
      restore.dataset.playlistOperation = 'restore';
      restore.dataset.playlistUri = uri;
      row.append(label, restore);
      songs.append(row);
    }
    list.append(songs);
    status.textContent = Object.keys(catalogue).length + ' Spotify categories loaded. Expand a genre to manage its playlists.';
  }

  async updatePlaylist(operation, playlist, category) {
    if (this._playlistsPending || !this._hass || !playlist || !category) return;
    this._playlistsPending = true;
    const status = this.shadowRoot.querySelector('.playlists-status');
    status.textContent = 'Saving ' + category + ' playlist change…';
    try {
      const data = await this._hass.callApi('POST', 'declan_two/music-playlists',
                                           {category, playlist: playlist.trim(), operation});
      if (!data || !data.categories) throw new Error('Save not confirmed');
      const updated = await this._hass.callApi('GET', 'declan_two/music-playlists');
      this._playlistCatalogue = updated.categories;
      this._playlistPreferences = updated.preferences || {};
      this.renderPlaylists(category);
      status.textContent = 'Saved playlist change for ' + category + '.';
    } catch {
      status.textContent = 'Playlist change failed. Check the link, the 25-playlist limit and Declan connection.';
    } finally {
      this._playlistsPending = false;
    }
  }

  async addPlaylistGenre(genre) {
    if (this._playlistsPending || !this._hass) return;
    this._playlistsPending = true;
    const status = this.shadowRoot.querySelector('.playlists-status');
    status.textContent = 'Adding Spotify genre…';
    try {
      const data = await this._hass.callApi('POST', 'declan_two/music-playlists',
                                           {operation: 'add_genre', genre: genre.trim()});
      if (!data?.categories) throw new Error('Genre was not saved');
      this._playlistCatalogue = data.categories;
      this._playlistPreferences = data.preferences || {};
      this.renderPlaylists();
      this.shadowRoot.querySelector('.playlists-new-genre input').value = '';
      status.textContent = 'Genre added. You can now add playlists or refresh it from Spotify.';
    } catch {
      status.textContent = 'Could not add genre. Check the name or whether it already exists.';
    } finally {
      this._playlistsPending = false;
    }
  }

  async loadPlayers() {
    if (this._playersPending || !this._hass || typeof this._hass.callApi !== 'function') return;
    this._playersPending = true;
    const status = this.shadowRoot.querySelector('.players-status');
    const list = this.shadowRoot.querySelector('.players-list');
    const save = this.shadowRoot.querySelector('.players-save');
    save.disabled = true;
    status.textContent = 'Loading Home Assistant areas and Music Assistant players…';
    try {
      const data = await this._hass.callApi('GET', 'declan_two/media-players');
      if (!data || !Array.isArray(data.rooms) || !Array.isArray(data.players) || !data.selected) throw new Error('Invalid player response');
      list.replaceChildren();
      for (const room of data.rooms) {
        const row = document.createElement('div');
        row.className = 'player-row';
        const label = document.createElement('label');
        const select = document.createElement('select');
        const id = 'player-' + data.rooms.indexOf(room);
        select.id = id;
        select.dataset.room = room;
        label.htmlFor = id;
        label.textContent = (data.room_labels && data.room_labels[room]) || room.replace(/\b[a-z]/g, character => character.toUpperCase());
        const empty = document.createElement('option');
        empty.value = '';
        empty.textContent = 'No approved player';
        select.append(empty);
        for (const player of data.players) {
          // Offline players can't be chosen. The saved one still shows, marked, so saving another room never drops it.
          if (!player.entity_id.startsWith('media_player.')
              || (player.state === 'unavailable' && player.entity_id !== data.selected[room])) continue;
          const option = document.createElement('option');
          option.value = player.entity_id;
          option.textContent = player.name + (player.area ? ' (' + player.area + ')' : '') + (player.state === 'unavailable' ? ' · Unavailable' : '');
          select.append(option);
        }
        select.value = data.selected[room] || '';
        select.addEventListener('change', () => { save.disabled = false; status.textContent = 'Unsaved changes'; });
        row.append(label, select);
        list.append(row);
      }
      this._playersLoaded = true;
      status.textContent = data.configured ? 'Current approved player mappings loaded.' : 'No mappings saved yet. Select players and save.';
    } catch {
      status.textContent = 'Could not load player mappings. Check the Declan backend and HA admin permissions.';
    } finally {
      this._playersPending = false;
    }
  }

  async savePlayers() {
    if (this._playersPending || !this._hass || typeof this._hass.callApi !== 'function') return;
    this._playersPending = true;
    const status = this.shadowRoot.querySelector('.players-status');
    const save = this.shadowRoot.querySelector('.players-save');
    save.disabled = true;
    const rooms = {};
    this.shadowRoot.querySelectorAll('.player-row select').forEach(select => {
      if (select.value) rooms[select.dataset.room] = select.value;
    });
    status.textContent = 'Saving approved players…';
    try {
      const data = await this._hass.callApi('POST', 'declan_two/media-players', {rooms});
      if (!data || !data.configured) throw new Error('Save not confirmed');
      status.textContent = 'Approved player mappings saved.';
    } catch {
      status.textContent = 'Save failed. Your changes may not have been applied. Refresh to verify.';
      save.disabled = false;
    } finally {
      this._playersPending = false;
    }
  }

  async replaceSpotifyCredentials() {
    const form = this.shadowRoot.querySelector('.spotify-form');
    const status = this.shadowRoot.querySelector('.spotify-save-status');
    const client_id = form.querySelector('.spotify-client-id').value.trim();
    const client_secret = form.querySelector('.spotify-client-secret').value.trim();
    if (!client_id || !client_secret) {
      status.textContent = 'Enter both values. Existing credentials have not been changed.';
      return;
    }
    if (!window.confirm('Replace the currently saved Spotify credentials? This cannot be undone.')) return;
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      const result = await this._hass.callApi('POST', 'declan_two/management/spotify',
        {client_id, client_secret, confirm: true});
      if (result.saved !== true) throw new Error('Not saved');
      form.reset();
      status.textContent = 'Spotify credentials replaced successfully.';
      await this.loadSettingsStatus();
    } catch {
      status.textContent = 'Could not replace Spotify credentials. Check the values and backend connection.';
    } finally {
      button.disabled = false;
    }
  }

  resetSettingsImport() {
    this._settingsImportPreview = null;
    this.shadowRoot.querySelector('.settings-import-apply').disabled = true;
    this.shadowRoot.querySelector('.settings-import-summary').textContent = '';
    this.shadowRoot.querySelector('.settings-import-status').textContent = '';
  }

  async previewSettingsImport() {
    this.resetSettingsImport();
    const input = this.shadowRoot.querySelector('.settings-import-file');
    const status = this.shadowRoot.querySelector('.settings-import-status');
    const file = input.files?.[0];
    if (!file || file.size > 262144) {
      status.textContent = 'Choose a Declan settings JSON file smaller than 256 KB.';
      return;
    }
    try {
      const documentData = JSON.parse(await file.text());
      if (!documentData || typeof documentData !== 'object' || Array.isArray(documentData)) throw new Error('Invalid JSON');
      const result = await this._hass.callApi('POST', 'declan_two/management/import', {document: documentData});
      if (!result?.expected || !result.settings) throw new Error('Invalid preview');
      this._settingsImportPreview = {document: documentData, expected: result.expected};
      this.shadowRoot.querySelector('.settings-import-summary').textContent =
        'Settings to import:\n' + JSON.stringify(result.settings, null, 2) +
        '\nLearned intentions: ' + result.learning_count +
        (result.replaces_learning ? ' (existing learning will be replaced)' : ' (existing learning retained)') +
        '\n' + (result.notice || '');
      this.shadowRoot.querySelector('.settings-import-apply').disabled = false;
      status.textContent = 'Preview ready. Review all changes before applying.';
    } catch {
      status.textContent = 'Import preview failed. Check the file format and backend connection.';
    }
  }

  async applySettingsImport() {
    const status = this.shadowRoot.querySelector('.settings-import-status');
    const preview = this._settingsImportPreview;
    if (!preview) return;
    if (!window.confirm('Apply the reviewed settings import? This will replace the listed configuration values.')) return;
    this.shadowRoot.querySelector('.settings-import-apply').disabled = true;
    try {
      const result = await this._hass.callApi('POST', 'declan_two/management/import',
        {document: preview.document, expected: preview.expected, confirm: true});
      if (result.saved !== true) throw new Error('Import not saved');
      status.textContent = 'Configuration imported. Previous settings recovery snapshot is available above.';
      this.shadowRoot.querySelector('.settings-import-file').value = '';
      this.shadowRoot.querySelector('.settings-import-summary').textContent = '';
    } catch {
      status.textContent = 'Import not applied. If settings changed since preview, preview the file again.';
    } finally {
      this._settingsImportPreview = null;
    }
  }

  async downloadSettings(operation) {
    const status = this.shadowRoot.querySelector('.settings-document-status');
    try {
      const result = await this._hass.callApi('GET', 'declan_two/management/' + operation);
      if (!result?.document) throw new Error('Missing document');
      const blob = new Blob([JSON.stringify(result.document, null, 2)], {type:'application/json'});
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'declan-' + operation + '-settings.json';
      link.click();
      URL.revokeObjectURL(url);
      status.textContent = 'Settings file prepared. Keep your backup somewhere safe.';
    } catch {
      status.textContent = 'Unable to retrieve settings ' + operation + '.';
    }
  }

  renderDeclanLogs() {
    const root = this.shadowRoot;
    const level = root.querySelector('.declan-log-level').value;
    const rank = {ALL: 0, INFO: 20, WARNING: 30, ERROR: 40, CRITICAL: 50};
    const entries = (this._declanLogEntries || []).filter(item => (rank[item.level] || 0) >= rank[level]);
    const lines = entries.map(item => item.time + ' [' + item.level + '] [' + item.source + '] ' + item.message);
    this._declanLogText = lines.join('\n');
    root.querySelector('.declan-logs-output').textContent = this._declanLogText || 'No Declan log entries at this level.';
    root.querySelector('.declan-logs-status').textContent = entries.length + ' recent log entries shown (newest first).';
  }

  async loadDeclanLogs() {
    const status = this.shadowRoot.querySelector('.declan-logs-status');
    status.textContent = 'Loading Declan logs…';
    try {
      const result = await this._hass.callApi('GET', 'declan_two/management/logs');
      if (!Array.isArray(result.entries)) throw new Error('Invalid log response');
      this._declanLogEntries = result.entries;
      this.renderDeclanLogs();
    } catch {
      status.textContent = 'Could not load Declan backend logs. Check the Declan connection.';
    }
  }

  async copyDeclanLogs() {
    const status = this.shadowRoot.querySelector('.declan-logs-status');
    try {
      await navigator.clipboard.writeText(this._declanLogText || '');
      status.textContent = 'Declan logs copied.';
    } catch {
      status.textContent = 'Copy unavailable. Select the log text to copy it.';
    }
  }

  async copyDiagnostics() {
    const output = this.shadowRoot.querySelector('.settings-diagnostics-output');
    const status = this.shadowRoot.querySelector('.settings-diagnostics-status');
    const value = output.textContent.trim();
    if (!value) {
      status.textContent = 'Load recent diagnostics before copying.';
      return;
    }
    try {
      await navigator.clipboard.writeText(value);
      status.textContent = 'Diagnostics copied to clipboard.';
    } catch {
      // Clipboard access may be unavailable in the iOS Home Assistant webview.
      // Select the existing output so the user can use the native Copy menu.
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(output);
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = 'Diagnostics selected. Use Copy from the selection menu.';
    }
  }

  async loadDiagnostics() {
    const status = this.shadowRoot.querySelector('.settings-diagnostics-status');
    const output = this.shadowRoot.querySelector('.settings-diagnostics-output');
    output.textContent = '';
    try {
      const result = await this._hass.callApi('GET', 'declan_two/management/diagnostics');
      if (!Array.isArray(result.traces)) throw new Error('Invalid diagnostics');
      output.textContent = JSON.stringify(result.traces, null, 2);
      status.textContent = 'Showing up to 30 recent traces.';
    } catch {
      status.textContent = 'Unable to load diagnostics.';
    }
  }

  async saveAIKey() {
    const form = this.shadowRoot.querySelector('.ai-key-form');
    const status = this.shadowRoot.querySelector('.ai-key-status');
    const key = form.elements.namedItem('api_key').value;
    status.textContent = 'Saving API key…';
    try {
      const result = await this._hass.callApi('POST', 'declan_two/ai-settings', {api_key: key});
      if (result.key_configured !== true) throw new Error('Key not saved');
      form.reset();
      status.textContent = 'OpenAI API key saved. The key will not be displayed again.';
    } catch {
      status.textContent = 'Could not save the OpenAI API key.';
    }
  }

  async loadAISettings() {
    if (!this._hass) return;
    const form = this.shadowRoot.querySelector('.ai-settings-form');
    const status = this.shadowRoot.querySelector('.ai-settings-status');
    status.textContent = 'Loading AI settings…';
    try {
      const response = await this._hass.callApi('GET', 'declan_two/ai-settings');
      const data = response.settings;
      this._aiSettings = data;
      const profile = data.model_config;
      for (const key of ['input_usd_per_million', 'output_usd_per_million', 'reasoning_effort', 'retire_on']) {
        form.elements.namedItem(key).value = profile?.[key] || '';
      }
      form.elements.namedItem('model_status').value = profile?.status || 'active';
      const retired = profile?.status === 'retired' || (profile?.retire_on && profile.retire_on <= new Date().toISOString().slice(0, 10));
      this.shadowRoot.querySelector('.ai-model-notice').textContent = retired
        ? 'This model is retired. AI requests are blocked; choose a replacement or disable AI.'
        : profile?.status === 'deprecated' ? 'This model is deprecated. Review its retirement date and choose a replacement.' : 'Review prices and lifecycle when OpenAI changes the model.';
      for (const [key, value] of Object.entries(data)) {
        const field = form.elements.namedItem(key);
        if (field) {
          if (field.type === 'checkbox') field.checked = value === true;
          else field.value = String(value);
        }
      }
      for (const domain of ['light', 'switch', 'fan', 'cover']) {
        form.elements.namedItem('domain_' + domain).checked = data.allowed_domains.includes(domain);
      }
      status.textContent = response.key_configured ? 'AI settings loaded. OpenAI API key configured.' : 'AI settings loaded. Configure an OpenAI API key before enabling fallback.';
      const monthly = Number(data.monthly_budget_usd);
      const ceiling = Number(data.request_ceiling_usd);
      const reserved = response.month_usage_micro_usd;
      const usage = this.shadowRoot.querySelector('.ai-usage');
      if (Number.isFinite(monthly) && monthly >= 0 && Number.isSafeInteger(reserved) && reserved >= 0) {
        const remaining = Math.max(0, monthly - reserved / 1000000);
        usage.textContent = '$' + remaining.toFixed(2) + ' remaining this month; spend and pending reservations: $' + (reserved / 1000000).toFixed(2) + '.';
        if (Number.isFinite(ceiling) && ceiling > 0 && remaining + 0.0000001 < ceiling) {
          usage.textContent += ' Budget exhausted for another full request reservation. Local commands still work.';
        }
      } else {
        usage.textContent = 'Monthly budget information is unavailable.';
      }
    } catch (error) {
      this._aiSettings = null;
      const detail = error?.message ? ': ' + String(error.message).slice(0, 180) : '';
      status.textContent = 'Could not load AI settings' + detail + '. Changes are not saved.';
    }
  }

  async saveAISettings() {
    const form = this.shadowRoot.querySelector('.ai-settings-form');
    const status = this.shadowRoot.querySelector('.ai-settings-status');
    if (!this._aiSettings) { status.textContent = 'Load settings before saving.'; return; }
    const data = {...this._aiSettings};
    for (const key of ['enabled', 'diagnostics', 'show_proposals']) data[key] = form.elements.namedItem(key).checked;
    for (const key of ['model', 'monthly_budget_usd', 'request_ceiling_usd']) data[key] = form.elements.namedItem(key).value.trim();
    data.max_actions = Number(form.elements.namedItem('max_actions').value);
    data.allowed_domains = ['light', 'switch', 'fan', 'cover'].filter(domain => form.elements.namedItem('domain_' + domain).checked);
    data.model_config = {model: data.model,
      input_usd_per_million: form.elements.namedItem('input_usd_per_million').value.trim(),
      output_usd_per_million: form.elements.namedItem('output_usd_per_million').value.trim(),
      reasoning_effort: form.elements.namedItem('reasoning_effort').value,
      status: form.elements.namedItem('model_status').value,
      retire_on: form.elements.namedItem('retire_on').value};
    if (!data.enabled && !data.model_config.input_usd_per_million && !data.model_config.output_usd_per_million) data.model_config = null;
    status.textContent = 'Saving AI settings…';
    try {
      const result = await this._hass.callApi('POST', 'declan_two/ai-settings', {settings: data});
      this._aiSettings = result.settings;
      const profile = result.settings.model_config;
      const retired = profile?.status === 'retired' || (profile?.retire_on && profile.retire_on <= new Date().toISOString().slice(0, 10));
      this.shadowRoot.querySelector('.ai-model-notice').textContent = retired
        ? 'This model is retired. AI requests are blocked; choose a replacement or disable AI.'
        : profile?.status === 'deprecated' ? 'This model is deprecated. Review its retirement date and choose a replacement.' : 'Review prices and lifecycle when OpenAI changes the model.';
      status.textContent = 'AI settings saved.';
    } catch {
      status.textContent = 'Could not save AI settings. Check model prices, lifecycle, budget and permissions.';
    }
  }

  async loadUnderstanding() {
    if (this._understandingPending || !this._hass || typeof this._hass.callApi !== 'function') return;
    this._understandingPending = true;
    const root = this.shadowRoot;
    const headline = root.querySelector('.understanding-headline');
    const weeksLine = root.querySelector('.understanding-weeks');
    const phrases = root.querySelector('.understanding-phrases');
    const voiceLine = root.querySelector('.understanding-voice-match');
    const conversationLine = root.querySelector('.understanding-conversation');
    const percent = value => Number.isFinite(value) ? Math.round(value * 100) + '%' : 'n/a';
    headline.textContent = 'Loading…';
    try {
      const data = await this._hass.callApi('GET', 'declan_two/history?quality=1');
      if (!data || !Array.isArray(data.weeks) || !data.weeks.length || !data.voice_match) throw new Error('Invalid summary');
      const week = data.weeks[0];
      headline.textContent = week.turns
        ? 'Last 7 days: ' + week.not_understood + ' of ' + week.turns + ' requests not understood (' + percent(week.rate) + ').'
        : 'Last 7 days: no spoken or typed requests saved.';
      const earlier = data.weeks.slice(1).map((item, index) =>
        (index + 1) + ' week' + (index ? 's' : '') + ' before: ' + (item.turns ? percent(item.rate) + ' of ' + item.turns : 'none'));
      weeksLine.textContent = earlier.length ? 'Earlier: ' + earlier.join(' · ') + '. History keeps up to 30 days.' : '';
      phrases.replaceChildren();
      if (data.top_not_understood.length) {
        const label = document.createElement('p');
        label.className = 'muted';
        label.textContent = 'Most-missed phrases this week (use Teach Declan in the conversation list to fix one):';
        const list = document.createElement('ol');
        for (const item of data.top_not_understood) {
          const entry = document.createElement('li');
          entry.textContent = '"' + item.phrase + '" × ' + item.count + (item.learned ? ' (now learned)' : '');
          list.append(entry);
        }
        phrases.append(label, list);
      }
      const match = data.voice_match;
      voiceLine.textContent = match.satellite_requests
        ? 'Voice Match this week: Ground Control knew who was talking in ' + match.recognised + ' of ' + match.satellite_requests + ' satellite requests.'
        : 'Voice Match this week: no satellite requests.';
      conversationLine.textContent = this.conversationSummary(data.conversation);
      if (data.trivia && Number.isFinite(data.trivia.spent_micro_usd)) {
        conversationLine.textContent += ' Facts and jokes this month: $' + (data.trivia.spent_micro_usd / 1e6).toFixed(2) +
          ' of $' + (data.trivia.budget_micro_usd / 1e6).toFixed(2) + '.';
      }
    } catch {
      headline.textContent = 'Could not load the understanding summary.';
      weeksLine.textContent = ''; voiceLine.textContent = ''; conversationLine.textContent = ''; phrases.replaceChildren();
    } finally {
      this._understandingPending = false;
    }
  }

  async loadCommandStyle() {
    if (!this._hass) return;
    const form = this.shadowRoot.querySelector('.command-style-form');
    const status = this.shadowRoot.querySelector('.command-style-status');
    status.textContent = 'Loading command style…';
    try {
      const response = await this._hass.callApi('GET', 'declan_two/command-style');
      form.elements.namedItem('style').value = response.style;
      this._commandStyleLoaded = true;
      status.textContent = response.source === 'saved' ? 'Saved here.' : response.source === 'environment'
        ? 'From declan.env until saved here.' : 'Default.';
    } catch {
      this._commandStyleLoaded = false;
      status.textContent = 'Could not load the command style. Changes are not saved.';
    }
  }

  async loadICloud() {
    const status = this.shadowRoot.querySelector('.icloud-status');
    if (!status) return;
    try {
      this.renderICloud(await this._hass.callApi('GET', 'declan_two/icloud'));
    } catch {
      status.textContent = 'Could not read the iCloud calendar settings. Update Declan and the integration together.';
    }
  }

  renderICloud(info) {
    const form = this.shadowRoot.querySelector('.icloud-form');
    const status = this.shadowRoot.querySelector('.icloud-status');
    const list = this.shadowRoot.querySelector('.icloud-calendars-list');
    if (!form || !info || !Array.isArray(info.calendars)) return;
    form.elements.namedItem('apple_id').value = info.apple_id || '';
    form.elements.namedItem('password').value = '';
    form.elements.namedItem('password').placeholder = info.password_saved ? 'Saved (leave empty to keep it)' : 'xxxx-xxxx-xxxx-xxxx';
    list.replaceChildren(list.querySelector('legend') || document.createElement('legend'));
    list.querySelector('legend').textContent = 'Calendars Declan reads';
    for (const calendar of info.calendars) {
      const label = document.createElement('label');
      label.className = 'household-toggle';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.name = 'icloud_calendar';
      box.value = calendar.id;
      box.checked = calendar.chosen === true;
      label.append(box, ` ${calendar.name} (${calendar.id})`);
      list.append(label);
    }
    list.hidden = !info.calendars.length;
    status.textContent = info.last_error ? `Problem: ${info.last_error}`
      : info.password_saved ? `Signed in${info.last_ok ? `, last read ${new Date(info.last_ok).toLocaleString()}` : ''}.`
      : 'Not signed in.';
  }

  async saveICloud(forget = false) {
    const form = this.shadowRoot.querySelector('.icloud-form');
    const status = this.shadowRoot.querySelector('.icloud-status');
    let save;
    if (forget) {
      if (!confirm('Forget the iCloud sign-in? Declan stops reading these calendars.')) return;
      save = {forget: true};
    } else {
      const appleId = form.elements.namedItem('apple_id').value.trim();
      const password = form.elements.namedItem('password').value.trim();
      if (!/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,24}$/.test(appleId)) { status.textContent = 'Enter the Apple ID email you sign in to iCloud with.'; return; }
      if (password && !/^[A-Za-z]{4}-?[A-Za-z]{4}-?[A-Za-z]{4}-?[A-Za-z]{4}$/.test(password)) { status.textContent = 'That doesn\'t look like an app-specific password (xxxx-xxxx-xxxx-xxxx).'; return; }
      save = {apple_id: appleId};
      if (password) save.password = password;
      const boxes = [...form.querySelectorAll('input[name="icloud_calendar"]')];
      if (boxes.length) save.chosen = boxes.filter(box => box.checked).map(box => box.value);
    }
    status.textContent = forget ? 'Forgetting…' : 'Checking with iCloud…';
    try {
      this.renderICloud(await this._hass.callApi('POST', 'declan_two/icloud', {save}));
      if (!forget) status.textContent = `Saved. ${status.textContent}`;
    } catch (error) {
      const body = error && error.body;
      if (body && body.listing) this.renderICloud(body.listing);
      status.textContent = (body && typeof body.error === 'string') ? body.error : 'Could not save that. Try again.';
    }
  }

  async loadHousehold() {
    if (!this._hass) return;
    const form = this.shadowRoot.querySelector('.household-form');
    const status = this.shadowRoot.querySelector('.household-status');
    status.textContent = 'Loading household settings…';
    try {
      const response = await this._hass.callApi('GET', 'declan_two/household');
      form.elements.namedItem('guest_tone').value = response.settings.guest_tone;
      form.elements.namedItem('shelve_days').value = String(response.settings.shelve_days ?? 3);
      form.elements.namedItem('fresh_lines').checked = response.settings.fresh_lines !== false;
      form.elements.namedItem('christmas').value = response.settings.christmas || 'auto';
      form.elements.namedItem('wifi_name').value = response.settings.wifi_name || '';
      form.elements.namedItem('wifi_password').value = response.settings.wifi_password || '';
      form.elements.namedItem('shopping_list').value = response.settings.shopping_list || '';
      // An older Declan has no guest welcome: hide it and don't send it.
      this._guestWelcome = typeof response.settings.guest_welcome === 'boolean';
      this.shadowRoot.querySelector('.guest-welcome-field').hidden = !this._guestWelcome;
      form.elements.namedItem('guest_welcome').checked = response.settings.guest_welcome === true;
      this.renderQuiet(response.settings);
      // An older Declan doesn't report these yet; only send back the ones it knows.
      this._householdExtras = HOUSEHOLD_EXTRAS.filter(([key]) => typeof response.settings[key] === 'string');
      for (const [key] of HOUSEHOLD_EXTRAS) {
        const input = form.elements.namedItem(key);
        const known = this._householdExtras.some(([name]) => name === key);
        input.disabled = !known;
        // Only a value saved here fills the box; declan.env or the default shows greyed out.
        const saved = known && response.sources[key] === 'saved';
        input.dataset.placeholder ??= input.placeholder;
        input.value = saved ? response.settings[key] : '';
        input.placeholder = known && !saved && response.settings[key]
          ? `${response.settings[key]} (${response.sources[key] === 'environment' ? 'from declan.env' : 'default'})`
          : input.dataset.placeholder;
      }
      this.renderFreshLines(response.generated);
      this.renderWhereabouts(response.whereabouts);
      this.renderPantry(response.pantry);
      this.renderUsuals(response.usuals);
      this.renderThemes(response.themes);
      this.renderQuietNow(response.quiet_now);
      this.renderCalendarMute(response.calendar_mute);
      this.renderHouseInfo(response.house_info);
      this.renderPersonality(response.personality);
      this.renderRenewals(response.renewals);
      this.renderHeating(response.heating);
      this._householdLoaded = true;
      const source = response.sources.guest_tone;
      status.textContent = source === 'saved' ? 'Saved here.' : source === 'environment'
        ? 'From declan.env until saved here.' : 'Default.';
    } catch {
      this._householdLoaded = false;
      status.textContent = 'Could not load household settings. Changes are not saved. Update the Declan integration if this persists.';
    }
  }

  renderQuiet(settings) {
    const form = this.shadowRoot.querySelector('.quiet-form');
    // An older Declan has fixed hours, or no quiet volume at all: show and send only what it knows.
    this._quietKeys = ['quiet_volume', 'quiet_start', 'quiet_end', 'quiet_voice', 'quiet_weekend', 'quiet_weekend_start',
      'quiet_weekend_end', 'quiet_rooms'].filter(key => settings[key] !== undefined);
    this._quietTone = settings.guest_tone;
    this.shadowRoot.querySelector('.quiet-hours').hidden = !this._quietKeys.includes('quiet_volume');
    for (const element of form.querySelectorAll('.quiet-times-field')) element.hidden = !this._quietKeys.includes('quiet_start');
    form.querySelector('.quiet-weekend-field').hidden = !this._quietKeys.includes('quiet_weekend');
    this.renderQuietRooms(settings.quiet_rooms);
    for (const input of form.querySelectorAll('input[name]')) {
      input.disabled = !this._quietKeys.includes(input.name);
      if (input.disabled) continue;
      if (input.type === 'checkbox') { input.checked = settings[input.name] === true; continue; }
      // Someone may have saved a volume like 33 before this was a slider: keep it exact.
      if (input.type === 'range' && Number(settings[input.name]) % 5) input.step = '1';
      input.value = String(settings[input.name]);
    }
    this.showQuietLevels();
  }

  kioskVolumes() {
    // Each Kiosk Satellite's Assistant volume, named by its room.
    const hass = this._hass || {};
    return Object.keys(hass.states || {}).filter(entity => /^number\.[a-z0-9_]{1,100}_assistant_volume$/.test(entity)).map(entity => {
      const entry = hass.entities?.[entity];
      const area = hass.areas?.[entry?.area_id || hass.devices?.[entry?.device_id]?.area_id];
      const name = area?.name || (hass.states[entity].attributes?.friendly_name || entity).replace(/ ?assistant volume$/i, '');
      return {entity, name};
    }).sort((one, two) => one.name.localeCompare(two.name));
  }

  renderQuietRooms(rooms) {
    const box = this.shadowRoot.querySelector('.quiet-rooms');
    const list = this.shadowRoot.querySelector('.quiet-rooms-list');
    list.replaceChildren();
    const kiosks = rooms ? this.kioskVolumes() : [];
    // A kiosk that's missing from Home Assistant just now keeps its saved level.
    for (const entity of Object.keys(rooms || {})) {
      if (!kiosks.some(kiosk => kiosk.entity === entity)) kiosks.push({entity, name: `${entity} (not found)`});
    }
    box.hidden = !kiosks.length;
    for (const kiosk of kiosks) {
      const row = document.createElement('div'); row.className = 'quiet-room'; row.dataset.entity = kiosk.entity;
      const label = document.createElement('label'); label.className = 'household-toggle';
      const own = document.createElement('input'); own.type = 'checkbox'; own.checked = rooms[kiosk.entity] !== undefined;
      label.append(own, ` ${kiosk.name}`);
      const level = document.createElement('span'); level.className = 'personality-row';
      const slider = document.createElement('input'); slider.type = 'range'; slider.min = '0'; slider.max = '100';
      const value = rooms[kiosk.entity] ?? 10;
      slider.step = value % 5 ? '1' : '5'; slider.value = String(value);
      slider.setAttribute('aria-label', `${kiosk.name} volume in quiet hours`);
      level.append(slider, document.createElement('output'));
      row.append(label, level); list.append(row);
    }
  }

  showQuietLevels() {
    const form = this.shadowRoot.querySelector('.quiet-form');
    form.querySelector('.quiet-weekend-times').hidden = !form.elements.namedItem('quiet_weekend').checked
      || !this._quietKeys?.includes('quiet_weekend');
    for (const row of form.querySelectorAll('.quiet-room')) {
      row.querySelector('.personality-row').hidden = !row.querySelector('input[type=checkbox]').checked;
    }
    for (const input of form.querySelectorAll('input[type=range]')) {
      const text = input.name !== 'quiet_voice' && input.value === '0' ? 'Unchanged' : `${input.value}%`;
      input.nextElementSibling.textContent = text;
      input.setAttribute('aria-valuetext', text);
    }
  }

  async saveQuiet() {
    const form = this.shadowRoot.querySelector('.quiet-form');
    const status = this.shadowRoot.querySelector('.quiet-status');
    if (!this._householdLoaded) { status.textContent = 'Load settings before saving.'; return; }
    const settings = {guest_tone: this._quietTone};
    for (const key of this._quietKeys) {
      if (key === 'quiet_rooms') {
        settings[key] = Object.fromEntries([...form.querySelectorAll('.quiet-room')]
          .filter(row => row.querySelector('input[type=checkbox]').checked)
          .map(row => [row.dataset.entity, Number(row.querySelector('input[type=range]').value)]));
        continue;
      }
      const input = form.elements.namedItem(key);
      settings[key] = input.type === 'range' ? Number(input.value) : input.type === 'checkbox' ? input.checked : input.value.slice(0, 5);
    }
    status.textContent = 'Saving…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {settings});
      this.renderQuiet(response.settings);
      const saved = response.settings;
      const hours = (start, end) => start === end ? 'none' : `${start} to ${end}`;
      status.textContent = !saved.quiet_start ? 'Saved.' : `Saved. Quiet hours: ${hours(saved.quiet_start, saved.quiet_end)}`
        + (saved.quiet_weekend ? `; Friday and Saturday nights: ${hours(saved.quiet_weekend_start, saved.quiet_weekend_end)}.` : '.');
    } catch { status.textContent = 'Could not save the quiet hours. Try again.'; }
  }

  shortTime(seconds) {
    const when = new Date(seconds * 1000);
    const time = when.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
    return when.toDateString() === new Date().toDateString() ? time
      : `${time} on ${when.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'})}`;
  }

  renderQuietNow(quiet) {
    const box = this.shadowRoot.querySelector('.quiet-now');
    box.hidden = !quiet;  // an older Declan
    if (!quiet) return;
    const until = quiet.changes_at ? this.shortTime(quiet.changes_at) : '';
    box.querySelector('.quiet-now-status').textContent = quiet.on
      ? `It's quiet time now${until ? `, until ${until}` : ''}.`
      : until ? `Not quiet now. Quiet time starts at ${until}.` : 'Not quiet now, and nothing is coming up.';
    box.querySelector('.quiet-now-on').hidden = quiet.on;
    box.querySelector('.quiet-now-off').hidden = !quiet.on;
    box.querySelector('.quiet-now-normal').hidden = !quiet.changed;
  }

  async changeQuietNow(change) {
    const status = this.shadowRoot.querySelector('.quiet-now-status');
    try {
      this.renderQuietNow((await this._hass.callApi('POST', 'declan_two/household', {quiet_now: change})).quiet_now);
    } catch { status.textContent = 'Could not change quiet time. Try again.'; }
  }

  renderCalendarMute(mute) {
    const box = this.shadowRoot.querySelector('.calendar-mute');
    box.hidden = !mute;  // an older Declan
    if (!mute) return;
    box.querySelector('.calendar-mute-status').textContent = mute.until
      ? `Calendar announcements are muted until ${this.shortTime(mute.until)}.` : 'Calendar announcements are not muted.';
    box.querySelector('.calendar-mute-off').hidden = !mute.until;
  }

  async changeCalendarMute(length) {
    const status = this.shadowRoot.querySelector('.calendar-mute-status');
    try {
      this.renderCalendarMute((await this._hass.callApi('POST', 'declan_two/household', {calendar_mute: length})).calendar_mute);
    } catch { status.textContent = 'Could not change that. Try again.'; }
  }

  async sayGuestWelcome() {
    const status = this.shadowRoot.querySelector('.household-status');
    status.textContent = 'Saying the guest welcome…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {say_guest_welcome: true});
      status.textContent = `Said: ${response.said}`;
    } catch { status.textContent = 'Could not say it. Check that a satellite is online.'; }
  }

  addClipPicker(form, before) {
    // "Choose" beside a clip box: browse Home Assistant's Media instead of pasting a media-source:// ID.
    if (form.querySelector('.clip-picker')) return;
    const input = form.querySelector('input[type=text]');
    const open = document.createElement('button'); open.type = 'button'; open.className = 'clip-choose'; open.textContent = 'Choose';
    open.setAttribute('aria-expanded', 'false');
    const picker = document.createElement('div'); picker.className = 'clip-picker'; picker.hidden = true;
    const status = document.createElement('p'); status.className = 'muted'; status.setAttribute('role', 'status');
    const list = document.createElement('ul');
    const actions = document.createElement('div'); actions.className = 'clip-picker-actions';
    const back = document.createElement('button'); back.type = 'button'; back.textContent = 'Back';
    const close = document.createElement('button'); close.type = 'button'; close.textContent = 'Close';
    actions.append(back, close); picker.append(status, list, actions);
    form.insertBefore(open, before); form.append(picker);
    const trail = [];
    const show = visible => { picker.hidden = !visible; open.setAttribute('aria-expanded', String(visible)); };
    const browse = async folder => {
      list.replaceChildren(); back.hidden = trail.length < 2;
      status.textContent = 'Loading…';
      let children;
      try {
        const found = await this._hass.callWS({type: 'media_source/browse_media', media_content_id: folder.id});
        if (trail[trail.length - 1] !== folder) return;
        children = (found.children || []).filter(child => child.can_expand || /^audio\//.test(child.media_content_type || ''));
      } catch {
        status.textContent = "Could not read Home Assistant's Media. You can still paste the clip's ID.";
        return;
      }
      status.textContent = children.length ? folder.title : `${folder.title}: no sound files here. Upload clips in Home Assistant → Media.`;
      for (const child of children) {
        const item = document.createElement('li');
        const choose = document.createElement('button'); choose.type = 'button';
        choose.textContent = child.can_expand ? `${child.title} ›` : child.title;
        choose.addEventListener('click', () => {
          if (child.can_expand) {
            const next = {id: child.media_content_id, title: child.title};
            trail.push(next); void browse(next);
            return;
          }
          input.value = child.media_content_id; show(false); open.focus();
          this.shadowRoot.querySelector('.themes-status').textContent = `Chose ${child.title}. Press Save to keep it.`;
        });
        item.append(choose); list.append(item);
      }
    };
    open.addEventListener('click', () => {
      if (!picker.hidden) { show(false); return; }
      show(true);
      const root = {id: 'media-source://media_source', title: 'Media'};
      trail.splice(0, trail.length, root); void browse(root);
    });
    back.addEventListener('click', () => { trail.pop(); void browse(trail[trail.length - 1]); });
    close.addEventListener('click', () => { show(false); open.focus(); });
  }

  async saveHousehold() {
    const form = this.shadowRoot.querySelector('.household-form');
    const status = this.shadowRoot.querySelector('.household-status');
    if (!this._householdLoaded) { status.textContent = 'Load settings before saving.'; return; }
    status.textContent = 'Saving…';
    try {
      const days = Number(form.elements.namedItem('shelve_days').value);
      if (!Number.isInteger(days) || days < 0 || days > 30) { status.textContent = 'Rest days must be a whole number from 0 to 30.'; return; }
      const shoppingList = form.elements.namedItem('shopping_list').value.trim().toLowerCase();
      if (shoppingList && !/^todo\.[a-z0-9_]{1,100}$/.test(shoppingList)) { status.textContent = 'The shopping list must be a to-do entity ID like todo.shopping, or empty.'; return; }
      const extras = {};
      for (const [key, tidy, pattern, problem] of this._householdExtras || []) {
        const value = tidy(form.elements.namedItem(key).value);
        if (value && !pattern.test(value)) { status.textContent = problem; return; }
        extras[key] = value;
      }
      const response = await this._hass.callApi('POST', 'declan_two/household', {settings: {
        guest_tone: form.elements.namedItem('guest_tone').value, shelve_days: days,
        fresh_lines: form.elements.namedItem('fresh_lines').checked,
        christmas: form.elements.namedItem('christmas').value,
        wifi_name: form.elements.namedItem('wifi_name').value.trim(),
        wifi_password: form.elements.namedItem('wifi_password').value,
        shopping_list: shoppingList,
        ...(this._guestWelcome ? {guest_welcome: form.elements.namedItem('guest_welcome').checked} : {}), ...extras}});
      await this.loadHousehold();
      form.elements.namedItem('guest_tone').value = response.settings.guest_tone;
      status.textContent = 'Saved. It applies to Declan\'s next reply.';
    } catch {
      status.textContent = 'Could not save household settings.';
    }
  }

  renderPersonality(personality) {
    const status = this.shadowRoot.querySelector('.personality-status');
    this._personalityLoaded = Boolean(personality && personality.settings);
    if (!this._personalityLoaded) {
      status.textContent = 'Could not read the personality sliders. Update the Declan integration if this persists.';
      return;
    }
    this.setPersonality(personality.settings);
    const saved = Object.values(personality.sources || {}).includes('saved');
    status.textContent = saved ? 'Saved here.' : 'Default: Declan as he has always been.';
  }

  setPersonality(settings) {
    const form = this.shadowRoot.querySelector('.personality-form');
    for (const audience of ['household', 'guests']) {
      for (const [trait] of PERSONALITY_TRAITS) {
        const input = form.elements.namedItem(`${audience}.${trait}`);
        const value = settings?.[audience]?.[trait] ?? PERSONALITY_DEFAULTS[trait];
        input.value = String(value);
        const output = input.parentElement.querySelector('output');
        if (output) output.textContent = String(value);
      }
    }
  }

  readPersonality() {
    const form = this.shadowRoot.querySelector('.personality-form');
    const result = {household: {}, guests: {}};
    for (const audience of ['household', 'guests']) {
      for (const [trait] of PERSONALITY_TRAITS) {
        result[audience][trait] = Number(form.elements.namedItem(`${audience}.${trait}`).value);
      }
    }
    return result;
  }

  async savePersonality() {
    const status = this.shadowRoot.querySelector('.personality-status');
    if (!this._personalityLoaded) { status.textContent = 'Load settings before saving.'; return; }
    status.textContent = 'Saving…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {save_personality: this.readPersonality()});
      this.setPersonality(response.personality.settings);
      const forgotten = response.personality.forgotten;
      status.textContent = forgotten === null || forgotten === undefined
        ? 'Saved. Declan couldn\'t clear his old lines this time; they go next time you change the sliders.'
        : forgotten > 0
          ? `Saved. Declan forgot ${forgotten} line${forgotten === 1 ? '' : 's'} he wrote for the old settings. It applies to his next reply.`
          : 'Saved. It applies to Declan\'s next reply.';
      try {
        const fresh = await this._hass.callApi('GET', 'declan_two/household');
        this.renderFreshLines(fresh.generated);
      } catch { /* the list refreshes next time Settings opens */ }
    } catch {
      status.textContent = 'Could not save the personality sliders.';
    }
  }

  renderFreshLines(generated) {
    const list = this.shadowRoot.querySelector('.fresh-lines-list');
    const status = this.shadowRoot.querySelector('.fresh-lines-status');
    list.replaceChildren();
    if (!generated) { status.textContent = 'Could not read the lines Declan wrote.'; return; }
    const spent = '$' + (generated.spent_micro_usd / 1e6).toFixed(2) + ' of $' + (generated.budget_micro_usd / 1e6).toFixed(2);
    status.textContent = generated.lines.length
      ? `${generated.lines.length} lines written. ${spent} spent this month.`
      : `None yet. They appear when a category runs low. ${spent} spent this month.`;
    for (const row of generated.lines.slice(0, 300)) {
      const item = document.createElement('div'); item.className = 'fresh-line';
      const text = document.createElement('span'); text.textContent = row.line;
      const where = document.createElement('small'); where.textContent = row.key.replace(/^(personality|policy|library|roast):/, '').replaceAll(':', ' · ');
      text.append(where);
      const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Delete';
      remove.addEventListener('click', () => { void this.deleteFreshLine(row, item); });
      item.append(text, remove);
      list.append(item);
    }
  }

  renderPantry(rows) {
    const list = this.shadowRoot.querySelector('.pantry-list');
    const status = this.shadowRoot.querySelector('.pantry-status');
    list.replaceChildren();
    if (!Array.isArray(rows)) { status.textContent = 'Could not read the pantry. Update Declan if this persists.'; return; }
    const low = rows.filter((row) => row.count === 0 || row.count < row.minimum).length;
    status.textContent = rows.length ? `${rows.length} things counted${low ? `, ${low} running low` : ''}.` : 'Nothing counted yet.';
    for (const row of rows) {
      const item = document.createElement('div'); item.className = 'fresh-line';
      const text = document.createElement('span');
      const unit = row.unit ? ` ${row.unit}${row.count === 1 ? '' : 's'}` : '';
      text.textContent = `${row.item}: ${row.count}${unit}`;
      const detail = document.createElement('small');
      detail.textContent = (row.minimum ? `Minimum ${row.minimum}. ` : '') + `Updated ${new Date(row.updated_at * 1000).toLocaleString()}`;
      text.append(detail);
      item.append(text);
      list.append(item);
    }
  }

  renderWhereabouts(rows) {
    const list = this.shadowRoot.querySelector('.whereabouts-list');
    const status = this.shadowRoot.querySelector('.whereabouts-status');
    list.replaceChildren();
    if (!Array.isArray(rows)) { status.textContent = 'Could not read where things are.'; return; }
    status.textContent = rows.length ? `${rows.length} things.` : 'Nothing yet.';
    for (const row of rows) {
      const item = document.createElement('div'); item.className = 'fresh-line';
      const text = document.createElement('span'); text.textContent = `${row.item}: ${row.place}`;
      const when = document.createElement('small'); when.textContent = new Date(row.saved_at * 1000).toLocaleString();
      text.append(when);
      const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Forget';
      remove.addEventListener('click', async () => {
        try {
          await this._hass.callApi('POST', 'declan_two/household', {forget_item: row.item});
          item.remove(); status.textContent = `Forgot ${row.item}.`;
        } catch { status.textContent = 'Could not forget that.'; }
      });
      item.append(text, remove);
      list.append(item);
    }
  }

  renderUsuals(rows) {
    const list = this.shadowRoot.querySelector('.usuals-list');
    const status = this.shadowRoot.querySelector('.usuals-status');
    const labels = {any: 'any time', morning: 'morning', afternoon: 'afternoon', evening: 'evening', night: 'night'};
    list.replaceChildren();
    if (!Array.isArray(rows)) { status.textContent = 'Could not read the usuals.'; return; }
    status.textContent = rows.length ? `${rows.length} usual${rows.length === 1 ? '' : 's'}.` : 'None yet.';
    for (const row of rows) {
      const item = document.createElement('div'); item.className = 'fresh-line';
      const text = document.createElement('span');
      const owner = row.person ? `${row.person.charAt(0).toUpperCase()}${row.person.slice(1)}'s ` : '';
      text.textContent = `${owner}${row.room}, ${labels[row.window] || row.window}: ${row.steps.join(', ')}`;
      const edit = document.createElement('button'); edit.type = 'button'; edit.textContent = 'Edit';
      edit.addEventListener('click', () => {
        const form = this.shadowRoot.querySelector('.usual-form');
        form.elements.namedItem('room').value = row.room;
        form.elements.namedItem('window').value = row.window;
        form.elements.namedItem('steps').value = row.steps.join('\n');
        form.elements.namedItem('room').focus();
      });
      const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Forget';
      remove.addEventListener('click', async () => {
        try {
          const target = {room: row.room, window: row.window};
          if (row.person) target.person = row.person;
          await this._hass.callApi('POST', 'declan_two/household', {forget_usual: target});
          item.remove(); status.textContent = `Forgot the usual for the ${row.room}.`;
        } catch { status.textContent = 'Could not forget that usual.'; }
      });
      // A personal usual is set by its owner's voice ("my usual for ..."), so only the household's can be edited here.
      if (row.person) item.append(text, remove); else item.append(text, edit, remove);
      list.append(item);
    }
  }

  renderThemes(themes) {
    const list = this.shadowRoot.querySelector('.themes-list');
    const status = this.shadowRoot.querySelector('.themes-status');
    list.replaceChildren();
    if (!themes || !Array.isArray(themes.people)) { status.textContent = 'Could not read the entrance themes.'; return; }
    this.shadowRoot.querySelector('.theme-satellite-form').elements.namedItem('satellite').value = themes.satellite || '';
    this.shadowRoot.querySelector('.theme-delay-form').elements.namedItem('delay').value =
      Number.isInteger(themes.delay) ? themes.delay : 40;
    const joint = this.shadowRoot.querySelector('.joint-theme-form');
    // An older Declan has no joint theme.
    joint.hidden = this.shadowRoot.querySelector('.joint-theme-help').hidden = !themes.joint;
    if (themes.joint) {
      joint.elements.namedItem('media_id').value = themes.joint.media_id;
      joint.elements.namedItem('enabled').checked = themes.joint.enabled;
    }
    status.textContent = themes.people.length
      ? (themes.satellite ? '' : 'Choose the entrance satellite so themes can play.')
      : 'Nobody yet. People from Home Assistant appear here within a few seconds of Declan starting.';
    for (const row of themes.people) {
      const item = document.createElement('form'); item.className = 'fresh-line theme-row';
      const name = document.createElement('span'); name.textContent = row.name;
      const on = document.createElement('label');
      const box = document.createElement('input'); box.type = 'checkbox'; box.checked = row.enabled;
      on.append(box, ' On');
      // An older Declan doesn't have these two choices.
      const choice = (key, label) => {
        if (typeof row[key] !== 'boolean') return null;
        const wrap = document.createElement('label');
        const input = document.createElement('input'); input.type = 'checkbox'; input.name = key; input.checked = row[key];
        wrap.append(input, ` ${label}`);
        return {wrap, input};
      };
      const together = choice('together', 'Joint theme');
      const guest = choice('guest', 'Also in Guest mode');
      const media = document.createElement('input'); media.type = 'text'; media.maxLength = 300;
      media.value = row.media_id; media.placeholder = 'media-source://media_source/local/themes/clip.mp3';
      media.setAttribute('aria-label', `${row.name}'s theme clip`);
      const save = document.createElement('button'); save.type = 'submit'; save.textContent = 'Save';
      const test = document.createElement('button'); test.type = 'button'; test.textContent = 'Try it';
      item.addEventListener('submit', async (event) => {
        event.preventDefault();
        const theme = {person: row.person, media_id: media.value.trim(), enabled: box.checked};
        if (together) theme.together = together.input.checked;
        if (guest) theme.guest = guest.input.checked;
        try {
          await this._hass.callApi('POST', 'declan_two/household', {save_theme: theme});
          status.textContent = `Saved ${row.name}'s theme.`;
        } catch {
          status.textContent = `Could not save ${row.name}'s theme. Use a media-source:// clip, and add one before switching it on.`;
        }
      });
      test.addEventListener('click', () => { void this.tryTheme(row.person, `${row.name}'s theme`); });
      item.append(name, on);
      for (const extra of [together, guest]) if (extra) item.append(extra.wrap);
      item.append(media, save, test);
      this.addClipPicker(item, test);
      if (row.note && Number.isFinite(row.note_at)) {
        const last = document.createElement('small'); last.className = 'theme-last';
        const when = new Date(row.note_at * 1000).toLocaleString('en-GB', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
        last.textContent = `Last arrival (${when}): ${row.note}`;
        item.append(last);
      }
      list.append(item);
    }
  }

  async tryTheme(target, label) {
    const status = this.shadowRoot.querySelector('.themes-status');
    try {
      await this._hass.callApi('POST', 'declan_two/household', {try_theme: target});
      status.textContent = `Playing ${label}.`;
    } catch { status.textContent = 'Could not play it. Save the clip and the entrance satellite first.'; }
  }

  async saveJointTheme() {
    const form = this.shadowRoot.querySelector('.joint-theme-form');
    const status = this.shadowRoot.querySelector('.themes-status');
    const enabled = form.elements.namedItem('enabled').checked;
    try {
      await this._hass.callApi('POST', 'declan_two/household',
        {save_joint_theme: {media_id: form.elements.namedItem('media_id').value.trim(), enabled}});
      status.textContent = enabled ? 'Saved. The joint theme is on.' : 'Saved. The joint theme is off.';
    } catch { status.textContent = 'Could not save the joint theme. Use a media-source:// clip, and add one before switching it on.'; }
  }

  renderHouseInfo(info) {
    this.renderBriefing(info);
    const form = this.shadowRoot.querySelector('.house-info-form:not(.briefing-form)');
    const status = this.shadowRoot.querySelector('.house-info-status');
    if (!info || !info.settings) { status.textContent = 'Could not read the car settings.'; return; }
    for (const [key, value] of Object.entries(info.settings)) {
      const field = form.elements.namedItem(key);
      if (!field) continue;
      if (field.type === 'checkbox') field.checked = value === true; else field.value = value;
    }
    status.textContent = info.settings.car_battery ? '' : 'No battery sensor yet: Declan can only say whether the car is plugged in and charging.';
  }

  renderRenewals(info) {
    const form = this.shadowRoot.querySelector('.renewals-form');
    const status = this.shadowRoot.querySelector('.renewals-status');
    const list = this.shadowRoot.querySelector('.renewals-list');
    list.replaceChildren();
    if (info === undefined) { status.textContent = 'Update Declan to use domain renewals.'; return; }
    if (!info || !info.settings) { status.textContent = 'Could not read the domain renewal settings.'; return; }
    this._renewals = info;
    form.elements.namedItem('renewals_enabled').checked = info.settings.enabled === true;
    for (const key of ['notify', 'client_id', 'redirect_uri']) form.elements.namedItem(key).value = info.settings[key] || '';
    form.elements.namedItem('ignore').value = (info.settings.ignore || []).join('\n');
    // Secrets never come back: show whether one is saved.
    form.elements.namedItem('twentyi_key').value = '';
    form.elements.namedItem('twentyi_key').placeholder = info.configured.twentyi ? 'Saved (type to replace)' : 'Not set';
    form.elements.namedItem('client_secret').value = '';
    form.elements.namedItem('client_secret').placeholder = info.configured.client_secret ? 'Saved (type to replace)' : 'Not set';
    const notes = [];
    if (!info.settings.notify) notes.push('Set your phone, or there are no reminders.');
    if (!info.configured.twentyi) notes.push('Add the 20i API key.');
    if (info.reconnect) notes.push('QuickBooks needs connecting again: use Connect QuickBooks below.');
    else notes.push(info.configured.quickbooks ? 'QuickBooks connected.' : 'QuickBooks not connected.');
    if (info.error && !info.reconnect) notes.push(`Last check failed: ${info.error}.`);
    if (info.checked_at) notes.push(`Checked ${new Date(info.checked_at * 1000).toLocaleString()}.`);
    if (info.checked_at && !info.renewals.length) notes.push('Nothing due in the next 30 days.');
    status.textContent = notes.join(' ');
    for (const row of info.renewals) {
      const item = document.createElement('div'); item.className = 'fresh-line';
      const text = document.createElement('span');
      const when = row.days === 0 ? 'expires today' : row.days < 0 ? `expired ${-row.days} days ago` : `expires in ${row.days} days`;
      text.textContent = `${row.client || 'Unknown client'}: ${row.domain} ${when} (${row.expiry}). ${row.label}`;
      const detail = document.createElement('small');
      detail.textContent = [row.detail, row.how ? `Client: ${row.how}.` : ''].filter(Boolean).join('. ');
      text.append(detail);
      const select = document.createElement('select');
      select.setAttribute('aria-label', `Client for ${row.domain}`);
      const first = document.createElement('option'); first.value = ''; first.textContent = 'Change client…';
      select.append(first);
      for (const person of info.customers) {
        const option = document.createElement('option'); option.value = person.id; option.textContent = person.name;
        select.append(option);
      }
      if ((info.settings.corrections || {})[row.domain]) {
        const clear = document.createElement('option'); clear.value = 'clear'; clear.textContent = 'Match automatically';
        select.append(clear);
      }
      select.addEventListener('change', async () => {
        const choice = select.value === 'clear' ? '' : select.value;
        if (!select.value) return;
        try {
          const response = await this._hass.callApi('POST', 'declan_two/household',
            {renewals_client: {domain: row.domain, customer_id: choice}});
          this.renderRenewals(response.renewals);
          status.textContent = 'Saved. Used from the next check.';
        } catch { status.textContent = 'Could not change the client.'; }
      });
      item.append(text, select);
      list.append(item);
    }
  }

  async renewalsPost(body, done) {
    const status = this.shadowRoot.querySelector('.renewals-status');
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', body);
      this.renderRenewals(response.renewals);
      if (done) status.textContent = done;
      return response;
    } catch (error) {
      const problem = error && (error.body?.error || error.error);
      status.textContent = problem && problem !== 'Invalid settings' ? problem : 'Could not save that. Check the values and try again.';
      return null;
    }
  }

  async saveRenewals() {
    const form = this.shadowRoot.querySelector('.renewals-form');
    const value = name => form.elements.namedItem(name).value.trim();
    const body = {enabled: form.elements.namedItem('renewals_enabled').checked, notify: value('notify').toLowerCase(),
      client_id: value('client_id'), redirect_uri: value('redirect_uri'),
      ignore: value('ignore').split(/[\s,]+/).map(item => item.toLowerCase()).filter(Boolean)};
    if (value('twentyi_key')) body.twentyi_key = value('twentyi_key');
    if (value('client_secret')) body.client_secret = value('client_secret');
    await this.renewalsPost({save_renewals: body}, 'Saved.');
  }

  async connectQuickBooks() {
    const response = await this.renewalsPost({renewals_connect: true});
    if (response && response.authorize_url) {
      window.open(response.authorize_url, '_blank', 'noopener');
      this.shadowRoot.querySelector('.renewals-status').textContent = 'Sign in to QuickBooks in the new tab, then paste the address you land on below.';
    }
  }

  async finishQuickBooks() {
    const form = this.shadowRoot.querySelector('.renewals-connect-form');
    const address = form.elements.namedItem('callback').value.trim();
    if (!address) { this.shadowRoot.querySelector('.renewals-status').textContent = 'Paste the address first.'; return; }
    if (await this.renewalsPost({renewals_callback: address}, 'QuickBooks connected.')) form.elements.namedItem('callback').value = '';
  }

  // Settings -> Paprika: recipe count, last sync and Sync now (paprika_status / paprika_sync).
  renderPaprika(info, extra) {
    const count = this.shadowRoot.querySelector('.paprika-count');
    const synced = this.shadowRoot.querySelector('.paprika-synced');
    const status = this.shadowRoot.querySelector('.paprika-status');
    const button = this.shadowRoot.querySelector('.paprika-sync');
    if (!count || !synced || !status || !button) return;
    if (!info) {
      count.textContent = '–'; synced.textContent = '–'; button.disabled = false;
      status.textContent = "Can't reach Paprika. Check the Paprika integration is set up in Home Assistant with Recipe search on.";
      return;
    }
    count.textContent = String(info.recipes);
    const dupes = this.shadowRoot.querySelector('.paprika-dupe-count');
    if (dupes) {
      if (typeof info.duplicates !== 'number') dupes.textContent = info.counting ? 'Checking…' : '–';
      else {
        const maybe = info.maybe_duplicates ? ` (+${info.maybe_duplicates} maybe)` : '';
        dupes.textContent = info.duplicates ? `${info.duplicates} ${info.duplicates === 1 ? 'copy' : 'copies'}${maybe}`
          : `None${maybe}`;
      }
    }
    if (info.last_synced) {
      const when = new Date(info.last_synced);
      const minutes = Math.round((Date.now() - when.getTime()) / 60000);
      const ago = minutes < 1 ? 'just now' : minutes < 60 ? `${minutes} min ago`
        : minutes < 1440 ? `${Math.round(minutes / 60)} h ago` : `${Math.round(minutes / 1440)} days ago`;
      synced.textContent = Number.isNaN(when.getTime()) ? info.last_synced
        : `${when.toLocaleString(undefined, {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'})} (${ago})`;
    } else {
      synced.textContent = info.reports_last_synced ? 'Not yet' : 'Update the Paprika integration in HACS to see this';
    }
    button.disabled = info.syncing;
    const notes = [];
    if (info.syncing) notes.push('Syncing…');
    else if (!info.ready) notes.push('Paprika is still reading your recipe book for the first time.');
    if (info.problem) notes.push(info.problem);
    if (extra && !info.syncing && !info.problem) notes.push(extra);
    status.textContent = notes.join(' ');
  }

  async loadPaprika(sync = false) {
    clearTimeout(this._paprikaTimer);
    const status = this.shadowRoot.querySelector('.paprika-status');
    const button = this.shadowRoot.querySelector('.paprika-sync');
    if (sync && button) { button.disabled = true; status.textContent = 'Asking Paprika…'; }
    else if (status && !this._paprikaLoaded) status.textContent = 'Checking Paprika…';
    let response;
    try {
      response = await this._hass.callApi('POST', 'declan_two/household', sync ? {paprika_sync: true} : {paprika_status: true});
    } catch {
      if (status) status.textContent = 'Update the Declan integration to see Paprika here.';
      if (button) button.disabled = false;
      return;
    }
    this._paprikaLoaded = true;
    const info = response && response.paprika;
    this.renderPaprika(info, sync ? 'Up to date.' : '');
    // While a sync runs, check again every few seconds (at most two minutes).
    // ...and the same while the duplicate count is being worked out after a sync.
    if (info && (info.syncing || sync || info.counting)) {
      this._paprikaPolls = sync ? 0 : (this._paprikaPolls || 0) + 1;
      if (this._paprikaPolls < 40) {
        this._paprikaTimer = setTimeout(() => {
          const open = this.shadowRoot.querySelector('.settings-section--paprika');
          if (open && open.open) void this.loadPaprika();
        }, 3000);
      }
    }
  }

  // Settings -> Paprika -> Find duplicates (paprika_duplicates), then bin ticked ones one at a time (paprika_trash).
  renderDuplicates(found) {
    const box = this.shadowRoot.querySelector('.paprika-duplicates');
    const list = this.shadowRoot.querySelector('.paprika-dupes');
    const bin = this.shadowRoot.querySelector('.paprika-bin');
    const status = this.shadowRoot.querySelector('.paprika-dupes-status');
    if (!box || !list || !bin || !status) return;
    box.hidden = false;
    list.replaceChildren();
    const groups = found ? found.groups : [];
    for (const group of groups) {
      const item = document.createElement('li');
      item.className = 'paprika-dupe';
      const why = document.createElement('span');
      why.className = 'paprika-dupe-why';
      why.textContent = group.match === 'name' ? 'Same name' : 'Same ingredients, different names (maybe)';
      item.append(why);
      for (const recipe of group.recipes) {
        const label = document.createElement('label');
        const tick = document.createElement('input');
        tick.type = 'checkbox';
        tick.value = recipe.uid;
        tick.checked = group.match === 'name' && !recipe.keep;
        const name = document.createElement('span');
        name.textContent = `${recipe.favourite ? '♥ ' : ''}${recipe.name}${recipe.keep ? ' (keep)' : ''}`;
        const meta = document.createElement('span');
        meta.className = 'paprika-dupe-meta';
        meta.textContent = [recipe.rating ? '★'.repeat(recipe.rating) : '', recipe.total_time,
          `${recipe.ingredients} ingredients`, recipe.categories.join(', ')].filter(Boolean).join(' · ');
        label.append(tick, name, meta);
        item.append(label);
      }
      list.append(item);
    }
    bin.hidden = !groups.length;
    if (!found) status.textContent = "Can't reach Paprika. Check the Paprika integration is set up in Home Assistant with Recipe search on.";
    else {
      const notes = [groups.length ? `${groups.length} possible duplicate ${groups.length === 1 ? 'group' : 'groups'} in ${found.checked} recipes.`
        : `No duplicates in ${found.checked} recipes.`];
      if (!found.ready) notes.push('Paprika is still reading your recipe book, so some may be missing.');
      else if (!found.complete) notes.push('Only some recipes could be checked: update the Paprika integration in HACS.');
      status.textContent = notes.join(' ');
    }
  }

  async findDuplicates() {
    const button = this.shadowRoot.querySelector('.paprika-find');
    const status = this.shadowRoot.querySelector('.paprika-dupes-status');
    const box = this.shadowRoot.querySelector('.paprika-duplicates');
    if (box) box.hidden = false;
    if (button) button.disabled = true;
    if (status) status.textContent = 'Checking every recipe…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {paprika_duplicates: true});
      this.renderDuplicates(response && response.duplicates);
    } catch {
      if (status) status.textContent = 'Update the Declan integration to find duplicates.';
    }
    if (button) button.disabled = false;
  }

  // One press queues every ticked recipe; Declan bins them in the background at Paprika's pace
  // (it stops taking saves after about five in a row), and this follows along every few seconds.
  async binDuplicates() {
    const ticked = [...this.shadowRoot.querySelectorAll('.paprika-dupes input:checked')].map(box => box.value);
    const status = this.shadowRoot.querySelector('.paprika-dupes-status');
    if (!ticked.length) { if (status) status.textContent = 'Tick the copies to bin first.'; return; }
    if (!window.confirm(`Move ${ticked.length} ${ticked.length === 1 ? 'recipe' : 'recipes'} to Paprika's trash? You can restore them from the trash in the Paprika app.`)) return;
    const bin = this.shadowRoot.querySelector('.paprika-bin');
    if (bin) bin.disabled = true;
    this._binTotal = ticked.length;
    await this.followBins({paprika_bins: ticked.slice(0, 200)});
  }

  async followBins(body = {paprika_bin_status: true}) {
    clearTimeout(this._binTimer);
    const status = this.shadowRoot.querySelector('.paprika-dupes-status');
    const bin = this.shadowRoot.querySelector('.paprika-bin');
    let job;
    try {
      job = (await this._hass.callApi('POST', 'declan_two/household', body) || {}).binning;
    } catch {
      job = null;
    }
    if (!job) {
      if (status) status.textContent = 'Update the Declan integration to bin duplicates.';
      if (bin) bin.disabled = false;
      return;
    }
    for (const uid of job.binned) {
      const box = [...this.shadowRoot.querySelectorAll('.paprika-dupes input')].find(input => input.value === uid);
      const row = box && box.closest('label');
      if (row) row.remove();
    }
    for (const group of [...this.shadowRoot.querySelectorAll('.paprika-dupe')]) {
      if (group.querySelectorAll('input').length < 2) group.remove();
    }
    const done = `Moved ${job.binned.length} to Paprika's trash.`;
    if (job.running) {
      const wait = job.waiting > 5 ? ` Paprika needs a breather, carrying on in ${job.waiting} s.` : '';
      if (status) status.textContent = `${done} ${job.left} to go.${wait} You can leave this page; Declan carries on.`;
      this._binTimer = setTimeout(() => { void this.followBins(); }, 3000);
      return;
    }
    if (bin) { bin.disabled = false; bin.hidden = !this.shadowRoot.querySelector('.paprika-dupe'); }
    const skipped = job.skipped.length ? ` ${job.skipped.length} couldn't be binned and are still flagged above.` : '';
    if (status) status.textContent = `${done}${skipped}${job.problem ? ` ${job.problem}` : ''}`;
    void this.loadPaprika();
  }

  async checkRenewals() {
    const status = this.shadowRoot.querySelector('.renewals-status');
    if (!await this.renewalsPost({renewals_check: true}, 'Checking 20i and QuickBooks…')) return;
    setTimeout(async () => {
      try {
        const fresh = await this._hass.callApi('GET', 'declan_two/household');
        this.renderRenewals(fresh.renewals);
      } catch { status.textContent = 'Checked; reload to see the result.'; }
    }, 12000);
  }

  heatingPeriodRow(period) {
    const row = document.createElement('div'); row.className = 'heating-period';
    const days = document.createElement('div'); days.className = 'heating-days';
    days.setAttribute('role', 'group'); days.setAttribute('aria-label', 'Days');
    ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].forEach((name, index) => {
      const label = document.createElement('label'); label.title = name;
      const box = document.createElement('input'); box.type = 'checkbox'; box.value = String(index);
      box.checked = period.days.includes(index); box.setAttribute('aria-label', name);
      label.append(box, document.createTextNode(name.slice(0, 2)));
      days.append(label);
    });
    const field = (labelText, input, unit = '') => {
      const label = document.createElement('label'); label.className = 'heating-field';
      label.append(document.createTextNode(labelText + ' '), input);
      if (unit) label.append(document.createTextNode(' ' + unit));
      return label;
    };
    const start = document.createElement('input'); start.type = 'time'; start.className = 'heating-start'; start.required = true;
    start.value = period.start;
    const end = document.createElement('input'); end.type = 'time'; end.className = 'heating-end'; end.required = true;
    end.value = period.end;
    const temp = document.createElement('input'); temp.type = 'number'; temp.className = 'heating-temp';
    temp.min = '5'; temp.max = '32'; temp.step = '0.5'; temp.required = true; temp.value = String(period.temperature);
    const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Remove';
    remove.addEventListener('click', () => { row.remove(); });
    row.append(days, field('From', start), field('to', end), field('at', temp, '°C'), remove);
    return row;
  }

  addHeatingPeriod() {
    const list = this.shadowRoot.querySelector('.heating-periods');
    const row = this.heatingPeriodRow({days: [0, 1, 2, 3, 4], start: '06:30', end: '08:30', temperature: 20});
    list.append(row);
    row.querySelector('.heating-start').focus();
  }

  heatingClock(value) {
    if (!value) return '';
    const when = new Date(value);
    if (Number.isNaN(when.getTime())) return '';
    const sameDay = when.toDateString() === new Date().toDateString();
    return when.toLocaleString([], sameDay ? {hour: '2-digit', minute: '2-digit'} : {weekday: 'short', hour: '2-digit', minute: '2-digit'});
  }

  renderHeatingControl(info) {
    const root = this.shadowRoot;
    const status = info.status;
    const deg = value => value === null || value === undefined ? '?' : `${value}°C`;
    const current = root.querySelector('.heating-current');
    const target = root.querySelector('.heating-target');
    const badge = root.querySelector('.heating-badge');
    const mode = root.querySelector('.heating-mode');
    const buttons = ['.heating-down', '.heating-up', '.heating-hold', '.heating-resume', '.heating-boost', '.heating-stop-boost']
      .map(selector => root.querySelector(selector));
    if (!status) {
      current.textContent = '--'; target.textContent = ''; badge.textContent = ''; badge.className = 'heating-badge';
      mode.textContent = 'Could not read the Hive from Home Assistant.';
      for (const button of buttons) button.disabled = true;
      return;
    }
    for (const button of buttons) button.disabled = false;
    current.textContent = status.current === null ? '--' : `${status.current.toFixed(1)}°`;
    target.textContent = status.mode === 'off' ? 'Hive off' : `set to ${deg(status.target)}`;
    const heating = status.action === 'heating';
    badge.textContent = heating ? 'Heating' : (status.action || status.mode || '').replace(/^./, c => c.toUpperCase());
    badge.className = heating ? 'heating-badge on' : 'heating-badge';
    let text;
    if (status.boost) text = `Boost${status.boost_until ? ` until ${this.heatingClock(status.boost_until)}` : ''}.`;
    else if (status.hold) text = `Held at ${deg(status.held)}${status.hold_until ? ` until ${this.heatingClock(status.hold_until)}` : ''}, then back to the schedule.`;
    else if (info.settings.enabled && status.declan_fresh && status.linked !== false) {
      const s = info.schedule;
      text = `On Declan's schedule: ${deg(s.temperature)}${s.until ? ` until ${this.heatingClock(s.until)}, then ${deg(s.next)}` : ''}.`;
    } else text = `On Home Assistant's schedule${status.ha_schedule === null ? '' : `: ${deg(status.ha_schedule)}`}.`;
    mode.textContent = text;
    root.querySelector('.heating-resume').hidden = !status.hold;
    root.querySelector('.heating-boost').hidden = status.boost;
    root.querySelector('.heating-stop-boost').hidden = !status.boost;
    if (this._heatingSet === undefined || !this._heatingTouched) {
      this._heatingSet = status.hold && status.held !== null ? status.held
        : status.requested ?? status.target ?? 20;
    }
    this.showHeatingSet();
  }

  showHeatingSet() {
    this.shadowRoot.querySelector('.heating-set').textContent = `${Number(this._heatingSet).toFixed(1)}°C`;
  }

  nudgeHeating(direction) {
    const status = this._heating && this._heating.status;
    if (!status) return;
    const step = status.requested_step || 0.5;
    const value = Math.round((this._heatingSet + direction * step) * 2) / 2;
    this._heatingSet = Math.min(Math.min(status.requested_max, 32), Math.max(Math.max(status.requested_min, 5), value));
    this._heatingTouched = true;
    this.showHeatingSet();
  }

  async heatingCommand(command) {
    const status = this.shadowRoot.querySelector('.heating-control-status');
    const body = command === 'hold' ? {command, temperature: this._heatingSet} : {command};
    const said = {hold: `Holding at ${Number(this._heatingSet).toFixed(1)}°C.`, resume: 'Back on the schedule.',
      boost: 'Boosting for 30 minutes.', stop_boost: 'Boost stopped.'}[command];
    status.textContent = 'Sending…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {heating_control: body});
      this._heatingTouched = false;
      this.renderHeating(response.heating);
      status.textContent = said;
      // The Hive takes a moment to report back; look again shortly.
      setTimeout(async () => {
        try {
          const fresh = await this._hass.callApi('GET', 'declan_two/household');
          if (fresh && fresh.heating) this.renderHeating(fresh.heating);
        } catch { /* keep what's shown */ }
      }, 5000);
    } catch (error) {
      const problem = error && (error.body?.error || error.error);
      status.textContent = problem && problem !== 'Invalid settings' ? problem : 'Could not send that to Home Assistant.';
    }
  }

  renderHeating(info) {
    const root = this.shadowRoot;
    const form = root.querySelector('.heating-form');
    const mode = root.querySelector('.heating-mode');
    if (info === undefined) { mode.textContent = 'Update Declan to use the heating controller.'; return; }
    if (!info || !info.settings) { mode.textContent = 'Could not read the heating settings.'; return; }
    this._heating = info;
    this.renderHeatingControl(info);
    form.elements.namedItem('heating_enabled').checked = info.settings.enabled === true;
    form.elements.namedItem('between').value = String(info.settings.between);
    root.querySelector('.heating-periods').replaceChildren(...info.settings.periods.map(period => this.heatingPeriodRow(period)));
    const s = info.schedule;
    const deg = value => value === null || value === undefined ? '?' : `${value}°C`;
    const notes = [info.settings.enabled
      ? `Declan's schedule wants ${deg(s.temperature)} now${s.until ? `, until ${this.heatingClock(s.until)}, then ${deg(s.next)}` : ''}.`
      : 'Off: the script follows Home Assistant\'s own schedule.'];
    if (info.error) notes.push(info.error + '.');
    root.querySelector('.heating-schedule-now').textContent = notes.join(' ');
    root.querySelector('.heating-script-yaml').textContent = info.script_change;
    const linked = info.status ? info.status.linked : null;
    root.querySelector('.heating-script-state').textContent = linked === true ? 'Done: the script reads Declan\'s schedule.'
      : linked === false ? 'Not done yet: the script still only reads Home Assistant\'s schedule, so Declan\'s schedule has no effect.'
        : 'Declan couldn\'t check the script (his Home Assistant token may not be an admin one).';
    if (linked === false) root.querySelector('.heating-script').open = true;
  }

  async saveHeating() {
    const form = this.shadowRoot.querySelector('.heating-form');
    const status = this.shadowRoot.querySelector('.heating-status');
    const periods = [];
    for (const row of this.shadowRoot.querySelectorAll('.heating-period')) {
      const days = [...row.querySelectorAll('.heating-days input:checked')].map(box => Number(box.value));
      const start = row.querySelector('.heating-start').value;
      const end = row.querySelector('.heating-end').value;
      const temperature = Number(row.querySelector('.heating-temp').value);
      if (!days.length) { status.textContent = 'Each period needs at least one day.'; return; }
      if (!start || !end || !Number.isFinite(temperature)) { status.textContent = 'Each period needs a start, an end and a temperature.'; return; }
      periods.push({days, start, end, temperature});
    }
    const between = Number(form.elements.namedItem('between').value);
    if (!form.elements.namedItem('between').value || !Number.isFinite(between)) { status.textContent = 'Set the temperature between periods.'; return; }
    const body = {enabled: form.elements.namedItem('heating_enabled').checked, between, periods};
    status.textContent = 'Saving…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {save_heating: body});
      this.renderHeating(response.heating);
      status.textContent = body.enabled ? 'Saved. The script picks it up within a minute.' : 'Saved.';
    } catch (error) {
      const problem = error && (error.body?.error || error.error);
      status.textContent = problem && problem !== 'Invalid settings' ? problem : 'Could not save that. Check the values and try again.';
    }
  }

  renderBriefing(info) {
    const form = this.shadowRoot.querySelector('.briefing-form');
    const status = this.shadowRoot.querySelector('.briefing-status');
    if (!info || !info.settings || typeof info.settings.briefing !== 'string') { status.textContent = 'Could not read the briefing settings.'; return; }
    const items = info.settings.briefing.split(',').map(item => item.trim());
    for (const item of ['weather', 'bins', 'calendar', 'dinner', 'car']) form.elements.namedItem(`briefing_${item}`).checked = items.includes(item);
    form.elements.namedItem('calendars').value = info.settings.calendars || '';
    form.elements.namedItem('bins').value = info.settings.bins || '';
    form.elements.namedItem('briefing_in_good_morning').checked = info.settings.briefing_in_good_morning === true;
    form.elements.namedItem('calendar_announcements').checked = info.settings.calendar_announcements === true;
    form.elements.namedItem('morning_greeting').checked = info.settings.morning_greeting === true;
    form.elements.namedItem('morning_music').value = info.settings.morning_music || '';
    for (const key of ['announce_where_people_are', 'leave_now', 'bin_night']) form.elements.namedItem(key).checked = info.settings[key] === true;
    status.textContent = '';
  }

  async saveBriefing() {
    const form = this.shadowRoot.querySelector('.briefing-form');
    const status = this.shadowRoot.querySelector('.briefing-status');
    const briefing = ['weather', 'calendar', 'dinner', 'car', 'bins'].filter(item => form.elements.namedItem(`briefing_${item}`).checked).join(',');
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {save_house_info: {
        briefing, calendars: form.elements.namedItem('calendars').value.trim(),
        bins: form.elements.namedItem('bins').value.trim(),
        briefing_in_good_morning: form.elements.namedItem('briefing_in_good_morning').checked,
        calendar_announcements: form.elements.namedItem('calendar_announcements').checked,
        morning_greeting: form.elements.namedItem('morning_greeting').checked,
        morning_music: form.elements.namedItem('morning_music').value.trim() || 'something good',
        announce_where_people_are: form.elements.namedItem('announce_where_people_are').checked,
        leave_now: form.elements.namedItem('leave_now').checked,
        bin_night: form.elements.namedItem('bin_night').checked}});
      this.renderHouseInfo(response.house_info);
      status.textContent = 'Saved.';
    } catch {
      status.textContent = 'Could not save that. Calendars must be calendar entities or icloud.name calendars separated by commas; bins a calendar, icloud.name or sensor; morning music up to 60 letters or numbers.';
    }
  }

  async saveHouseInfo() {
    const form = this.shadowRoot.querySelector('.house-info-form:not(.briefing-form)');
    const status = this.shadowRoot.querySelector('.house-info-status');
    const values = {};
    for (const key of ['car_name', 'car_battery', 'car_in_sunrise']) {
      const field = form.elements.namedItem(key);
      if (field) values[key] = field.type === 'checkbox' ? field.checked : field.value.trim();
    }
    if (!values.car_name) values.car_name = 'the car';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/household', {save_house_info: values});
      this.renderHouseInfo(response.house_info);
      status.textContent = 'Saved.';
    } catch {
      status.textContent = 'Could not save that. Use a name of up to 30 letters, and a sensor entity like sensor.car_battery (or leave it empty).';
    }
  }

  async saveThemeDelay() {
    const form = this.shadowRoot.querySelector('.theme-delay-form');
    const status = this.shadowRoot.querySelector('.themes-status');
    const entered = form.elements.namedItem('delay').value.trim();
    const seconds = Number(entered);
    if (!entered || !Number.isInteger(seconds) || seconds < 0 || seconds > 120) { status.textContent = 'Use a whole number of seconds from 0 to 120.'; return; }
    try {
      await this._hass.callApi('POST', 'declan_two/household', {theme_delay: seconds});
      status.textContent = seconds ? `Themes will play ${seconds} seconds after someone gets home.` : 'Themes will play as soon as someone gets home.';
    } catch { status.textContent = 'Could not save the wait. Update Declan and the Declan integration, then restart Home Assistant.'; }
  }

  async saveThemeSatellite() {
    const form = this.shadowRoot.querySelector('.theme-satellite-form');
    const status = this.shadowRoot.querySelector('.themes-status');
    const satellite = form.elements.namedItem('satellite').value.trim();
    try {
      await this._hass.callApi('POST', 'declan_two/household', {theme_satellite: satellite});
      status.textContent = satellite ? `Themes will play on ${satellite}.` : 'Entrance themes are off.';
    } catch { status.textContent = 'Could not save that. Use an assist_satellite entity, like assist_satellite.hallway.'; }
  }

  async saveUsual() {
    const form = this.shadowRoot.querySelector('.usual-form');
    const status = this.shadowRoot.querySelector('.usuals-status');
    const room = form.elements.namedItem('room').value.trim().toLowerCase();
    const when = form.elements.namedItem('window').value;
    const steps = form.elements.namedItem('steps').value.split('\n').map((step) => step.trim()).filter(Boolean);
    if (!room || !steps.length) { status.textContent = 'Enter a room and at least one step.'; return; }
    if (steps.length > 5 || steps.some((step) => step.length > 80)) {
      status.textContent = 'Up to 5 steps, each under 80 characters.'; return;
    }
    try {
      await this._hass.callApi('POST', 'declan_two/household', {save_usual: {room, window: when, steps}});
      form.reset();
      const response = await this._hass.callApi('GET', 'declan_two/household');
      this.renderUsuals(response.usuals);
      status.textContent = `Saved the usual for the ${room}.`;
    } catch {
      status.textContent = 'Could not save that usual. Check each step is short and the room name is simple.';
    }
  }

  async deleteFreshLine(row, item) {
    const status = this.shadowRoot.querySelector('.fresh-lines-status');
    try {
      await this._hass.callApi('POST', 'declan_two/household', {delete_line: {key: row.key, line: row.line}});
      item.remove();
      status.textContent = 'Deleted. Declan won\'t use it again.';
    } catch {
      status.textContent = 'Could not delete that line.';
    }
  }

  async saveCommandStyle() {
    const form = this.shadowRoot.querySelector('.command-style-form');
    const status = this.shadowRoot.querySelector('.command-style-status');
    if (!this._commandStyleLoaded) { status.textContent = 'Load settings before saving.'; return; }
    status.textContent = 'Saving…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/command-style', {settings: {style: form.elements.namedItem('style').value}});
      form.elements.namedItem('style').value = response.style;
      status.textContent = 'Saved. It applies to the next voice command.';
    } catch {
      status.textContent = 'Could not save the command style.';
    }
  }

  conversationSummary(conversation) {
    if (!conversation || !conversation.turns) return 'Conversation this week: not used.';
    const cost = '$' + ((conversation.spent_micro_usd || 0) / 1e6).toFixed(2);
    const time = Number.isFinite(conversation.median_ms) ? (conversation.median_ms / 1000).toFixed(1) + ' s' : 'n/a';
    return 'Conversation this week: ' + conversation.turns + ' requests (' + conversation.act + ' acted, ' +
      conversation.ask + ' asked, ' + conversation.answer + ' answered, ' + conversation.failed + ' failed; ' +
      conversation.general_questions + ' general questions). Cost ' + cost + '. Typical AI reply time ' + time + '.';
  }

  chatSettingsSummary(response) {
    const spent = Number.isInteger(response.month_spent_micro_usd) ? '$' + (response.month_spent_micro_usd / 1e6).toFixed(2) : 'unknown';
    return (response.settings.enabled ? 'On' : 'Off') + '. Conversation spend this month: ' + spent + ' of $' + response.settings.monthly_budget_usd + '.';
  }

  async loadChatSettings() {
    if (!this._hass) return;
    const form = this.shadowRoot.querySelector('.chat-settings-form');
    const status = this.shadowRoot.querySelector('.chat-settings-status');
    status.textContent = 'Loading conversation settings…';
    try {
      const response = await this._hass.callApi('GET', 'declan_two/chat-settings');
      form.elements.namedItem('chat_enabled').checked = response.settings.enabled === true;
      form.elements.namedItem('chat_budget').value = response.settings.monthly_budget_usd;
      this._chatSettingsLoaded = true;
      status.textContent = this.chatSettingsSummary(response);
    } catch {
      this._chatSettingsLoaded = false;
      status.textContent = 'Could not load conversation settings. Changes are not saved.';
    }
  }

  async saveChatSettings() {
    const form = this.shadowRoot.querySelector('.chat-settings-form');
    const status = this.shadowRoot.querySelector('.chat-settings-status');
    if (!this._chatSettingsLoaded) { status.textContent = 'Load settings before saving.'; return; }
    const budget = form.elements.namedItem('chat_budget').value.trim();
    if (!/^(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?$/.test(budget)) { status.textContent = 'Enter a USD amount such as 1.00.'; return; }
    status.textContent = 'Saving…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/chat-settings',
        {settings: {enabled: form.elements.namedItem('chat_enabled').checked, monthly_budget_usd: budget}});
      status.textContent = 'Saved. ' + this.chatSettingsSummary(response);
    } catch {
      status.textContent = 'Could not save conversation settings.';
    }
  }

  musicSettingsSummary(response) {
    const describe = source => source === 'saved' ? 'saved here' : source === 'environment' ? 'from declan.env until saved here' : 'default';
    const volume = response.start_volume
      ? ' Start volume: ' + (response.start_volume.percent === 0 ? 'off' : response.start_volume.percent + '%') + ' (' + describe(response.start_volume.source) + ').'
      : ' Start volume: update the Declan server to change it here.';
    return 'Reply first: ' + describe(response.sources.reply_first) + '. Music Assistant search: ' + describe(response.sources.music_assistant_search) + '.' + volume;
  }

  showMusicStartVolume(form, response) {
    // An older Declan server has no start volume: keep the field disabled and
    // send nothing for it, so saving the switches still works.
    const input = form.elements.namedItem('start_volume');
    const known = response.start_volume && Number.isInteger(response.start_volume.percent);
    input.disabled = !known;
    input.value = known ? String(response.start_volume.percent) : '';
  }

  async loadMusicSettings() {
    if (!this._hass) return;
    const form = this.shadowRoot.querySelector('.music-settings-form');
    const status = this.shadowRoot.querySelector('.music-settings-status');
    status.textContent = 'Loading music settings…';
    try {
      const response = await this._hass.callApi('GET', 'declan_two/music-settings');
      for (const key of ['reply_first', 'music_assistant_search']) form.elements.namedItem(key).checked = response.settings[key] === true;
      this.showMusicStartVolume(form, response);
      this.renderBlockedArtists(response.blocked_artists);
      this._musicSettingsLoaded = true;
      status.textContent = this.musicSettingsSummary(response);
    } catch (error) {
      this._musicSettingsLoaded = false;
      const detail = error?.message ? ': ' + String(error.message).slice(0, 180) : '';
      status.textContent = 'Could not load music settings' + detail + '. Changes are not saved.';
    }
  }

  renderBlockedArtists(artists) {
    const list = this.shadowRoot.querySelector('.blocked-artists-list');
    list.replaceChildren();
    if (!Array.isArray(artists)) return;
    if (!artists.length) { const none = document.createElement('p'); none.className = 'muted'; none.textContent = 'None.'; list.append(none); return; }
    for (const name of artists) {
      const item = document.createElement('div'); item.className = 'fresh-line';
      const text = document.createElement('span'); text.textContent = name;
      const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Unblock';
      remove.addEventListener('click', async () => {
        try { await this._hass.callApi('POST', 'declan_two/music-settings', {unblock_artist: name}); item.remove(); }
        catch { remove.textContent = 'Could not unblock'; }
      });
      item.append(text, remove); list.append(item);
    }
  }

  async saveMusicSettings() {
    const form = this.shadowRoot.querySelector('.music-settings-form');
    const status = this.shadowRoot.querySelector('.music-settings-status');
    if (!this._musicSettingsLoaded) { status.textContent = 'Load settings before saving.'; return; }
    const settings = {
      reply_first: form.elements.namedItem('reply_first').checked,
      music_assistant_search: form.elements.namedItem('music_assistant_search').checked,
    };
    const body = {settings};
    const volumeInput = form.elements.namedItem('start_volume');
    if (!volumeInput.disabled) {
      const percent = Number(volumeInput.value);
      if (volumeInput.value.trim() === '' || !Number.isInteger(percent) || percent < 0 || percent > 100) {
        status.textContent = 'Start volume must be a whole number from 0 to 100.';
        return;
      }
      body.start_volume = percent;
    }
    status.textContent = 'Saving music settings…';
    try {
      const response = await this._hass.callApi('POST', 'declan_two/music-settings', body);
      status.textContent = 'Music settings saved. They apply to the next request.';
      for (const key of ['reply_first', 'music_assistant_search']) form.elements.namedItem(key).checked = response.settings[key] === true;
      this.showMusicStartVolume(form, response);
    } catch {
      status.textContent = 'Could not save music settings.';
    }
  }

  async loadSettingsStatus() {
    const status = this.shadowRoot.querySelector('.spotify-status');
    if (!this._hass) return;
    status.textContent = 'Checking saved Spotify configuration…';
    try {
      const result = await this._hass.callApi('GET', 'declan_two/settings-status');
      status.textContent = result.spotify_configured
        ? 'Spotify is configured (' + result.spotify_source + '). Existing credentials have not been changed.'
        : 'Spotify credentials are not configured on the backend.';
    } catch {
      status.textContent = 'Could not check Spotify status. Existing credentials have not been changed.';
    }
  }

  cancelMicrophone() {
    this._voiceEpoch = (this._voiceEpoch || 0) + 1;
    this._micFollowUp = false;
    if (this._followUpSpeech && window.speechSynthesis) window.speechSynthesis.cancel();
    this._followUpSpeech = false;
    if (this._micTimer) clearTimeout(this._micTimer);
    this._micTimer = null;
    if (this._micProcessor) this._micProcessor.disconnect();
    if (this._micSource) this._micSource.disconnect();
    if (this._micStream) this._micStream.getTracks().forEach(track => track.stop());
    if (this._micContext) void this._micContext.close();
    this._micProcessor = this._micSource = this._micStream = this._micContext = null;
    this.shadowRoot.querySelector('.mic-start').disabled = false;
    this.shadowRoot.querySelector('.mic-stop').disabled = true;
  }

  async startMicrophone({followUp = false} = {}) {
    if (this._micStream) return;
    const status = this.shadowRoot.querySelector('.mic-status');
    if (!navigator.mediaDevices?.getUserMedia) {
      // iOS HA companion WebViews and insecure HTTP origins may not expose
      // getUserMedia at all. This is not a Declan STT or API failure.
      const insecure = window.isSecureContext === false;
      status.textContent = insecure
        ? 'Microphone blocked: this Home Assistant connection is not a secure context. Open Home Assistant over HTTPS in Safari, then try Speak to Declan.'
        : 'This Home Assistant app/browser view does not provide microphone recording. Open the same Home Assistant URL in Safari over HTTPS to use Speak to Declan. You can still type requests here.';
      return;
    }
    const epoch = this._voiceEpoch || 0;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, echoCancellation: true}, video: false});
      if ((this._voiceEpoch || 0) !== epoch || !this.isConnected) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      this._micFollowUp = followUp;
      this._micHeardSpeech = false;
      let lastSpeech = performance.now();
      const context = new (window.AudioContext || window.webkitAudioContext)();
      this._micStream = stream;
      this._micContext = context;
      await context.resume();
      if ((this._voiceEpoch || 0) !== epoch) return;
      const source = context.createMediaStreamSource(stream);
      const processor = context.createScriptProcessor(4096, 1, 1);
      const samples = [];
      processor.onaudioprocess = event => {
        if (!this._micStream) return;
        const input = event.inputBuffer.getChannelData(0);
        samples.push(new Float32Array(input));
        if (followUp) {
          const rms = Math.sqrt(input.reduce((sum, value) => sum + value * value, 0) / input.length);
          if (rms > 0.012) { this._micHeardSpeech = true; lastSpeech = performance.now(); }
          else if (this._micHeardSpeech && performance.now() - lastSpeech > 900) void this.stopMicrophone();
        }
      };
      source.connect(processor);
      processor.connect(context.destination);
      this._micStream = stream;
      this._micContext = context;
      this._micSource = source;
      this._micProcessor = processor;
      this._micSamples = samples;
      this._micTimer = setTimeout(() => {
        if (followUp && !this._micHeardSpeech) {
          this.cancelMicrophone();
          status.textContent = 'Stopped listening. No response received.';
        } else void this.stopMicrophone();
      }, followUp ? 10000 : 20000);
      this.shadowRoot.querySelector('.mic-start').disabled = true;
      this.shadowRoot.querySelector('.mic-stop').disabled = false;
      this.shadowRoot.querySelector('.mic-stop').textContent = followUp ? 'Stop listening' : 'Stop and transcribe';
      status.textContent = followUp ? 'Listening for your rephrasing. Say cancel or stop to finish.' : 'Recording. Tap Stop and transcribe when finished.';
    } catch {
      this.cancelMicrophone();
      status.textContent = 'Microphone permission denied or recording unavailable.';
    }
  }

  async stopMicrophone() {
    if (!this._micStream) return;
    const status = this.shadowRoot.querySelector('.mic-status');
    const followUp = this._micFollowUp;
    const rate = this._micContext.sampleRate;
    const chunks = this._micSamples;
    this.cancelMicrophone();
    const transcriptionEpoch = this._voiceEpoch;
    status.textContent = 'Transcribing…';
    const count = chunks.reduce((n, chunk) => n + chunk.length, 0);
    if (!count) { status.textContent = 'No audio captured.'; return; }
    const merged = new Float32Array(count);
    let offset = 0;
    for (const chunk of chunks) { merged.set(chunk, offset); offset += chunk.length; }
    const size = Math.min(320000, Math.floor(merged.length * 16000 / rate));
    const pcm = new Int16Array(size);
    for (let i = 0; i < size; i++) {
      const sample = Math.max(-1, Math.min(1, merged[Math.min(merged.length - 1, Math.floor(i * rate / 16000))]));
      pcm[i] = sample < 0 ? sample * 32768 : sample * 32767;
    }
    try {
      const bytes = new Uint8Array(pcm.buffer);
      let binary = '';
      for (let i = 0; i < bytes.length; i += 8192) {
        binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      }
      const result = await this._hass.callApi('POST', 'declan_two/microphone', {audio: btoa(binary)});
      if (followUp && (this._voiceEpoch !== transcriptionEpoch || !this.isConnected)) return;
      if (typeof result.text !== 'string' || !result.text.trim()) throw new Error('No speech recognized');
      this.shadowRoot.querySelector('#native-chat-input').value = result.text.trim();
      this._voiceTranscript = result.text.trim();
      status.textContent = 'Transcribed. Review the text and press Send.';
      if (followUp) await this.sendChat();
    } catch {
      status.textContent = 'Could not transcribe audio. Check microphone permissions and the Declan backend.';
    }
  }

  async sendChat() {
    if (this._chatPending || !this._hass || typeof this._hass.callApi !== 'function') return;
    const input = this.shadowRoot.querySelector('#native-chat-input');
    const status = this.shadowRoot.querySelector('.chat-status');
    const send = this.shadowRoot.querySelector('.chat-send');
    const message = input.value.trim();
    if (!message || message.length > 1000) return;
    const requestEpoch = this._voiceEpoch || 0;
    this._chatPending = true;
    send.disabled = true;
    status.textContent = 'Waiting for Declan…';
    try {
      const voice = this._voiceTranscript === message;
      const result = await this._hass.callApi('POST', 'declan_two/chat', {
        message, source:voice ? 'voice' : 'keyboard', session_id: this._chatSession || null
      });
      if (!result || typeof result.reply !== 'string') throw new Error('Invalid reply');
      if (typeof result.session_id === 'string') this._chatSession = result.session_id;
      const article = document.createElement('article');
      article.className = 'turn';
      const question = document.createElement('p');
      question.textContent = message;
      const reply = document.createElement('p');
      reply.className = 'reply';
      reply.textContent = result.reply || '(No spoken reply)';
      article.append(question, reply);
      if (result.outcome === 'preview' && typeof window.speechSynthesis !== 'undefined') {
        const spoken = result.reply.includes('Simulated spoken response:')
          ? result.reply.split('Simulated spoken response:')[1].replace(/Nothing has been run\\.?$/, '').trim()
          : result.reply;
        const play = document.createElement('button');
        play.type = 'button';
        play.textContent = 'Play preview response';
        play.addEventListener('click', () => {
          window.speechSynthesis.cancel();
          window.speechSynthesis.speak(new SpeechSynthesisUtterance(spoken));
        });
        article.append(play);
      }
      this.shadowRoot.querySelector('.chat-replies').prepend(article);
      input.value = '';
      status.textContent = 'Reply received.';
      this._voiceTranscript = null;
      if (voice && result.continue_conversation === true && (this._voiceEpoch || 0) === requestEpoch) {
        const epoch = this._voiceEpoch || 0;
        const listen = () => {
          this._followUpSpeech = false;
          if ((this._voiceEpoch || 0) === epoch && this.isConnected) void this.startMicrophone({followUp:true});
        };
        if (window.speechSynthesis && typeof SpeechSynthesisUtterance !== 'undefined') {
          const prompt = new SpeechSynthesisUtterance(result.reply);
          prompt.onend = listen;
          prompt.onerror = () => { this._followUpSpeech = false; };
          this._followUpSpeech = true;
          window.speechSynthesis.speak(prompt);
        } else listen();
      }
    } catch {
      status.textContent = 'Unable to send message. Check the Declan connection and try again.';
    } finally {
      this._chatPending = false;
      send.disabled = false;
    }
  }

  async loadTimeline() {
    if (!this._hass || this._timelinePending) return;
    this._timelinePending = true;
    const status = this.shadowRoot.querySelector('.timeline-status');
    status.textContent = 'Loading the last 7 days…';
    try {
      const cutoff = Date.now() - 7 * 24 * 60 * 60 * 1000;
      const rows = [];
      let before = null;
      do {
        const history = await this._hass.callApi('GET', 'declan_two/history' + (before ? '?before=' + before : ''));
        for (const turn of history.turns || []) {
          if (Date.parse(turn.created_at) < cutoff) continue;
          rows.push(turn);
        }
        before = history.next;
        if (!history.turns?.length || Date.parse(history.turns.at(-1).created_at) < cutoff) break;
      } while (before);
      this._timelineRows = rows.sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
      this._timelineLoaded = true;
      this.renderTimeline();
      status.textContent = rows.length + ' interactions from the last 7 days';
    } catch {
      status.textContent = 'Could not load History. Check the Declan connection and HA permissions.';
    } finally {
      this._timelinePending = false;
    }
  }

  renderTimeline() {
    const list = this.shadowRoot.querySelector('.timeline-list');
    list.replaceChildren();
    const rows = this._timelineRows || [];
    const subsection = (parent, title, open = false) => {
      const details = document.createElement('details');
      details.className = 'timeline-subsection';
      details.open = open;
      const summary = document.createElement('summary');
      summary.textContent = title;
      details.append(summary);
      parent.append(details);
      return details;
    };
    for (const item of rows) {
      const entry = document.createElement('details');
      entry.className = 'timeline-entry';
      const summary = document.createElement('summary');
      // Who spoke, when Ground Control Voice Match recognised them.
      summary.textContent = (item.message || '(No transcript)') + (item.speaker ? ' · ' + item.speaker : '');
      entry.append(summary);
      const card = document.createElement('article');
      card.className = 'timeline-row timeline-row--confirmed';
      const heading = document.createElement('div');
      heading.className = 'timeline-heading';
      const recorded = document.createElement('span');
      recorded.className = 'muted';
      recorded.textContent = new Date(item.created_at).toLocaleString() + (item.speaker ? ' · ' + item.speaker : '');
      heading.append(recorded);
      card.append(heading);
      const turnId = item.id;
      const verified = Number.isSafeInteger(turnId) && turnId > 0 && !!item.message;
      const training = subsection(card, 'Teach Declan');
      const trainStatus = document.createElement('p');
      trainStatus.className = 'muted';
      trainStatus.textContent = verified
        ? 'Enter a command Declan understands. Saving teaches this phrase without running the command.'
        : 'This request has no saved phrase to teach.';
      const target = document.createElement('input');
      target.type = 'text';
      target.maxLength = 120;
      target.placeholder = 'The command you meant';
      target.setAttribute('aria-label', 'Correct command for Declan');
      target.disabled = !verified;
      const train = document.createElement('button');
      train.type = 'button';
      train.textContent = 'Save training';
      train.disabled = !verified;
      train.addEventListener('click', async () => {
        const corrected = target.value.trim();
        if (!verified || !corrected || corrected.length > 120) {
          trainStatus.textContent = 'Enter the intended command (up to 120 characters).';
          return;
        }
        train.disabled = true;
        try {
          const result = await this._hass.callApi('POST', 'declan_two/management/intents', {turn_id:turnId, target:corrected});
          if (result?.saved !== true) throw new Error('Not saved');
          trainStatus.textContent = 'Command learned. Future requests will use your correction.';
        } catch {
          trainStatus.textContent = 'Training was not confirmed. Refresh before retrying.';
        }
        train.disabled = false;
      });
      const form = document.createElement('div');
      form.className = 'training-form';
      const label = document.createElement('label');
      label.textContent = 'The command you meant';
      label.append(target);
      form.append(label, train);
      const phrase = document.createElement('p');
      phrase.className = 'muted';
      phrase.textContent = 'Training phrase: ' + (item.message || '(No transcript)');
      training.append(phrase, trainStatus, form);
      const response = subsection(card, "Declan's response", true);
      const reply = document.createElement('p');
      reply.textContent = item.reply || 'No response was saved.';
      response.append(reply);
      entry.append(card);
      list.append(entry);
    }
    if (!rows.length) {
      const empty = document.createElement('p');
      empty.className = 'muted';
      empty.textContent = 'Nothing from the last 7 days.';
      list.append(empty);
    }
  }

  async loadLearnedIntents() {
    const status = this.shadowRoot.querySelector('.intents-status');
    const list = this.shadowRoot.querySelector('.intents-list');
    status.textContent = 'Loading learned commands…';
    try {
      const data = await this._hass.callApi('GET', 'declan_two/management/intents');
      if (!data?.intents || typeof data.intents !== 'object') throw new Error('Invalid list');
      const details = data.details && typeof data.details === 'object' ? data.details : {};
      const sources = {history:'taught from History', recording:'taught from a recording', retry:'learned from a successful retry',
                       edited:'edited here', imported:'imported from a settings file',
                       conversation:'learned from a conversation'};
      list.replaceChildren();
      for (const [phrase, target] of Object.entries(data.intents).sort(([a], [b]) => a.localeCompare(b))) {
        const row = document.createElement('div');
        row.className = 'intent-row';
        row.dataset.search = (phrase + ' ' + target).toLocaleLowerCase();
        const name = document.createElement('strong');
        name.textContent = phrase;
        const provenance = document.createElement('p');
        provenance.className = 'intent-provenance muted';
        const info = details[phrase] || {};
        const when = typeof info.trained_at === 'string' ? new Date(info.trained_at) : null;
        provenance.textContent = when && !Number.isNaN(when.getTime())
          ? 'Last trained ' + when.toLocaleString() + (sources[info.source] ? ', ' + sources[info.source] : '') + '.'
          : 'Learned before training dates were recorded.';
        const field = document.createElement('input');
        field.type = 'text';
        field.maxLength = 120;
        field.value = target;
        field.setAttribute('aria-label', 'Command for ' + phrase);
        const save = document.createElement('button');
        save.type = 'button';
        save.textContent = 'Save change';
        save.addEventListener('click', async () => {
          const next = field.value.trim();
          if (!next || next === target) return;
          await this.changeLearnedIntent({phrase, target:next, previous:target});
        });
        const forget = document.createElement('button');
        forget.type = 'button';
        forget.textContent = 'Forget';
        forget.addEventListener('click', async () => {
          if (!window.confirm('Forget the learned command for "' + phrase + '"?')) return;
          await this.changeLearnedIntent({forget:phrase, previous:target});
        });
        row.append(name, provenance, field, save, forget);
        list.append(row);
      }
      this._intentsLoaded = true;
      this.filterLearnedIntents();
    } catch {
      status.textContent = 'Unable to load learned commands.';
    }
  }

  filterLearnedIntents() {
    const list = this.shadowRoot.querySelector('.intents-list');
    const status = this.shadowRoot.querySelector('.intents-status');
    if (!this._intentsLoaded) return;
    const query = this.shadowRoot.querySelector('.intents-filter').value.trim().toLocaleLowerCase();
    let shown = 0;
    for (const row of list.children) {
      row.hidden = Boolean(query) && !row.dataset.search.includes(query);
      if (!row.hidden) shown += 1;
    }
    const total = list.children.length;
    status.textContent = !total ? 'No learned commands yet.'
      : query ? 'Showing ' + shown + ' of ' + total + ' learned commands.' : total + ' learned commands.';
  }

  async changeLearnedIntent(body) {
    const status = this.shadowRoot.querySelector('.intents-status');
    try {
      const result = await this._hass.callApi('POST', 'declan_two/management/intents', body);
      if (result.saved !== true) throw new Error('Not saved');
      await this.loadLearnedIntents();
      status.textContent = 'Command updated. ' + status.textContent;
    } catch {
      status.textContent = 'Change rejected. Refresh the list and try again.';
    }
  }

  async loadHistory(before = null) {
    if (this._historyPending || !this._hass || typeof this._hass.callApi !== 'function') return;
    this._historyPending = true;
    const status = this.shadowRoot.querySelector('.history-status');
    const list = this.shadowRoot.querySelector('.history-list');
    const more = this.shadowRoot.querySelector('.history-more');
    status.textContent = 'Loading conversations…';
    try {
      const path = 'declan_two/history' + (before ? '?before=' + encodeURIComponent(before) : '');
      const result = await this._hass.callApi('GET', path);
      if (!result || !Array.isArray(result.turns)) throw new Error('Invalid history response');
      let showProposals = false;
      try {
        const ai = await this._hass.callApi('GET', 'declan_two/ai-settings');
        showProposals = ai?.settings?.show_proposals === true;
      } catch { /* Keep history available when AI settings are offline. */ }
      if (!before) list.replaceChildren();
      for (const turn of result.turns) {
        const article = document.createElement('article');
        article.className = 'turn';
        const message = document.createElement('p');
        message.textContent = turn.message || '';
        const reply = document.createElement('p');
        reply.className = 'reply';
        reply.textContent = turn.reply || '';
        article.append(message, reply);
        if (showProposals && Array.isArray(turn.action_results) && turn.action_results.some(step => step.ai_generated === true)) {
          const details = document.createElement('details');
          const summary = document.createElement('summary');
          summary.textContent = 'AI action proposals and verified outcomes';
          details.append(summary);
          for (const step of turn.action_results.filter(step => step.ai_generated === true)) {
            const line = document.createElement('p');
            line.textContent = [step.entity_id, step.action, step.status, step.detail].filter(Boolean).join(' · ');
            details.append(line);
          }
          article.append(details);
        }
        if (turn.teachable && Number.isSafeInteger(turn.id) && turn.id > 0) {
          const teach = document.createElement('button');
          teach.type = 'button';
          teach.textContent = 'Teach Declan';
          teach.addEventListener('click', async () => {
            const target = window.prompt('What command should Declan use for this phrase?');
            if (!target || !target.trim() || target.length > 120) return;
            await this.changeLearnedIntent({turn_id:turn.id, target:target.trim()});
          });
          article.append(teach);
        }
        list.append(article);
      }
      this._historyLoaded = true;
      this._historyCursor = Number.isSafeInteger(result.next) && result.next > 0 ? result.next : null;
      more.hidden = !this._historyCursor;
      status.textContent = list.children.length
        ? 'Conversation history (read-only)' : 'No conversations found.';
    } catch {
      status.textContent = 'Unable to load conversation history. Check your HA admin permissions and Declan connection.';
    } finally {
      this._historyPending = false;
    }
  }

  async refresh() {
    if (this._pending) return;
    const state = this.shadowRoot.querySelector('.state');
    const detail = this.shadowRoot.querySelector('.detail');
    const connectionAction = this.shadowRoot.querySelector('.connection-action');
    if (!this._hass || typeof this._hass.callApi !== 'function') {
      state.textContent = 'Waiting for Home Assistant…';
      return;
    }
    this._pending = true;
    connectionAction.dataset.status = 'checking';
    state.textContent = 'Checking Declan API…';
    detail.textContent = 'Connecting through Home Assistant.';
    try {
      const result = await this._hass.callApi('GET', 'declan_two/capabilities');
      if (result && result.compatible === true && result.status === 'connected') {
        connectionAction.dataset.status = 'connected';
        state.textContent = 'Declan API connected';
        detail.textContent = result.server_version ? 'Backend version: ' + result.server_version : 'Backend connected';
        void this.checkConnectionUpdates();
      } else {
        connectionAction.dataset.status = 'error';
        state.textContent = 'Declan API incompatible';
        detail.textContent = 'The backend API version is not supported by this integration.';
      }
    } catch (error) {
      connectionAction.dataset.status = 'error';
      state.textContent = 'Declan API unavailable';
      detail.textContent = 'Check the Declan integration and backend connection.';
    } finally {
      this._pending = false;
    }
  }
}
if (!customElements.get('declan-two-native-panel')) {
  customElements.define('declan-two-native-panel', DeclanTwoNativePanel);
}

