# notes

A small notes application (JSON API plus a browser UI) using only the Python standard library.

    python -m notes --port 8080 --data-dir ./data [--now 2030-01-01T00:00:00Z]

Status: a routing skeleton, in-memory notes, a tiny markdown renderer (paragraphs and bold only) and a one-form UI exist.
Persistence, versions, tags, search rules, undo and most of the UI are still missing. See the task statement.

Layout: `notes/server.py` (HTTP), `notes/service.py` (logic), `notes/markdown.py`, `notes/static/` (UI).
