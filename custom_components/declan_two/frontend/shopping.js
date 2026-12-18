/* Shopping: Declan's shopping list for use in the shop, grouped by aisle.
   Tap an item as it goes in the basket. Talks only to /api/declan_two/shopping through Home Assistant. */
const REFRESH_MS = 15000;
const MAX_ADD = 100;

const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => (
  {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));

class DeclanShoppingPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this._list = null;
    this._error = '';
    this._busy = false;
    this._editing = null;
    this._draft = null;
    this._managing = false;
    this._aisleDraft = null;
    this._timer = null;
    this._wake = null;
    this._onVisible = () => this._visibilityChanged();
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
    this._timer = setInterval(() => { if (!document.hidden && !this._busy && !this._editing && !this._managing) this._load(); }, REFRESH_MS);
    this._keepAwake();
  }

  disconnectedCallback() {
    document.removeEventListener('visibilitychange', this._onVisible);
    clearInterval(this._timer);
    if (this._wake) this._wake.release().catch(() => {});
    this._wake = null;
  }

  _visibilityChanged() {
    if (document.hidden) return;
    if (!this._editing) this._load();
    this._keepAwake();
  }

  // Keep the phone screen on while the list is open in the shop.
  async _keepAwake() {
    try {
      if ('wakeLock' in navigator && !document.hidden && !this._wake) {
        this._wake = await navigator.wakeLock.request('screen');
        this._wake.addEventListener('release', () => { this._wake = null; });
      }
    } catch (error) { this._wake = null; }
  }

  async _load() {
    try {
      this._take(await this._hass.callApi('GET', 'declan_two/shopping'));
      this._error = '';
    } catch (error) {
      this._error = this._message(error, "Can't reach Declan. Pull down or try again in a moment.");
    }
    this._render();
  }

  _take(payload) {
    if (payload && Array.isArray(payload.items) && Array.isArray(payload.aisles)) this._list = payload;
  }

  _message(error, fallback) {
    const body = error && error.body;
    return (body && typeof body.error === 'string' && body.error) || fallback;
  }

  async _send(change, optimistic) {
    this._busy = true;
    if (optimistic && this._list) { optimistic(this._list); this._render(); }
    try {
      this._take(await this._hass.callApi('POST', 'declan_two/shopping', change));
      this._error = '';
    } catch (error) {
      this._error = this._message(error, "That didn't save. Check the connection and try again.");
      if (error && error.body) this._take(error.body);
    }
    this._busy = false;
    this._render();
  }

  _toggle(id) {
    const item = this._list && this._list.items.find((row) => row.id === id);
    if (!item) return;
    if (navigator.vibrate) navigator.vibrate(15);
    this._send({action: 'done', id, done: !item.done}, () => { item.done = !item.done; });
  }

  async _add() {
    // Read the box itself: form.elements lookups came back without a value in Chrome 159 (16 Dec 2026).
    const input = this.shadowRoot.querySelector('input[name="item"]');
    if (!input || typeof input.value !== 'string') return;
    const names = [...new Set(input.value.split(/,|\n|;/).map((name) => name.trim().replace(/\s+/g, ' ')).filter(Boolean))].slice(0, MAX_ADD);
    if (!names.length) return;
    if (names.some((name) => name.length > 80)) { this._error = 'Keep each item under 80 characters.'; this._render(); return; }
    input.value = '';
    // The list takes 20 names per change, so a long pasted list goes in batches.
    for (let start = 0; start < names.length; start += 20) {
      await this._send({action: 'add', names: names.slice(start, start + 20)});
      if (this._error) break;
    }
  }

  _clear() {
    const count = this._list ? this._list.items.filter((item) => item.done).length : 0;
    if (!count) return;
    if (!confirm(`Clear ${count} item${count === 1 ? '' : 's'} from the basket? They come off the list.`)) return;
    this._send({action: 'clear_done'}, (list) => { list.items = list.items.filter((item) => !item.done); });
  }

  _open(id) {
    const item = this._list.items.find((row) => row.id === id);
    const close = this._editing === id || !item;
    this._editing = close ? null : id;
    this._draft = close ? null : {name: item.name, quantity: item.quantity || '', aisle: item.aisle};
    this._error = '';
    this._render();
  }

  // − and + on the number at the start: 2 → 3, 500g → 600g, 2 tins → 3 tins. Nothing typed counts as one.
  _step(quantity, up) {
    const found = /^(\d+(?:\.\d+)?)(\s*)(.*)$/.exec(quantity.trim());
    if (!found) return quantity.trim() ? quantity : (up ? '2' : '');
    const [, number, space, unit] = found;
    const size = /^(g|ml)$/i.test(unit) ? 100 : 1;
    const next = Math.round((Number(number) + (up ? size : -size)) * 100) / 100;
    return next > 0 ? `${next}${space}${unit}` : quantity;
  }

  async _save() {
    const id = this._editing;
    const item = this._list.items.find((row) => row.id === id);
    const name = this._draft.name.trim().replace(/\s+/g, ' ');
    if (!item || !name) return;
    const change = {action: 'edit', id, name, quantity: this._draft.quantity.trim().replace(/\s+/g, ' ')};
    if (this._draft.aisle !== item.aisle) change.aisle = this._draft.aisle;
    await this._send(change);
    if (this._error || this._editing !== id) return;
    this._editing = null;
    this._draft = null;
    this._render();
  }

  _editor(item) {
    const draft = this._draft;
    const aisles = this._list.aisles.map((aisle) => `<option${aisle === draft.aisle ? ' selected' : ''}>${escapeHtml(aisle)}</option>`).join('');
    return `
        <form class="edit edit-item" autocomplete="off">
          <label><span class="label">Item</span><input name="edit-name" data-draft="name" type="text" maxlength="80" required value="${escapeHtml(draft.name)}"></label>
          <div class="field"><label class="label" for="edit-quantity">Quantity</label>
            <span class="stepper"><button type="button" data-step="down" aria-label="Less">−</button>
            <input id="edit-quantity" name="edit-quantity" data-draft="quantity" type="text" maxlength="20" placeholder="1" value="${escapeHtml(draft.quantity)}">
            <button type="button" data-step="up" aria-label="More">+</button></span></div>
          <label><span class="label">Category</span><select name="edit-aisle" data-draft="aisle">${aisles}</select></label>
          <p class="hint">A quantity can be a number or an amount, like 500g. Declan remembers the category you pick for next time.</p>
          <div class="actions"><button type="submit">Save</button>
            <button type="button" class="delete" data-remove="${escapeHtml(item.id)}">Remove</button></div>
        </form>`;
  }

  _quantity(item) {
    if (!item.quantity) return '';
    return `<span class="quantity">${escapeHtml(item.quantity)}${/^\d+$/.test(item.quantity) ? ' ×' : ''}</span>`;
  }

  _row(item) {
    const editing = this._editing === item.id;
    return `
      <li class="item${item.done ? ' done' : ''}">
        <button class="tick" data-toggle="${escapeHtml(item.id)}" aria-pressed="${item.done}" aria-label="${item.done ? 'Take out of basket' : 'In the basket'}: ${escapeHtml(item.name)}">
          <span class="box" aria-hidden="true">${item.done ? '✓' : ''}</span>
          ${this._quantity(item)}<span class="name">${escapeHtml(item.name)}</span>
          ${item.added_by && !item.done ? `<span class="who">${escapeHtml(item.added_by)}</span>` : ''}
        </button>
        <button class="more" data-edit="${escapeHtml(item.id)}" aria-expanded="${editing}" aria-label="Change ${escapeHtml(item.name)}">✎</button>
        ${editing ? this._editor(item) : ''}
      </li>`;
  }

  async _addAisle() {
    const input = this.shadowRoot.querySelector('input[name="category"]');
    const after = this.shadowRoot.querySelector('select[name="after"]');
    const aisle = input.value.trim().replace(/\s+/g, ' ');
    if (!aisle) return;
    await this._send({action: 'add_aisle', aisle, after: after.value});
    if (this._error) return;
    this.shadowRoot.querySelector('input[name="category"]').value = '';
    this._loadSoon();
  }

  // Declan may move more items in once he has worked out what belongs in a category.
  _loadSoon() {
    setTimeout(() => { if (this.isConnected && !this._busy && !this._editing) this._load(); }, 8000);
  }

  _openAisle(aisle) {
    const aisles = this._list.aisles;
    const close = this._aisleDraft && this._aisleDraft.aisle === aisle;
    this._aisleDraft = close ? null : {aisle, name: aisle, after: aisles[aisles.indexOf(aisle) - 1] || ''};
    this._error = '';
    this._render();
  }

  async _saveAisle() {
    const draft = this._aisleDraft;
    const name = draft.name.trim().replace(/\s+/g, ' ');
    if (!name) return;
    await this._send({action: 'edit_aisle', aisle: draft.aisle, name, after: draft.after});
    if (this._error || this._aisleDraft !== draft) return;
    this._aisleDraft = null;
    this._render();
    this._loadSoon();
  }

  _places(aisles, chosen) {
    return `<option value=""${chosen === '' ? ' selected' : ''}>First</option>` + aisles.map((aisle) =>
      `<option value="${escapeHtml(aisle)}"${aisle === chosen ? ' selected' : ''}>After ${escapeHtml(aisle)}</option>`).join('');
  }

  _aisleEditor(aisles) {
    const draft = this._aisleDraft;
    return `
            <form class="edit edit-category" autocomplete="off">
              <label><span class="label">Name</span><input name="aisle-name" data-aisle-draft="name" type="text" maxlength="40" required value="${escapeHtml(draft.name)}"></label>
              <label><span class="label">Place</span><select name="aisle-after" data-aisle-draft="after">${this._places(aisles.filter((aisle) => aisle !== draft.aisle), draft.after)}</select></label>
              <div class="actions"><button type="submit">Save</button>
                <button type="button" class="delete" data-remove-aisle="${escapeHtml(draft.aisle)}">Remove</button></div>
            </form>`;
  }

  _removeAisle(aisle) {
    const count = this._list.items.filter((item) => item.aisle === aisle).length;
    const items = count ? ` Its ${count} item${count === 1 ? ' stays' : 's stay'} on the list and Declan sorts ${count === 1 ? 'it' : 'them'} again.` : '';
    if (!confirm(`Remove the ${aisle} category?${items}`)) return;
    this._aisleDraft = null;
    this._send({action: 'remove_aisle', aisle});
  }

  _categories() {
    if (!this._managing || !this._list) return '';
    const aisles = this._list.aisles.filter((aisle) => aisle !== 'Other');
    const places = this._places(aisles, aisles[aisles.length - 1] || '');
    return `
      <section class="categories">
        <h2>Categories</h2>
        <form class="new-category" autocomplete="off">
          <input name="category" type="text" maxlength="40" enterkeyhint="done" placeholder="New category (Pasta &amp; Sauces)" aria-label="New category">
          <select name="after" aria-label="Where it goes in the shop">${places}</select>
          <button type="submit">Add</button>
        </form>
        <p class="note">They're in the order you walk the shop. Declan moves the right items into a new one, which can take a few seconds.</p>
        <ul>${aisles.map((aisle) => `
          <li class="category"><span class="name">${escapeHtml(aisle)}</span>
            <button class="more" data-edit-aisle="${escapeHtml(aisle)}" aria-expanded="${Boolean(this._aisleDraft && this._aisleDraft.aisle === aisle)}" aria-label="Change ${escapeHtml(aisle)}">✎</button>
            ${this._aisleDraft && this._aisleDraft.aisle === aisle ? this._aisleEditor(aisles) : ''}</li>`).join('')}
        </ul>
      </section>`;
  }

  _body() {
    if (!this._list) return `<p class="empty">${this._error ? '' : 'Loading the list…'}</p>`;
    const toBuy = this._list.items.filter((item) => !item.done);
    const basket = this._list.items.filter((item) => item.done);
    const groups = [];
    for (const item of toBuy) {
      const last = groups[groups.length - 1];
      if (last && last.aisle === item.aisle) last.items.push(item);
      else groups.push({aisle: item.aisle, items: [item]});
    }
    const aisles = groups.map((group) => `
      <section>
        <h2>${escapeHtml(group.aisle)}</h2>
        <ul>${group.items.map((item) => this._row(item)).join('')}</ul>
      </section>`).join('');
    const empty = !toBuy.length
      ? `<p class="empty">${basket.length ? 'All done. Everything is in the basket.' : 'Nothing on the list. Add something above, or tell Declan.'}</p>`
      : '';
    const done = basket.length ? `
      <section class="basket">
        <h2>In the basket (${basket.length})</h2>
        <ul>${basket.map((item) => this._row(item)).join('')}</ul>
        <button class="clear" data-clear>Clear the basket</button>
      </section>` : '';
    return aisles + empty + done;
  }

  _render() {
    if (!this.shadowRoot) return;
    const left = this._list ? this._list.items.filter((item) => !item.done).length : null;
    const focused = this.shadowRoot.activeElement && this.shadowRoot.activeElement.name === 'item';
    const draft = this.shadowRoot.querySelector('input[name="item"]');
    const typed = draft ? draft.value : '';
    const category = this.shadowRoot.querySelector('input[name="category"]');
    const place = this.shadowRoot.querySelector('select[name="after"]');
    const kept = category && {name: category.value, after: place.value, focused: this.shadowRoot.activeElement === category};
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; min-height: 100vh; background: var(--primary-background-color); color: var(--primary-text-color);
          font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
        header { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 8px; padding: 4px 12px;
          height: 56px; box-sizing: border-box; background: var(--app-header-background-color, var(--primary-color));
          color: var(--app-header-text-color, #fff); }
        header h1 { font-size: 20px; font-weight: 400; margin: 0; flex: 1; }
        header .count { font-size: 14px; opacity: .85; }
        main { max-width: 640px; margin: 0 auto; padding: 12px 12px 96px; }
        form { display: flex; gap: 8px; margin-bottom: 12px; }
        form input { flex: 1; min-width: 0; font-size: 17px; padding: 12px; border-radius: 10px;
          border: 1px solid var(--divider-color); background: var(--card-background-color); color: inherit; }
        form button, .clear { font-size: 16px; padding: 0 18px; border: 0; border-radius: 10px; min-height: 48px;
          background: var(--primary-color); color: var(--text-primary-color, #fff); }
        .error { background: var(--error-color, #db4437); color: #fff; padding: 10px 12px; border-radius: 10px; margin: 0 0 12px; }
        section { background: var(--card-background-color); border-radius: 12px; margin-bottom: 12px; overflow: hidden;
          box-shadow: var(--ha-card-box-shadow, none); border: 1px solid var(--divider-color); }
        h2 { font-size: 13px; text-transform: uppercase; letter-spacing: .06em; margin: 0; padding: 10px 14px 6px;
          color: var(--secondary-text-color); font-weight: 600; }
        ul { list-style: none; margin: 0; padding: 0; }
        .item { display: flex; flex-wrap: wrap; align-items: center; border-top: 1px solid var(--divider-color); }
        .tick { flex: 1; display: flex; align-items: center; gap: 14px; min-height: 56px; padding: 8px 14px; border: 0;
          background: none; color: inherit; font: inherit; font-size: 18px; text-align: left; cursor: pointer; }
        .box { flex: none; width: 26px; height: 26px; border-radius: 50%; border: 2px solid var(--primary-color);
          display: grid; place-items: center; font-size: 16px; color: var(--text-primary-color, #fff); }
        .done .box { background: var(--success-color, #43a047); border-color: var(--success-color, #43a047); }
        .done .name { text-decoration: line-through; color: var(--secondary-text-color); }
        .name { flex: 1; }
        .who { font-size: 12px; color: var(--secondary-text-color); }
        .more { width: 48px; min-height: 56px; border: 0; background: none; color: var(--secondary-text-color); font-size: 22px; }
        .quantity { flex: none; font-weight: 600; color: var(--primary-color); }
        .done .quantity { color: var(--secondary-text-color); }
        form.edit { flex: 1 1 100%; width: 100%; min-width: 0; flex-direction: column; gap: 10px; margin: 0; padding: 4px 14px 14px; box-sizing: border-box; }
        .edit label, .edit .field { display: flex; align-items: center; gap: 10px; font-size: 15px; }
        .edit .label { flex: none; width: 68px; }
        .edit input, .edit select { flex: 1; min-width: 0; box-sizing: border-box; font-size: 16px; min-height: 44px; padding: 8px 10px;
          border-radius: 8px; border: 1px solid var(--divider-color); background: var(--primary-background-color); color: inherit; }
        .edit .stepper button { flex: none; }
        .stepper { flex: 1; display: flex; gap: 6px; min-width: 0; }
        .stepper input { text-align: center; }
        .edit .stepper button { width: 48px; min-height: 44px; padding: 0; font-size: 22px; border: 1px solid var(--divider-color);
          background: var(--secondary-background-color); color: var(--primary-text-color); }
        form.edit-category { padding-left: 0; }
        .actions { display: flex; gap: 10px; }
        button.delete, .edit button.delete { margin-left: auto; min-height: 40px; padding: 0 14px; border-radius: 8px; border: 1px solid var(--error-color, #db4437);
          background: none; color: var(--error-color, #db4437); font-size: 15px; }
        .hint { margin: 0; font-size: 12px; color: var(--secondary-text-color); }
        header .manage { font: inherit; font-size: 14px; min-height: 40px; padding: 0 12px; border-radius: 8px;
          border: 1px solid currentColor; background: none; color: inherit; cursor: pointer; }
        .new-category { flex-wrap: wrap; padding: 4px 14px 0; margin-bottom: 8px; }
        .new-category input { flex: 1 1 100%; box-sizing: border-box; }
        .new-category select { flex: 1; min-width: 0; font-size: 16px; padding: 8px; border-radius: 10px;
          border: 1px solid var(--divider-color); background: var(--card-background-color); color: inherit; }
        .note { margin: 0; padding: 0 14px 10px; font-size: 13px; color: var(--secondary-text-color); }
        .category { display: flex; flex-wrap: wrap; align-items: center; min-height: 56px; padding: 0 0 0 14px;
          border-top: 1px solid var(--divider-color); font-size: 17px; }
        .basket { opacity: .9; }
        .clear { display: block; width: calc(100% - 28px); margin: 10px 14px 14px; background: var(--secondary-background-color);
          color: var(--primary-text-color); border: 1px solid var(--divider-color); }
        .empty { text-align: center; color: var(--secondary-text-color); padding: 32px 12px; font-size: 16px; }
      </style>
      <header><span class="menu"></span><h1>Shopping</h1>${left === null ? '' : `<span class="count">${left} to get</span>`}${this._list ? `<button class="manage" data-manage aria-expanded="${this._managing}">${this._managing ? 'Done' : 'Categories'}</button>` : ''}</header>
      <main>
        <form autocomplete="off"><input name="item" type="text" maxlength="4000" enterkeyhint="done"
          placeholder="Add items (2 milk, bread)" aria-label="Add items"><button type="submit">Add</button></form>
        ${this._error ? `<p class="error" role="alert">${escapeHtml(this._error)}</p>` : ''}
        ${this._categories()}
        ${this._body()}
      </main>`;
    this._menu = document.createElement('ha-menu-button');
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    this.shadowRoot.querySelector('.menu').appendChild(this._menu);
    const input = this.shadowRoot.querySelector('input[name="item"]');
    input.value = typed;
    if (focused) input.focus();
    this.shadowRoot.querySelector('form').addEventListener('submit', (event) => { event.preventDefault(); this._add(); });
    const manage = this.shadowRoot.querySelector('[data-manage]');
    if (manage) manage.addEventListener('click', () => { this._managing = !this._managing; this._aisleDraft = null; this._error = ''; this._render(); });
    const added = this.shadowRoot.querySelector('.new-category');
    if (added) {
      added.addEventListener('submit', (event) => { event.preventDefault(); this._addAisle(); });
      if (kept) {
        const box = added.querySelector('input');
        const after = added.querySelector('select');
        box.value = kept.name;
        if ([...after.options].some((option) => option.value === kept.after)) after.value = kept.after;
        if (kept.focused) box.focus();
      }
    }
    this.shadowRoot.querySelectorAll('[data-remove-aisle]').forEach((button) => button.addEventListener('click', () => this._removeAisle(button.dataset.removeAisle)));
    this.shadowRoot.querySelectorAll('[data-toggle]').forEach((button) => button.addEventListener('click', () => this._toggle(button.dataset.toggle)));
    this.shadowRoot.querySelectorAll('[data-edit]').forEach((button) => button.addEventListener('click', () => {
      this._open(button.dataset.edit);
    }));
    this.shadowRoot.querySelectorAll('[data-edit-aisle]').forEach((button) => button.addEventListener('click', () => this._openAisle(button.dataset.editAisle)));
    const renaming = this.shadowRoot.querySelector('form.edit-category');
    if (renaming) {
      renaming.addEventListener('submit', (event) => { event.preventDefault(); this._saveAisle(); });
      renaming.querySelectorAll('[data-aisle-draft]').forEach((field) => field.addEventListener('input', () => {
        this._aisleDraft[field.dataset.aisleDraft] = field.value;
      }));
    }
    const editor = this.shadowRoot.querySelector('form.edit-item');
    if (editor) {
      editor.addEventListener('submit', (event) => { event.preventDefault(); this._save(); });
      editor.querySelectorAll('[data-draft]').forEach((field) => field.addEventListener('input', () => {
        this._draft[field.dataset.draft] = field.value;
      }));
      editor.querySelectorAll('[data-step]').forEach((button) => button.addEventListener('click', () => {
        this._draft.quantity = this._step(this._draft.quantity, button.dataset.step === 'up');
        editor.querySelector('[data-draft="quantity"]').value = this._draft.quantity;
      }));
    }
    this.shadowRoot.querySelectorAll('[data-remove]').forEach((button) => button.addEventListener('click', () => {
      const id = button.dataset.remove;
      this._editing = null;
      this._send({action: 'remove', id}, (list) => { list.items = list.items.filter((item) => item.id !== id); });
    }));
    const clear = this.shadowRoot.querySelector('[data-clear]');
    if (clear) clear.addEventListener('click', () => this._clear());
  }
}

if (!customElements.get('declan-shopping-panel')) customElements.define('declan-shopping-panel', DeclanShoppingPanel);
