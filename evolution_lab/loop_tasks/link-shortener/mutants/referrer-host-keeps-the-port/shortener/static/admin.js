'use strict';
const state = { token: '', sort: 'created_at', order: 'desc', explicit: false };
const $ = (id) => document.getElementById(id);

function headers() { return { Authorization: 'Bearer ' + state.token, 'Content-Type': 'application/json' }; }

function showError(text) {
  $('error').textContent = text; $('error').hidden = false;
  $('total').hidden = true; $('table').hidden = true; $('rows').textContent = '';
}

async function load() {
  const response = await fetch('/api/admin/links?sort=' + state.sort + '&order=' + state.order, { headers: headers() });
  if (!response.ok) {
    showError(response.status === 403 || response.status === 401 ? 'Access denied' : 'Request failed');
    return;
  }
  const data = await response.json();
  $('error').hidden = true;
  $('total').textContent = data.total + (data.total === 1 ? ' link' : ' links');
  $('total').hidden = false; $('table').hidden = false;
  document.querySelectorAll('th[data-column]').forEach((th) => {
    const active = state.explicit && th.dataset.column === state.sort;
    th.setAttribute('aria-sort', active ? (state.order === 'asc' ? 'ascending' : 'descending') : 'none');
  });
  const rows = $('rows'); rows.textContent = '';
  for (const link of data.items) {
    const tr = document.createElement('tr');
    tr.setAttribute('data-testid', 'link-row'); tr.setAttribute('data-code', link.code);
    for (const value of [link.code, link.url, link.status, String(link.clicks)]) {
      const td = document.createElement('td'); td.textContent = value; tr.appendChild(td);
    }
    const created = document.createElement('td'); created.textContent = link.created_at; tr.appendChild(created);
    const actions = document.createElement('td');
    const toggle = document.createElement('button'); toggle.type = 'button';
    toggle.textContent = link.disabled ? 'Enable' : 'Disable';
    toggle.addEventListener('click', async () => {
      await fetch('/api/links/' + link.code, { method: 'PATCH', headers: headers(), body: JSON.stringify({ disabled: !link.disabled }) });
      load();
    });
    const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Delete';
    remove.addEventListener('click', async () => {
      if (!window.confirm('Delete ' + link.code + '?')) return;
      await fetch('/api/links/' + link.code, { method: 'DELETE', headers: headers() });
      load();
    });
    actions.appendChild(toggle); actions.appendChild(remove); tr.appendChild(actions);
    rows.appendChild(tr);
  }
}

$('login').addEventListener('submit', (event) => { event.preventDefault(); state.token = $('token').value; load(); });
document.querySelectorAll('th[data-column]').forEach((th) => {
  th.querySelector('button').addEventListener('click', () => {
    const column = th.dataset.column;
    if (state.explicit && state.sort === column) state.order = state.order === 'asc' ? 'desc' : 'asc';
    else { state.sort = column; state.order = 'asc'; }
    state.explicit = true;
    if (state.token) load();
  });
});
