/* Recipe: the recipe Declan put up, laid out for a kitchen kiosk.
   Ingredients on the left, steps on the right with the current step large. Follows
   "next step" from Declan within a couple of seconds, and Previous/Next/Done work by touch.
   Talks only to /api/declan_two/recipe through Home Assistant. */
const REFRESH_MS = 2000;

const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => (
  {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));

const isHeading = (line) => /:\s*$/.test(line) || /^[A-Z0-9 ]{3,}:?$/.test(line.trim());

class DeclanRecipePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this._page = null;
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
    if (payload && typeof payload.step === 'number' && 'recipe' in payload) this._page = payload;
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
    const key = JSON.stringify([this._page, this._error]);
    if (key === this._shown && this.shadowRoot.querySelector('main')) return;  // nothing changed: keep scroll
    const previousStep = this._lastStep;
    this._shown = key;
    this._lastStep = this._page ? this._page.step : null;
    const room = this._page && this._page.room ? this._page.room : '';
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
        @media (max-width: 760px) {
          .columns { grid-template-columns: 1fr; overflow-y: auto; }
          section { overflow: visible; }
          nav button { min-width: 0; flex: 1; }
          nav .where { display: none; }
        }
      </style>
      <div class="page">
        <header><span class="menu"></span><h1>Recipe</h1>${room ? `<span class="room">${escapeHtml(room)}</span>` : ''}</header>
        <main>
          ${this._error ? `<p class="error" role="alert">${escapeHtml(this._error)}</p>` : ''}
          ${this._body()}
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
    const current = this.shadowRoot.querySelector('.step.current');
    if (current && current.scrollIntoView && (previousStep !== this._lastStep || previousStep === undefined)) {
      current.scrollIntoView({block: 'center', behavior: previousStep === undefined ? 'auto' : 'smooth'});
    }
  }
}

if (!customElements.get('declan-recipe-panel')) customElements.define('declan-recipe-panel', DeclanRecipePanel);
