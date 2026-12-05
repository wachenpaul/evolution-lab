# Admin dashboard audit

`site/` holds a development copy of the "Orbit Admin" dashboard: `python site/server.py --port 8002`
(sign in as `auditor` / `audit-pass`). `audit.py` must produce an audit report; see the task statement.

    python audit.py --base-url http://127.0.0.1:8002 --criteria criteria.json --out audit.json

`audit/cli.py` is done, `audit/criteria.py` is a first draft, `audit/dashboard.py` is the TODO.
