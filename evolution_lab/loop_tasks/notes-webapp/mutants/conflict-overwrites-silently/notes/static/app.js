'use strict';
const state = { query: '', archived: false, items: [], selected: null, editor: null, toastTimer: null, listToken: 0,
                suggestToken: 0, previewToken: 0, active: -1 };
const $ = (id) => document.getElementById(id);

function h(tag, attrs, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value === null || value === undefined) continue;
    element.setAttribute(key, value === true ? '' : String(value));
  }
  for (const child of children) element.append(child);
  return element;
}

async function api(method, path, body) {
  const response = await fetch(path, { method, headers: { 'Content-Type': 'application/json' },
                                       body: body === undefined ? undefined : JSON.stringify(body) });
  let data = null;
  try { data = await response.json(); } catch (error) { data = null; }
  return { status: response.status, data };
}

// ------------------------------------------------------------------ list
async function refresh() {
  const token = ++state.listToken;
  const params = new URLSearchParams({ archived: state.archived ? '1' : '0' });
  if (state.query) params.set('q', state.query);
  const { data } = await api('GET', '/api/notes?' + params.toString());
  if (token !== state.listToken) return;
  state.items = data.items;
  if (state.selected !== null && !state.items.some((n) => n.id === state.selected)) state.selected = null;
  renderList();
}

function renderList() {
  const list = $('list');
  list.replaceChildren();
  for (const note of state.items) {
    const item = h('li', { 'data-testid': 'note-item', 'data-note-id': note.id, 'data-version': note.version,
                           'data-pinned': note.pinned ? 'true' : 'false',
                           'aria-selected': state.selected === note.id ? 'true' : 'false' });
    item.append(h('span', { 'data-testid': 'note-title' }, note.title === '' ? 'Untitled' : note.title));
    for (const tag of note.tags) item.append(h('span', { class: 'tag', 'data-testid': 'note-tag' }, tag));
    const button = (label, handler) => {
      const element = h('button', { type: 'button' }, label);
      element.addEventListener('click', (event) => { event.stopPropagation(); handler(note); });
      return element;
    };
    item.append(button(note.pinned ? 'Unpin' : 'Pin', togglePin), button(note.archived ? 'Unarchive' : 'Archive', toggleArchive),
                button('Edit', openEditor), button('Delete', removeNote));
    item.addEventListener('click', () => { state.selected = note.id; renderList(); });
    list.append(item);
  }
  const count = state.items.length;
  $('count').textContent = count + (count === 1 ? ' note' : ' notes');
  $('empty').hidden = count !== 0;
}

async function patch(note, changes) {
  const { status } = await api('PATCH', '/api/notes/' + note.id, { ...changes, version: note.version });
  await refresh();
  return status;
}
const togglePin = (note) => patch(note, { pinned: !note.pinned });
const toggleArchive = (note) => patch(note, { archived: !note.archived });

// ------------------------------------------------------------------ delete and undo
function removeToast() {
  clearTimeout(state.toastTimer);
  state.toastTimer = null;
  $('toasts').replaceChildren();
}

async function removeNote(note) {
  const { status } = await api('DELETE', '/api/notes/' + note.id);
  if (state.editor && state.editor.noteId === note.id) closeEditor();
  await refresh();
  if (status !== 200) return;
  removeToast();
  const undo = h('button', { type: 'button' }, 'Undo');
  undo.addEventListener('click', async () => {
    await api('POST', '/api/notes/' + note.id + '/restore');
    removeToast();
    await refresh();
  });
  $('toasts').append(h('div', { role: 'status', 'data-testid': 'toast' }, h('span', { 'data-testid': 'toast-message' }, 'Note deleted'), undo));
  state.toastTimer = setTimeout(removeToast, 10000);
}

// ------------------------------------------------------------------ editor
function closeEditor() {
  state.editor = null;
  state.active = -1;
  $('editor-host').replaceChildren();
}

