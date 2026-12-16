/* Recipe: the recipe Declan put up, laid out for a kitchen kiosk.
   Ingredients on the left, steps on the right with the current step large. Follows
   "next step" from Declan within a couple of seconds, and Previous/Next/Done work by touch.
   Recipes (header button, or when nothing is open): browse every Paprika recipe, search
   by name, category or ingredient, look at one, then Cook it here or put it on a kiosk.
   Talks only to /api/declan_two/recipe through Home Assistant. */
const REFRESH_MS = 2000;
const QUICK_MINUTES = 30;

const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => (
  {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));

const isHeading = (line) => /:\s*$/.test(line) || /^[A-Z0-9 ]{3,}:?$/.test(line.trim());

class DeclanRecipePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this._page = null;
    this._mode = null;          // 'recipe' (the open one), 'browse' or 'preview'
    this._autoBrowse = false;   // browsing only because nothing was open: a new recipe takes over
    this._wantBrowse = /[?&]browse\b/.test((globalThis.location && location.search) || '');
    this._list = null;          // {recipes, total, complete, ready, screens}
    this._listError = '';
    this._listBusy = false;
    this._filter = {text: '', category: '', favourites: false, quick: false};
    this._preview = null;
    this._notice = '';
    this._shown = '';
    this._error = '';
    this._busy = false;
    this._timer = null;
    this._onVisible = () => { if (!document.hidden) this._load(); };
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._render();
      this._load();
    }
    if (this._menu) this._menu.hass = hass;
  }

  set narrow(narrow) {
    this._narrow = narrow;
    if (this._menu) this._menu.narrow = narrow;
  }

  connectedCallback() {
    document.addEventListener('visibilitychange', this._onVisible);
    this._timer = setInterval(() => { if (!document.hidden && !this._busy) this._load(); }, REFRESH_MS);
  }

  disconnectedCallback() {
    document.removeEventListener('visibilitychange', this._onVisible);
    clearInterval(this._timer);
  }

  async _load() {
    try {
      this._take(await this._hass.callApi('GET', 'declan_two/recipe'));
      this._error = '';
    } catch (error) {
      this._error = this._message(error, "Can't reach Declan. Trying again…");
    }
    this._render();
  }

  _take(payload) {
    if (!(payload && typeof payload.step === 'number' && 'recipe' in payload)) return;
    const before = this._page && this._page.recipe ? `${this._page.recipe.name}|${this._page.room}` : '';
    this._page = payload;
    const open = payload.recipe ? `${payload.recipe.name}|${payload.room}` : '';
    if (this._mode === null) {
      this._mode = open && !this._wantBrowse ? 'recipe' : 'browse';
      this._autoBrowse = !open;
    } else if (this._mode === 'recipe' && !open) {
      this._mode = 'browse';
      this._autoBrowse = true;
    } else if (this._mode === 'browse' && this._autoBrowse && open && open !== before) {
      this._mode = 'recipe';   // "show me the banana bread recipe" while the list was up
    }
    if (this._mode === 'browse' && !this._list && !this._listBusy) this._loadList(false);
  }

  async _loadList(fresh) {
    this._listBusy = true;
    this._listError = '';
    this._render();
    try {
      const list = await this._hass.callApi('POST', 'declan_two/recipe', fresh ? {action: 'browse', fresh: true} : {action: 'browse'});
      if (!list || !Array.isArray(list.recipes)) throw new Error('bad list');
      this._list = list;
    } catch (error) {
      this._listError = this._message(error, "Couldn't get the recipes. Try again in a moment.");
    }
    this._listBusy = false;
    this._shown = '';
    this._render();
  }

  _browse() {
    this._mode = 'browse';
    this._autoBrowse = false;
    this._notice = '';
    if (!this._list && !this._listBusy) this._loadList(false);
    this._render();
  }

  async _open(uid) {
    this._mode = 'preview';
    this._preview = {loading: true};
    this._render();
    try {
      const reply = await this._hass.callApi('POST', 'declan_two/recipe', {action: 'view', uid});
      if (!reply || !reply.preview) throw new Error('bad preview');
      this._preview = {uid, recipe: reply.preview};
    } catch (error) {
      this._preview = {uid, error: this._message(error, "Couldn't open that recipe.")};
    }
    this._render();
  }

  async _cook(screen) {
    if (!this._preview || !this._preview.uid) return;
    this._busy = true;
    try {
      const reply = await this._hass.callApi('POST', 'declan_two/recipe', {action: 'cook', uid: this._preview.uid, screen});
      this._take(reply);
      this._mode = 'recipe';
      this._autoBrowse = false;
      this._notice = reply && reply.shown ? `Up on the ${reply.shown} screen.`
        : screen ? "Couldn't put it on that screen, but it's open here." : '';
      this._error = '';
    } catch (error) {
      this._error = this._message(error, "That didn't work. Try again, or ask Declan.");
    }
    this._busy = false;
    this._render();
  }

  _matches() {
    if (!this._list) return [];
    const {text, category, favourites, quick} = this._filter;
    const words = text.toLowerCase().split(/\s+/).filter(Boolean);
    return this._list.recipes.filter((row) => {
      if (favourites && !row.favourite) return false;
      if (quick && !(row.total_minutes && row.total_minutes <= QUICK_MINUTES)) return false;
      if (category && !row.categories.includes(category)) return false;
      if (!words.length) return true;
      const haystack = `${row.name} ${row.categories.join(' ')} ${row.ingredients}`.toLowerCase();
      return words.every((word) => haystack.includes(word));
    });
  }

  _card(row) {
    const bits = [];
    if (row.total_time) bits.push(row.total_time);
    else if (row.total_minutes) bits.push(`${row.total_minutes} min`);
    if (row.rating) bits.push('★'.repeat(row.rating));
    return `<li><button class="card" data-uid="${escapeHtml(row.uid)}">
        <span class="name">${row.favourite ? '<span class="fav" aria-label="Favourite">♥</span> ' : ''}${escapeHtml(row.name)}</span>
        ${bits.length ? `<span class="meta">${escapeHtml(bits.join(' · '))}</span>` : ''}
        ${row.categories.length ? `<span class="cats">${escapeHtml(row.categories.join(', '))}</span>` : ''}
      </button></li>`;
  }

  _renderResults() {
    const holder = this.shadowRoot && this.shadowRoot.querySelector('.results');
    if (!holder || !this._list) return;
    const found = this._matches();
    const count = this.shadowRoot.querySelector('.count');
    const all = this._list.recipes.length;
    if (count) count.textContent = found.length === all ? `${all} recipe${all === 1 ? '' : 's'}` : `${found.length} of ${all}`;
    holder.innerHTML = found.length ? `<ul class="cards">${found.map((row) => this._card(row)).join('')}</ul>`
      : `<p class="muted none">${all ? 'Nothing matches. Try fewer words.' : 'No recipes in Paprika yet.'}</p>`;
    holder.querySelectorAll('[data-uid]').forEach((button) => button.addEventListener('click', () => this._open(button.dataset.uid)));
  }

  _browseBody() {
    const intro = this._autoBrowse ? `<div class="empty hint"><p class="big">No recipe open</p>
        <p>Pick one below, or say “Howzit Declan, show me the banana bread recipe”.</p></div>` : '';
    if (!this._list) {
      return `${intro}<p class="muted loading">${this._listBusy ? 'Getting the recipes…' : escapeHtml(this._listError)}</p>
        ${this._listError ? '<button class="retry">Try again</button>' : ''}`;
    }
    const categories = [...new Set(this._list.recipes.flatMap((row) => row.categories))].sort((a, b) => a.localeCompare(b));
    const notes = [];
    if (!this._list.complete) notes.push(`Showing ${this._list.recipes.length} of ${this._list.total}. Update the Paprika integration in HACS to see them all.`);
    if (!this._list.ready) notes.push('Paprika is still reading your recipe book, so some may be missing for a few minutes.');
    const f = this._filter;
    return `${intro}
      <div class="toolbar">
        <input class="search" type="search" placeholder="Search name, category or ingredient" aria-label="Search recipes" value="${escapeHtml(f.text)}">
        <select class="category" aria-label="Category"><option value="">All categories</option>
          ${categories.map((name) => `<option${name === f.category ? ' selected' : ''}>${escapeHtml(name)}</option>`).join('')}</select>
        <label class="toggle"><input type="checkbox" class="favourites"${f.favourites ? ' checked' : ''}> Favourites</label>
        <label class="toggle"><input type="checkbox" class="quick"${f.quick ? ' checked' : ''}> ${QUICK_MINUTES} min or less</label>
        <span class="count"></span>
        <button class="refresh" ${this._listBusy ? 'disabled' : ''}>${this._listBusy ? 'Refreshing…' : 'Refresh'}</button>
      </div>
      ${notes.map((note) => `<p class="note">${escapeHtml(note)}</p>`).join('')}
      ${this._listError ? `<p class="error" role="alert">${escapeHtml(this._listError)}</p>` : ''}
      <div class="results"></div>`;
  }

  _previewBody() {
    const back = '<button class="to-list">‹ Recipes</button>';
    if (!this._preview || this._preview.loading) return `<nav class="top">${back}</nav><p class="muted loading">Opening…</p>`;
    if (this._preview.error) return `<nav class="top">${back}</nav><p class="error" role="alert">${escapeHtml(this._preview.error)}</p>`;
    const recipe = this._preview.recipe;
    const screens = this._list ? this._list.screens : [];
    const ingredients = recipe.ingredients.length
      ? recipe.ingredients.map((line) => isHeading(line)
        ? `<li class="heading">${escapeHtml(line.replace(/:\s*$/, ''))}</li>` : `<li>${escapeHtml(line)}</li>`).join('')
      : '<li class="muted">No ingredients written down.</li>';
    const steps = recipe.directions.length
      ? recipe.directions.map((line, index) => `<li class="step plain"><span class="number">${index + 1}</span><span class="text">${escapeHtml(line)}</span></li>`).join('')
      : '<li class="muted">No steps written down.</li>';
    return `
      <nav class="top">${back}</nav>
      <div class="title">
        <h2>${escapeHtml(recipe.name)}</h2>
        <div class="chips">${this._meta(recipe)}</div>
        ${recipe.description ? `<p class="description">${escapeHtml(recipe.description)}</p>` : ''}
      </div>
      <div class="columns">
        <section class="ingredients"><h3>Ingredients</h3><ul>${ingredients}</ul></section>
        <section class="directions"><h3>Method</h3><ol>${steps}</ol>
          ${recipe.notes ? `<div class="notes"><h3>Notes</h3><p>${escapeHtml(recipe.notes)}</p></div>` : ''}</section>
      </div>
      <nav class="cooking">
        <button class="next cook" data-screen="">Cook here</button>
        ${screens.map((screen) => `<button class="cook" data-screen="${escapeHtml(screen.satellite)}">On the ${escapeHtml(screen.area || 'kiosk')} screen</button>`).join('')}
      </nav>`;
  }

  _message(error, fallback) {
    const body = error && error.body;
    return (body && typeof body.error === 'string' && body.error) || fallback;
  }

  async _send(change) {
    this._busy = true;
    try {
      this._take(await this._hass.callApi('POST', 'declan_two/recipe', change));
      this._error = '';
    } catch (error) {
      this._error = this._message(error, "That didn't work. Try again, or ask Declan.");
    }
    this._busy = false;
    this._render();
  }

  _go(step) {
    const steps = this._page && this._page.recipe ? this._page.recipe.directions.length : 0;
    if (!steps) return;
    this._send({action: 'step', step: Math.max(-1, Math.min(step, steps - 1))});
  }

  _meta(recipe) {
    const parts = [];
    if (recipe.total_time) parts.push(`Total ${recipe.total_time}`);
    else if (recipe.total_minutes) parts.push(`About ${recipe.total_minutes} min`);
    if (recipe.prep_time) parts.push(`Prep ${recipe.prep_time}`);
    if (recipe.cook_time) parts.push(`Cook ${recipe.cook_time}`);
    if (recipe.servings) parts.push(recipe.servings);
    if (recipe.source) parts.push(recipe.source);
    return parts.map((part) => `<span class="chip">${escapeHtml(part)}</span>`).join('');
  }

  _body() {
    if (!this._page) return `<p class="empty">${this._error ? '' : 'Loading…'}</p>`;
    const recipe = this._page.recipe;
    if (!recipe) {
      return `<div class="empty"><p class="big">No recipe open</p>
        <p>Say “Howzit Declan, show me the banana bread recipe”, or “what can I make with chicken?”</p></div>`;
    }
    const step = this._page.step;
    const ingredients = recipe.ingredients.length
      ? recipe.ingredients.map((line) => isHeading(line)
        ? `<li class="heading">${escapeHtml(line.replace(/:\s*$/, ''))}</li>`
        : `<li>${escapeHtml(line)}</li>`).join('')
      : '<li class="muted">No ingredients written down.</li>';
    const steps = recipe.directions.length
      ? recipe.directions.map((line, index) => `
          <li class="step${index === step ? ' current' : ''}${index < step ? ' past' : ''}" data-step="${index}">
            <span class="number">${index + 1}</span><span class="text">${escapeHtml(line)}</span>
          </li>`).join('')
      : '<li class="muted">No steps written down.</li>';
    const total = recipe.directions.length;
    const where = step < 0 ? 'Ingredients' : `Step ${step + 1} of ${total}`;
    return `
      <div class="title">
        <h2>${escapeHtml(recipe.name)}</h2>
        <div class="chips">${this._meta(recipe)}</div>
        ${recipe.description ? `<p class="description">${escapeHtml(recipe.description)}</p>` : ''}
      </div>
      <div class="columns">
        <section class="ingredients"><h3>Ingredients</h3><ul>${ingredients}</ul></section>
        <section class="directions"><h3>Method</h3><ol>${steps}</ol>
          ${recipe.notes ? `<div class="notes"><h3>Notes</h3><p>${escapeHtml(recipe.notes)}</p></div>` : ''}</section>
      </div>
      <nav>
        <button class="back" data-go="${step - 1}" ${step < 0 || !total ? 'disabled' : ''}>‹ Back</button>
        <span class="where">${where}</span>
        <button class="next" data-go="${step + 1}" ${step >= total - 1 ? 'disabled' : ''}>${step < 0 ? 'Start ›' : 'Next ›'}</button>
        <button class="done" data-close>Done</button>
      </nav>`;
  }

  _render() {
    if (!this.shadowRoot) return;
    const mode = this._mode || 'recipe';
    const key = JSON.stringify([mode, mode === 'recipe' ? this._page : null, mode === 'preview' ? this._preview : null,
      mode === 'browse' ? [this._list && this._list.total, this._list && this._list.recipes.length, this._listBusy,
        this._listError, this._autoBrowse] : null, this._error, this._notice]);
    if (key === this._shown && this.shadowRoot.querySelector('main')) return;  // nothing changed: keep scroll
    const previousStep = this._lastStep;
    this._shown = key;
    this._lastStep = this._page ? this._page.step : null;
    const room = mode === 'recipe' && this._page && this._page.room ? this._page.room : '';
    const body = mode === 'browse' ? this._browseBody() : mode === 'preview' ? this._previewBody() : this._body();
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; height: 100vh; background: var(--primary-background-color); color: var(--primary-text-color);
          font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
        .page { display: flex; flex-direction: column; height: 100vh; }
        header { flex: none; display: flex; align-items: center; gap: 8px; padding: 4px 12px; height: 56px; box-sizing: border-box;
          background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff); }
        header h1 { font-size: 20px; font-weight: 400; margin: 0; flex: 1; }
        header .room { font-size: 14px; opacity: .85; }
        main { flex: 1; min-height: 0; display: flex; flex-direction: column; padding: 12px 16px 0; box-sizing: border-box; }
        .error { background: var(--error-color, #db4437); color: #fff; padding: 10px 12px; border-radius: 10px; margin: 0 0 10px; }
        .title h2 { font-size: 30px; margin: 0 0 6px; line-height: 1.15; }
        .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
        .chip { font-size: 14px; padding: 4px 10px; border-radius: 999px; background: var(--secondary-background-color);
          border: 1px solid var(--divider-color); }
        .description { margin: 0 0 8px; color: var(--secondary-text-color); font-size: 16px; }
        .columns { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(240px, 1fr) 2fr; gap: 14px; }
        section { background: var(--card-background-color); border: 1px solid var(--divider-color); border-radius: 14px;
          overflow-y: auto; padding: 4px 16px 16px; }
        h3 { font-size: 13px; text-transform: uppercase; letter-spacing: .06em; color: var(--secondary-text-color);
          margin: 12px 0 8px; font-weight: 600; }
        ul, ol { list-style: none; margin: 0; padding: 0; }
        .ingredients li { font-size: 19px; padding: 8px 0; border-bottom: 1px solid var(--divider-color); line-height: 1.3; }
        .ingredients li.heading { font-weight: 600; border-bottom: 0; padding-top: 14px; font-size: 16px;
          color: var(--secondary-text-color); }
        .step { display: flex; gap: 14px; padding: 12px 10px; border-radius: 12px; font-size: 19px; line-height: 1.4; cursor: pointer; }
        .step .number { flex: none; width: 34px; height: 34px; border-radius: 50%; display: grid; place-items: center;
          background: var(--secondary-background-color); font-weight: 600; font-size: 16px; }
        .step.past { opacity: .45; }
        .step.current { background: var(--primary-color); color: var(--text-primary-color, #fff); font-size: 26px; }
        .step.current .number { background: rgba(255,255,255,.25); }
        .muted { color: var(--secondary-text-color); }
        .notes p { white-space: pre-wrap; font-size: 17px; margin: 0; }
        nav { flex: none; display: flex; align-items: center; gap: 10px; padding: 12px 0; }
        nav button { min-height: 64px; min-width: 120px; font-size: 20px; border-radius: 14px; border: 1px solid var(--divider-color);
          background: var(--card-background-color); color: var(--primary-text-color); padding: 0 20px; }
        nav .next { background: var(--primary-color); color: var(--text-primary-color, #fff); border: 0; }
        nav button:disabled { opacity: .35; }
        nav .where { flex: 1; text-align: center; font-size: 18px; color: var(--secondary-text-color); }
        nav .done { min-width: 100px; }
        .empty { text-align: center; color: var(--secondary-text-color); padding: 48px 12px; font-size: 18px; }
        .empty .big { font-size: 28px; color: var(--primary-text-color); margin-bottom: 8px; }
        header .recipes { min-height: 40px; padding: 0 14px; border-radius: 10px; border: 1px solid rgba(255,255,255,.4);
          background: transparent; color: inherit; font-size: 15px; }
        .notice { background: var(--secondary-background-color); border: 1px solid var(--divider-color); padding: 10px 12px;
          border-radius: 10px; margin: 0 0 10px; }
        .hint { padding: 12px; }
        .hint .big { font-size: 22px; margin: 0 0 4px; }
        .hint p { margin: 0; }
        .toolbar { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 10px; }
        .toolbar .search { flex: 1 1 260px; min-height: 48px; font-size: 18px; padding: 0 14px; border-radius: 12px;
          border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color); }
        .toolbar select, .toolbar button { min-height: 48px; font-size: 16px; border-radius: 12px; padding: 0 12px;
          border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color); }
        .toolbar .toggle { display: flex; align-items: center; gap: 6px; font-size: 16px; }
        .toolbar .toggle input { width: 22px; height: 22px; }
        .toolbar .count { color: var(--secondary-text-color); font-size: 15px; }
        .note { margin: 0 0 8px; color: var(--secondary-text-color); }
        .results { flex: 1; min-height: 0; overflow-y: auto; padding-bottom: 16px; }
        .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 10px; }
        .card { width: 100%; height: 100%; text-align: left; display: grid; gap: 4px; align-content: start; padding: 14px;
          border-radius: 14px; border: 1px solid var(--divider-color); background: var(--card-background-color);
          color: var(--primary-text-color); cursor: pointer; font: inherit; }
        .card .name { font-size: 18px; font-weight: 500; line-height: 1.25; }
        .card .fav { color: var(--error-color, #db4437); }
        .card .meta, .card .cats { font-size: 14px; color: var(--secondary-text-color); }
        .loading, .none { padding: 24px 4px; font-size: 17px; }
        .step.plain { cursor: default; }
        nav.top { padding: 0 0 10px; }
        nav.top button { min-height: 48px; min-width: 0; font-size: 17px; }
        nav.cooking { flex-wrap: wrap; justify-content: flex-end; }
        @media (max-width: 760px) {
          .columns { grid-template-columns: 1fr; overflow-y: auto; }
          section { overflow: visible; }
          nav button { min-width: 0; flex: 1; }
          nav.top button { flex: none; }
          nav.cooking button { flex: 1 1 100%; min-height: 56px; }
          nav .where { display: none; }
        }
      </style>
      <div class="page">
        <header><span class="menu"></span><h1>${mode === 'recipe' ? 'Recipe' : 'Recipes'}</h1>${room ? `<span class="room">${escapeHtml(room)}</span>` : ''}
          ${mode === 'recipe' ? '<button class="recipes">All recipes</button>' : ''}</header>
        <main>
          ${this._error ? `<p class="error" role="alert">${escapeHtml(this._error)}</p>` : ''}
          ${this._notice && mode === 'recipe' ? `<p class="notice" role="status">${escapeHtml(this._notice)}</p>` : ''}
          ${body}
        </main>
      </div>`;
    this._menu = document.createElement('ha-menu-button');
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    this.shadowRoot.querySelector('.menu').appendChild(this._menu);
    this.shadowRoot.querySelectorAll('[data-go]').forEach((button) => button.addEventListener('click', () => this._go(Number(button.dataset.go))));
    this.shadowRoot.querySelectorAll('[data-step]').forEach((row) => row.addEventListener('click', () => this._go(Number(row.dataset.step))));
    const done = this.shadowRoot.querySelector('[data-close]');
    if (done) done.addEventListener('click', () => this._send({action: 'close'}));
    const on = (selector, event, handler) => {
      const element = this.shadowRoot.querySelector(selector);
      if (element) element.addEventListener(event, handler);
    };
    on('header .recipes', 'click', () => this._browse());
    on('.to-list', 'click', () => this._browse());
    on('.retry', 'click', () => this._loadList(true));
    on('.refresh', 'click', () => this._loadList(true));
    on('.search', 'input', (event) => { this._filter.text = event.target.value; this._renderResults(); });
    on('.category', 'change', (event) => { this._filter.category = event.target.value; this._renderResults(); });
    on('.favourites', 'change', (event) => { this._filter.favourites = event.target.checked; this._renderResults(); });
    on('.quick', 'change', (event) => { this._filter.quick = event.target.checked; this._renderResults(); });
    this.shadowRoot.querySelectorAll('.cook').forEach((button) => button.addEventListener('click', () => this._cook(button.dataset.screen)));
    if (mode === 'browse') this._renderResults();
    const current = this.shadowRoot.querySelector('.step.current');
    if (current && current.scrollIntoView && (previousStep !== this._lastStep || previousStep === undefined)) {
      current.scrollIntoView({block: 'center', behavior: previousStep === undefined ? 'auto' : 'smooth'});
    }
  }
}

if (!customElements.get('declan-recipe-panel')) customElements.define('declan-recipe-panel', DeclanRecipePanel);
