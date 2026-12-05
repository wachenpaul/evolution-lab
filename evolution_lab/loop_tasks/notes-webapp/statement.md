# Notes web app

Finish the notes application in `/work/task` (package `notes`, Python standard library only; plain HTML, CSS and
JavaScript for the browser UI, no CDN and no external assets because the evaluation is offline). The starter has a
routing skeleton, in-memory notes, a tiny markdown renderer and a one-form UI. The hidden evaluation starts your app,
drives the JSON API with HTTP requests and the browser UI with Playwright (Chromium), restarts the app in the middle of
scenarios and compares **every status, every listed header, every JSON body and the observable DOM state exactly**
with the behaviour defined here. The UI is located only through the accessible names, roles and `data-testid`
attributes listed below. Everything not listed (colours, layout, extra elements, wording of free text) is up to you, but
extra elements must not carry the listed `data-testid` values or accessible names.

## 1. Process and clock

- Start: `python -m notes --port PORT --data-dir DIR --now ISO` with the repository as working directory. Listen on
  `127.0.0.1:PORT` within 10 seconds. `DIR` may not exist yet. All state lives in `DIR` (sqlite3). The process is stopped with
  SIGTERM or SIGKILL and started again with the same `DIR` and the same `PORT` (open browser tabs keep talking to it; set `SO_REUSEADDR`, which `http.server` does by default); every acknowledged change must be there afterwards
  (commit before answering).
- **Test clock.** The evaluation always passes `--now YYYY-MM-DDTHH:MM:SSZ`. With `--now` the clock of the app is *frozen*
  at that time, does not advance by itself and is changed only by `POST /api/test/clock {"now": "<ISO>"}` (200
  `{"now": "<ISO>"}`; field rules as in section 2, `now` must be a real timestamp of the form `YYYY-MM-DDTHH:MM:SSZ`, else
  `invalid_value`, wrong type `wrong_type`, missing `required`). The clock is not stored: after a restart it starts at
  the `--now` value of the new process. All timestamps of the app (`created_at`, `updated_at`, undo deadlines) come from
  this clock, formatted `YYYY-MM-DDTHH:MM:SSZ`. Without `--now` the app uses the real time and the clock endpoint is `404`.
- In the browser the evaluation freezes time with Playwright's clock (`page.clock`) and advances it explicitly. **The UI
  must not use any timer except the 10-second toast timer described below** (no debounce, no polling, no animation
  delays, no `setInterval`): everything else must happen immediately or through fetch promises.

## 2. JSON API

Responses with a body have `Content-Type: application/json; charset=utf-8`. Routes (anything else is
`404 not_found`; a known path with another method is `405 method_not_allowed` with header `Allow` listing the supported
methods in the order given here; no other of these headers is sent). Request bodies are JSON objects.

| Route | Methods (Allow order) |
|---|---|
| `/api/notes` | `GET, POST` |
| `/api/notes/{id}` | `DELETE, GET, PATCH, PUT` |
| `/api/notes/{id}/restore` | `POST` |
| `/api/tags` | `GET` |
| `/api/render` | `POST` |
| `/api/test/clock` | `POST` |

`{id}` is `0` or a decimal number without leading zeros (otherwise the path is unknown); a valid id that does not exist is
`404 not_found`. Note ids start at 1, increase by one per created note and are **never reused** (also not after deletion or
restart). `GET /` and the files it needs are served by the app (any paths below `/static/`).

**Check order:** route (404/405) -> note lookup (`404 not_found`; deleted notes do not exist, except for `restore`)
-> body not valid JSON or not an object -> `400 invalid_json` -> field validation -> `422 validation_failed` -> version
conflict (409) / undo state (410).

