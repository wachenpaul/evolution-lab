# Booking automation

`site/` holds a development copy of the studio's booking web app: `python site/server.py --port 8001`
(login in `site/config.json`, user `demo` / `demo-pass`). `book.py` must make every booking of a request file
through the web wizard; see the task statement.

    python book.py --base-url http://127.0.0.1:8001 --input requests.json --out codes.json

`booking/cli.py` is done, `booking/normalize.py` is a first draft, `booking/wizard.py` is the TODO.