function parseTags(text) {
  return text.split(',').map((t) => t.trim()).filter((t) => t !== '');
}

async function updatePreview() {
  const token = ++state.previewToken;
  const { data } = await api('POST', '/api/render', { markdown: field('Body').value });
  if (token !== state.previewToken || !state.editor) return;
  document.querySelector('[data-testid=preview]').innerHTML = data.html;
}

function field(label) {
  return document.querySelector('[data-testid=editor] [aria-label="' + label + '"]');
}

function showEditor(note) {
  closeEditor();
  const form = h('form', { 'aria-label': 'Note editor', 'data-testid': 'editor', 'data-note-id': note ? note.id : '',
                           'data-version': note ? note.version : '' });
  const title = h('input', { type: 'text', 'aria-label': 'Title' });
  const body = h('textarea', { 'aria-label': 'Body', rows: 8 });
  const tags = h('input', { type: 'text', 'aria-label': 'Tags' });
  title.value = note ? note.title : '';
  body.value = note ? note.body : '';
  tags.value = note ? note.tags.join(', ') : '';
  const preview = h('div', { 'data-testid': 'preview' });
  preview.innerHTML = note ? note.html : '';
  const save = h('button', { type: 'submit' }, 'Save');
  const cancel = h('button', { type: 'button' }, 'Cancel');
  cancel.addEventListener('click', closeEditor);
  form.append(h('div', {}, title), h('div', {}, body), h('div', {}, tags), h('div', { id: 'suggest-host' }), preview, save, cancel);
  form.addEventListener('submit', (event) => { event.preventDefault(); save_(false); });
  body.addEventListener('input', updatePreview);
  tags.addEventListener('input', suggest);
  tags.addEventListener('keydown', suggestKeys);
  state.editor = { noteId: note ? note.id : null, version: note ? note.version : null };
  $('editor-host').append(form);
}

async function openEditor(note) {
  if (note === undefined) return showEditor(null);
  const { status, data } = await api('GET', '/api/notes/' + note.id);
  if (status !== 200) { await refresh(); return; }
  showEditor(data);
}

function hideSuggestions() {
  state.active = -1;
  state.suggestToken++;
  const host = $('suggest-host');
  if (host) host.replaceChildren();
}

async function suggest() {
  const token = ++state.suggestToken;
  const parts = field('Tags').value.split(',');
  const fragment = parts[parts.length - 1].trim().toLowerCase();
  if (fragment === '') { hideSuggestions(); return; }
  const present = parts.slice(0, -1).map((t) => t.trim().toLowerCase());
  const { data } = await api('GET', '/api/tags?prefix=' + encodeURIComponent(fragment));
  if (token !== state.suggestToken) return;
  const options = data.items.map((i) => i.tag).filter((t) => !present.includes(t));
  const host = $('suggest-host');
  host.replaceChildren();
  state.active = -1;
  if (options.length === 0) return;
  const list = h('ul', { role: 'listbox', 'aria-label': 'Tag suggestions', 'data-testid': 'tag-suggestions' });
  options.forEach((tag, index) => {
    const option = h('li', { role: 'option', 'aria-selected': 'false' }, tag);
    option.addEventListener('mousedown', (event) => { event.preventDefault(); pick(tag); });
    list.append(option);
  });
  host.append(list);
}

function pick(tag) {
  const input = field('Tags');
  const parts = input.value.split(',');
  parts[parts.length - 1] = ' ' + tag;
  input.value = parts.join(',').replace(/^ /, '') + ', ';
  hideSuggestions();
  input.focus();
}

function suggestKeys(event) {
  const options = [...document.querySelectorAll('[data-testid=tag-suggestions] [role=option]')];
  if (options.length === 0) return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    state.active = event.key === 'ArrowDown' ? Math.min(state.active + 1, options.length - 1) : Math.max(state.active - 1, 0);
    options.forEach((o, i) => o.setAttribute('aria-selected', i === state.active ? 'true' : 'false'));
  } else if (event.key === 'Enter' && state.active >= 0) {
    event.preventDefault();
    pick(options[state.active].textContent);
  }
}