Error body: `{"error": {"code": "<code>", "message": "<text>"}}` (the message is never compared) plus extra fields named
below. Validation error:
`{"error": {"code": "validation_failed", "message": "...", "fields": [{"field": "<name>", "code": "<code>"}, ...]}}`,
every invalid field once, in the order of the field list of the endpoint, then unknown fields sorted alphabetically with
code `unknown_field`. Codes (first applicable): `required` (missing or `null` for a required field), `wrong_type`
(JSON type wrong, also `null` for an optional field; integers are JSON numbers without fraction that are not booleans),
`too_long` (string longer than the limit, counted in Unicode code points; for `tags`: more than 10 elements),
`invalid_value`.

**Note object:** `{"id", "title", "body", "html", "tags", "pinned", "archived", "version", "created_at", "updated_at"}`;
`html` is the markdown rendering of `body` (section 3), `tags` are sorted ascending, `version` starts at 1.

**Tags.** A tag in a request is normalized: `strip()` then `lower()` (Python); the result must match
`[a-z0-9][a-z0-9-]{0,19}`, else `invalid_value` for the field `tags` (an element that is not a string is also
`invalid_value`). Duplicates after normalization are merged; stored tags are sorted ascending.

- `GET /api/notes?q=&tag=&archived=` -> `200 {"items": [note...]}`. `archived`: `0` (default, only not archived), `1` (only
  archived), `all`; anything else -> `422` with `[{"field": "archived", "code": "invalid_value"}]` (checked first). `tag`
  (optional): normalized like a tag, the note must contain it. `q`: search rules below. Order: pinned notes first, then
  `updated_at` descending, then `id` descending. No pagination. Query values are decoded as
  `application/x-www-form-urlencoded`; the first occurrence of a repeated name counts; empty `q` means no search.
- `POST /api/notes` fields (all optional, in this order): `title` string max 100 (default `""`), `body` string max 20000
  (default `""`), `tags` array of strings (default `[]`). -> `201` note object.
- `GET /api/notes/{id}` -> `200` note.
- `PUT /api/notes/{id}` fields: `title`, `body`, `tags` (as above, optional: a missing field keeps its value) and `version`
  (**required** integer). Order: title, body, tags, version. If `version` is not the current version ->
  `409 version_conflict` with the extra field `"current": <the current note object>`. Otherwise the note is updated, `version`
  increases by one (also when nothing changed) and `updated_at` is now. -> `200` note.
- `PATCH /api/notes/{id}` fields: `pinned` (boolean), `archived` (boolean), `version` (optional integer), all optional, in
  this order. A given `version` that is not current -> `409 version_conflict` (with `current`). If at least one of
  `pinned`/`archived` really changes, `version` increases by one; `updated_at` is **not** changed by PATCH. -> `200` note.
- `DELETE /api/notes/{id}` -> `200 {"id": <id>, "undo_until": "<now + 10 s>"}`. The note disappears from every endpoint. The
  app remembers exactly one *undo slot*: the id and deletion time of the most recent delete (a new delete overwrites it).
- `POST /api/notes/{id}/restore` (no body needed): the note must exist and be deleted, else `404 not_found`. It is restored
  (`200` note, unchanged `version`, `created_at`, `updated_at`) if the undo slot holds this id **and** `now - deletion time <
  10` seconds (so exactly 10 seconds is too late); a successful restore empties the slot. Otherwise
  `410 undo_expired`.
- `GET /api/tags?prefix=` -> `200 {"items": [{"tag", "count"}]}`: for the notes that are not deleted (archived ones count), the
  number of notes per tag, restricted to tags that start with `prefix.strip().lower()` (missing prefix = all), ordered by
  count descending then tag ascending, at most 8 items.
- `POST /api/render` `{"markdown": <required string, max 20000>}` -> `200 {"html": "<rendering>"}`.

