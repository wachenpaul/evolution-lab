async function refresh() {
  const response = await fetch('/api/notes');
  const data = await response.json();
  const list = document.getElementById('list');
  list.replaceChildren();
  for (const note of data.items) {
    const item = document.createElement('li');
    item.setAttribute('data-testid', 'note-item');
    item.setAttribute('data-note-id', note.id);
    item.textContent = note.title;
    list.append(item);
  }
}

document.getElementById('new').addEventListener('submit', async (event) => {
  event.preventDefault();
  const title = document.querySelector('[aria-label=Title]');
  const body = document.querySelector('[aria-label=Body]');
  await fetch('/api/notes', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ title: title.value, body: body.value }) });
  title.value = '';
  body.value = '';
  refresh();
});

refresh();