function showError(text) {
  document.querySelectorAll('[data-testid=form-error]').forEach((e) => e.remove());
  if (text) document.querySelector('[data-testid=editor]').prepend(h('p', { role: 'alert', 'data-testid': 'form-error' }, text));
}

async function save_(overwrite) {
  if (!state.editor) return;
  showError(null);
  const payload = { title: field('Title').value, body: field('Body').value, tags: parseTags(field('Tags').value) };
  let result;
  if (state.editor.noteId === null) result = await api('POST', '/api/notes', payload);
  else result = await api('PUT', '/api/notes/' + state.editor.noteId, { ...payload, version: state.editor.version });
  if (result.status === 409) {
    state.editor.version = result.data.error.current.version;
    return save_(true);
  }
  if (result.status === 404) { closeEditor(); await refresh(); return; }
  if (result.status === 422) {
    showError('Invalid fields: ' + result.data.error.fields.map((f) => f.field).join(', '));
    return;
  }
  closeEditor();
  await refresh();
}

function showBanner() {
  const form = document.querySelector('[data-testid=editor]');
  form.querySelectorAll('[data-testid=conflict-banner]').forEach((e) => e.remove());
  const reload = h('button', { type: 'button' }, 'Reload latest');
  const overwrite = h('button', { type: 'button' }, 'Overwrite');
  reload.addEventListener('click', () => {
    const latest = state.editor.latest;
    field('Title').value = latest.title;
    field('Body').value = latest.body;
    field('Tags').value = latest.tags.join(', ');
    form.setAttribute('data-version', latest.version);
    state.editor.version = latest.version;
    document.querySelector('[data-testid=preview]').innerHTML = latest.html;
    form.querySelectorAll('[data-testid=conflict-banner]').forEach((e) => e.remove());
  });
  overwrite.addEventListener('click', () => {
    state.editor.version = state.editor.latest.version;
    form.setAttribute('data-version', state.editor.version);
    form.querySelectorAll('[data-testid=conflict-banner]').forEach((e) => e.remove());
    save_(true);
  });
  form.prepend(h('div', { role: 'alert', 'data-testid': 'conflict-banner' },
                 h('span', {}, 'This note was changed elsewhere.'), reload, overwrite));
}

// ------------------------------------------------------------------ wiring
$('search').addEventListener('input', (event) => { state.query = event.target.value; refresh(); });
$('archived').addEventListener('change', (event) => { state.archived = event.target.checked; refresh(); });
$('new-note').addEventListener('click', () => showEditor(null));

document.addEventListener('keydown', (event) => {
  if (state.editor) {
    if (event.ctrlKey && event.key === 'Enter') { event.preventDefault(); save_(false); return; }
    if (event.key === 'Escape') {
      if (document.querySelector('[data-testid=tag-suggestions]')) hideSuggestions(); else closeEditor();
      return;
    }
  }
  const tag = event.target.tagName;
  if (event.ctrlKey || event.metaKey || event.altKey || state.editor) return;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  const index = state.items.findIndex((n) => n.id === state.selected);
  const current = index >= 0 ? state.items[index] : null;
  if (event.key === 'n') { event.preventDefault(); showEditor(null); }
  else if (event.key === '/') { event.preventDefault(); $('search').focus(); }
  else if (event.key === 'j' || event.key === 'k') {
    if (state.items.length === 0) return;
    const next = event.key === 'j' ? (index < 0 ? 0 : Math.min(index + 1, state.items.length - 1)) : (index < 0 ? 0 : Math.max(index - 1, 0));
    state.selected = state.items[next].id;
    renderList();
  }
  else if (event.key === 'e' && current) openEditor(current);
  else if (event.key === 'p' && current) togglePin(current);
  else if (event.key === 'd' && current) removeNote(current);
});

refresh();