**Search rules (`q`).** Split `q` into terms with this algorithm (`isspace` is Python's `str.isspace`):
```
i = 0
while i < len(q):
    if q[i].isspace(): i += 1; continue
    negate = q[i] == '-' and i + 1 < len(q) and not q[i+1].isspace()
    if negate: i += 1
    if q[i] == '"':                       # phrase: up to the next '"' (or to the end when there is none)
        j = q.find('"', i + 1)
        text, i = (q[i+1:], len(q)) if j == -1 else (q[i+1:j], j + 1)
        quoted = True
    else:                                 # word: up to the next whitespace character
        j = i; while j < len(q) and not q[j].isspace(): j += 1
        text, i, quoted = q[i:j], j, False
    if text != '': terms.append((negate, quoted, text))
```
A note matches if for every term `hit != negate`, where for a term that is not quoted, starts with `#` and has at least two
characters `hit` means "`text[1:]`, normalized like a tag, is one of the note's tags"; for every other term `hit` means
`text.casefold()` is a substring of `title.casefold()` or of `body.casefold()`. (No terms: everything matches. A lone `-`
is the word `-`; `-"` negates the empty phrase, which is skipped.) Tags are not searched as text.

## 3. Markdown rendering (exact)

`render(source)` returns a string. Normalize `\r\n` and `\r` to `\n`, split into lines and process them top to bottom. Output
blocks are joined with `\n` (no trailing newline; empty input -> empty string).

Escaping used everywhere: `&`->`&amp;`, `<`->`&lt;`, `>`->`&gt;`, `"`->`&quot;`, `'`->`&#x27;`.

Line classes, tested in this order for every line:
1. **blank**: only spaces/tabs/whitespace (`line.strip() == ''`): ends the current paragraph or list.
2. **fence**: the line *starts* with three backticks (column 0). `info = line[3:].strip()`. The block takes all following
   lines up to (excluding) the first line whose `rstrip()` equals exactly three backticks, or to the end of the input;
   that closing line is consumed. Output `<pre><code>` + escaped content lines joined with `\n` + `</code></pre>`; if `info`
   fully matches `[A-Za-z0-9_+-]+` the opening tag is `<pre><code class="language-INFO">`. A fence interrupts a paragraph or list.
3. **heading**: `line.rstrip()` fully matches `(#{1,6}) +(\S.*)`: output `<hN>` + inline(text stripped) + `</hN>` with N the number
   of `#`.
4. **bullet item**: `line.rstrip()` fully matches `[-*] +(\S.*)`; **numbered item**: fully matches `[0-9]+\. +(\S.*)`. The item
   text is group 1 stripped. Consecutive items of the same kind form one list `<ul>`/`<ol>` containing
   `<li>` + inline(text) + `</li>` without whitespace between the tags; an item of the other kind starts a new list.
5. otherwise **text**: consecutive text lines form a paragraph `<p>` + inline(lines stripped and joined with `\n`) + `</p>`. A
   non-text line (blank, fence, heading, list item) ends the paragraph; a text line ends a list.

**inline(s)** scans `s` from `i = 0` and applies the first matching rule at `i` (`links` is true unless stated):
1. `` ` ``: let `j = s.find('`', i+1)`; if `j > i+1`: output `<code>` + escaped `s[i+1:j]` + `</code>`, continue at `j+1`. Else rule 8.
2. `**`: let `j = s.find('**', i+2)`; if `j > i+2`: `<strong>` + inline(`s[i+2:j]`) + `</strong>`, continue at `j+2`. Otherwise output the two
   characters `**` literally and continue at `i+2`.
3. `*`: `j = s.find('*', i+1)`; if `j > i+1`: `<em>` + inline(`s[i+1:j]`) + `</em>`, continue at `j+1`. Else rule 8.
4. `_`: `j = s.find('_', i+1)`; applies only if `j > i+1`, and (`i == 0` or `s[i-1]` is not alphanumeric) and (`j+1 == len(s)` or `s[j+1]` is not
   alphanumeric) (`str.isalnum`): `<em>` + inline(`s[i+1:j]`) + `</em>`, continue at `j+1`. Else rule 8.
5. `[` (only when `links`): `j = s.find(']', i+1)`; applies if `j > i+1`, `s[j+1] == '('`, there is a `k = s.find(')', j+2)`, the
   url `s[j+2:k]` is non-empty, contains no whitespace character and starts with `http://`, `https://`, or with `/` but not `//`: output
   `<a href="` + escaped url + `" rel="noopener noreferrer">` + inline(`s[i+1:j]`, links=false) + `</a>`, continue at `k+1`. Else rule 8.
6. (nothing else)
8. any other character (or a failed rule): output its escaped form and continue at `i+1`.

Inner text is rendered with the same function (so `*a **b** c*` renders as three separate `<em>` pieces, because the first rule that
matches at each position wins and `*` closes at the first following `*`). Examples:

| markdown | html |
|---|---|
| `# Hi *there*` | `<h1>Hi <em>there</em></h1>` |
| `a **b** _c_ snake_case` | `<p>a <strong>b</strong> <em>c</em> snake_case</p>` |
| `[x](http://a.b/?q=1&r=2)` | `<p><a href="http://a.b/?q=1&amp;r=2" rel="noopener noreferrer">x</a></p>` |
| `[x](javascript:alert(1))` | `<p>[x](javascript:alert(1))</p>` |
| `- a\n- b\n1. c` | `<ul><li>a</li><li>b</li></ul>\n<ol><li>c</li></ol>` |
| ```` ```py\nx < 1\n``` ```` | `<pre><code class="language-py">x &lt; 1</code></pre>` |
| `**open` | `<p>**open</p>` |
| `` `a*b*c` `` | `<p><code>a*b*c</code></p>` |
| `it's "q"` | `<p>it&#x27;s &quot;q&quot;</p>` |

## 4. Browser UI

`GET /` serves one page (title `Notes`). Do not use alerts or `confirm` dialogs. All elements below must exist exactly
as described; the evaluation reads the DOM through them. State changes happen only through the actions listed (no polling,
no live synchronisation between tabs: a tab's list changes only when that tab refreshes it).

**Layout and names**
- `<input>` with accessible name **Search notes** (role `searchbox`); checkbox with accessible name **Show archived**; button
  **New note**.
- `data-testid="note-count"`: text `N notes` (`1 note` when N = 1) for the displayed items. `data-testid="empty-state"`: visible
  (text `No notes`) exactly when the list is empty, not visible otherwise.
- `data-testid="note-list"` contains one `data-testid="note-item"` per displayed note, in the server order, each with the
  attributes `data-note-id` (id), `data-version`, `data-pinned` (`true`/`false`) and `aria-selected` (`true`/`false`). Inside:
  `data-testid="note-title"` (the title, or `Untitled` when empty), one `data-testid="note-tag"` per tag (text = tag, order of the
  note), and four buttons in this order: **Pin** (**Unpin** when pinned), **Archive** (**Unarchive** when archived), **Edit**,
  **Delete** (accessible names exactly these words).
- Editor: a `<form>` with `data-testid="editor"`, accessible name **Note editor**, attributes `data-note-id` (empty string for a
  new note) and `data-version` (the version of the loaded note, empty for a new note). Fields: text input **Title**, textarea **Body**,
  text input **Tags** (comma separated), buttons **Save** (submit) and **Cancel**. `data-testid="preview"` inside the form shows
  the markdown rendering of the body (section 3, exactly the `html` the API would return, inserted as HTML). Only one editor exists at
  a time.
- `data-testid="form-error"` (`role="alert"`, inside the editor): `Invalid fields: ` + the names of the invalid fields from the
  422 response joined by `, `.
- `data-testid="conflict-banner"` (`role="alert"`, inside the editor): a `<span>` with the text `This note was changed
  elsewhere.` and two buttons **Reload latest** and **Overwrite**.
- Tag suggestions: `<ul role="listbox" aria-label="Tag suggestions" data-testid="tag-suggestions">` with `<li role="option">`
  (text = the tag only) inside the editor, `aria-selected="true"` on the active option; the list element exists only while there
  is at least one option.
- Toast: `data-testid="toast"` with `role="status"`, containing `data-testid="toast-message"` (text `Note deleted`) and a button
  **Undo**. At most one toast exists.

**Behaviour**
- *List.* On load and after each action marked "refresh" the tab fetches `GET /api/notes?archived=<0|1>&q=<search text>` (checkbox
  checked = `1`; `q` omitted when empty) and shows the result. Typing in the search box (every `input` event) refreshes immediately.
  Toggling the checkbox refreshes. The selection (below) is kept if the note is still in the list, otherwise cleared.
- *New / edit.* **New note** (or key `n`) opens an empty editor (fields empty, preview empty) and discards a draft that was open.
  **Edit** (or key `e`) fetches `GET /api/notes/{id}` and opens the editor filled with title, body, `tags.join(", ")`, the note's `html`
  as preview and its `version`; if the fetch is not 200 the list is refreshed instead. Typing in **Body** updates the preview with
  `POST /api/render`.
- *Save* (button, or `Control+Enter` anywhere while the editor is open, or submitting the form): first removes a shown
  `form-error`; sends the title, the body and the tags (the Tags text split at commas, every part stripped, empty parts dropped):
  `POST /api/notes` for a new note, `PUT /api/notes/{id}` with the editor's version otherwise. 200/201: the editor closes and the list
  refreshes. 422: `form-error` is shown, the editor stays. 404 (the note was deleted elsewhere): the editor closes and the list
  refreshes. 409: see conflict.
- *Cancel* (or `Escape` while the editor is open and no suggestion list exists) closes the editor without asking.
- *Conflict.* On `409 version_conflict` the editor stays open with the user's text, and exactly one conflict banner is shown (a
  previous banner is replaced); the `current` note of the response is remembered. **Reload latest** replaces title, body and tags
  (`tags.join(", ")`) with the remembered note, sets the editor's `data-version` to its version, renders its `html` in the preview and
  removes the banner. **Overwrite** removes the banner, takes the remembered note's version as the editor's version and performs the
  Save steps again with the current field contents.
- *Pin/Archive buttons* send `PATCH /api/notes/{id}` with `{"pinned": !pinned}` (or `archived`) and `"version"` = the `data-version` the
  item shows; whatever the outcome, the list refreshes afterwards (a stale version therefore only refreshes).
- *Delete* sends `DELETE`; if the open editor belongs to that note it closes; the list refreshes; if the response was 200 a
  toast replaces any existing one and a 10 000 ms timer (`setTimeout`) removes it again (a new toast cancels the old timer). **Undo**
  sends `POST /api/notes/{id}/restore`, removes the toast and refreshes the list, whatever the outcome.
- *Tag suggestions.* On every `input` event of **Tags**: let `fragment` be the text after the last comma, stripped and lower-cased, and
  `present` the other comma-separated parts, stripped and lower-cased. With an empty fragment there are no suggestions. Otherwise fetch
  `GET /api/tags?prefix=<fragment>` and offer the returned tags that are not in `present` (server order). Choosing an option (mouse click
  or **Enter** while it is active) replaces the fragment: the text up to and including the last comma stays, followed by a single space if
  that text is not empty, then the tag and `, `; the list disappears and the Tags input keeps the focus. **ArrowDown/ArrowUp** in the Tags
  input (only while the list exists) move the active option (ArrowDown from nothing activates the first, the index is clamped to
  the list; ArrowUp never goes below the first); **Escape** with a list present only closes the list.
- *Selection and shortcuts.* Clicking an item's title selects it (`aria-selected="true"`, only one). Shortcuts work only while no editor
  is open, when no modifier key is held, and when the focused element is not an `input`, `textarea` or `select` (the checkbox is an
  input): `n` new note, `/` focuses the search box (the key is not typed), `j` selects the next item (the first when nothing is selected, the
  last item stays selected), `k` the previous (the first when nothing is selected, the first item stays), `e` edit the selected note, `p`
  pin/unpin the selected note, `d` delete the selected note (like the buttons). Nothing happens if no item is selected (or the list is empty).
  `Control+Enter` and `Escape` work while an editor is open as described above.
- *Reload.* A page reload shows the persisted state with an empty search box, unchecked checkbox, no selection, no editor and no
  toast.

The tests never rely on animations, scrolling or focus rings. Observable focus: after `/` the search box is the active element.
