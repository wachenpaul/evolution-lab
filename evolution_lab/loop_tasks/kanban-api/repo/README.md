# kanban

A small kanban REST API written with the Python standard library only.

    python -m kanban --port 8080 --data-dir ./data

Status: routing skeleton, registration, login and a minimal board list exist. Everything is stored in memory,
most routes are missing and several rules of the specification are not implemented yet. See the task statement.

Layout: `kanban/server.py` (HTTP and routing), `kanban/service.py` (logic), `kanban/validation.py`, `kanban/errors.py`.
