# Task: audit the users of a JavaScript admin dashboard

The repository contains `site/`, a development copy of the "Orbit Admin" dashboard (Python standard library,
`python site/server.py --port 8002`, sign in as `auditor` / `audit-pass`), and the entry point `audit.py`:

    python audit.py --base-url http://127.0.0.1:PORT --criteria criteria.json --out audit.json

The script signs in, finds **all users that match the audit criteria** and writes a report (Playwright for
Python, sync API, Chromium). The evaluation starts **hidden variants of the dashboard** on a free loopback port
and runs your script against each one (up to 140 seconds per run, no internet, standard library and Playwright
only). The report is compared exactly with what follows from the variant's data. The internal API is private
(it only answers the page's own requests and the session); work through the UI.

## Input file

```json
{"username": "au123", "password": "p4f2a1",
 "criteria": {"roles": ["editor", "admin"], "statuses": null, "inactive_days": 90,
              "mfa_enabled": false, "api_key_created_by_other": true}}
```

Every criterion may be `null` (not applied). A user matches if **all** non-null criteria hold:

* `roles`: the user's role is one of the listed roles (`admin`, `editor`, `viewer`, `billing`, `support`).
* `statuses`: the user's status is one of the listed statuses (`active`, `suspended`, `invited`).
* `inactive_days` (integer X): the user is *inactive*: they never logged in (`Never` in the table), or the
  **UTC calendar date** of their last login is **more than X days** before the dashboard's "data as of" date.
  Example: as-of `2026-03-01`, X = 30: a last login at `2026-01-30T23:59:59Z` is exactly 30 days before and is
  **not** inactive; `2026-01-29T00:00:01Z` is inactive. The date to compare with is the one the dashboard shows,
  not today's date (it is in the past and differs per variant).
* `mfa_enabled`: the user's two-factor status (Security tab) equals the given boolean.
* `api_key_created_by_other`: `true`: the user has at least one **active** API key whose creation event in the
  activity log has an actor different from the user's own username; `false`: the user has no such key. Revoked
  keys never count. Keys are matched to their creation event by key id.

## What differs between variants, and what stays stable

May change: the users and their number (about 30 to 140), page size of the user table, page size of the activity
log, delays (some responses are slow), class names, DOM nesting depth, the names of the query parameters the
page puts into its own URL (do not rely on URL parameters), the time zone in which the page displays dates,
whether the session expires after N requests, whether requests are rate limited, the internal API.

Stable (the contract; everything else may change):

* Routes: `/login` (a form with a hidden `csrf_token`; fields labelled `Username` and `Password`, button
  `Sign in`), `/` (dashboard), `/users` (table), `/users/<id>` (detail page; `<id>` is the value of
  `data-user-id` of the table row), and `/users/<id>/activity` (the frame content of the Activity tab).
* **Session timeout:** after N authenticated requests (pages and API requests count) the session ends. The next
  request is redirected to `/login` (data requests make the page navigate there). After signing in again the
  site returns to the requested page, but nothing else (selected tab, loaded items) is restored.
* **Rate limit:** when the page sends data requests too quickly, the server answers HTTP 429 with `Retry-After`.
  The page then shows `[data-testid="rate-limit-toast"]` (role `status`) with the attribute `data-retry-after` (whole
  seconds) and a button `Retry`. The request is only repeated when you click `Retry`; clicking before the time has
  passed gets another 429. The toast may appear on the main page or inside the activity frame.
* Dashboard: `[data-testid="as-of-date"]` shows the "data as of" date as `YYYY-MM-DD` (it has `aria-busy="true"`
  while loading); `[data-testid="stat-users"]` shows the total number of users.
* Users table: `role="table"` named `Users` (`aria-busy="true"` while loading). Each user is a
  `[data-testid="user-row"]` with the attribute `data-user-id` and the cells `cell-username`, `cell-email`,
  `cell-role`, `cell-status` and `cell-last-login`, plus a link `user-link` (display name) to the detail page. The
  last login is a `<time datetime="YYYY-MM-DDTHH:MM:SSZ">` element (always UTC); users who never logged in show
  the text `Never` and have no `datetime`. The visible text of every date is formatted in the variant's display
  time zone and is not suitable for parsing.
* Table controls: a searchbox named `Search users` (applies after a short pause); two custom comboboxes named
  `Role` and `Status` (a button with `role="combobox"` that opens a `role="listbox"` of `role="option"` items;
  options `Any role`, `Admin`, `Editor`, `Viewer`, `Billing`, `Support` and `Any status`, `Active`, `Suspended`,
  `Invited`); sort buttons `Sort by Name`, `Sort by Email`, `Sort by Role`, `Sort by Status`, `Sort by Last login`
  (clicking again reverses); `Previous page` and `Next page` buttons (disabled when not possible);
  `[data-testid="page-info"]` reading `Page X of Y`, `[data-testid="result-count"]` reading `N users` for the current
  filters. Filtering, sorting and paging happen on the server; the table shows only one page. Changing a filter
  returns to page 1. Using the filters is optional.
* Detail page: `[data-testid="user-name"]`, a `tablist` named `User sections` with the tabs `Profile`, `Security`,
  `API keys`, `Activity`. The `tabpanel` has `aria-busy="true"` while its content loads. Profile has
  `profile-username`, `profile-email`, `profile-role`, `profile-status`, `profile-last-login`, `profile-created`.
  Security has `[data-testid="mfa-status"]` with the text `Enabled` or `Disabled` (the authoritative two-factor
  status; log entries about two-factor changes are history only). API keys lists `[data-testid="key-row"]`
  rows with `key-id`, `key-name`, `key-status` (`Active` or `Revoked`) and `key-created` (a `<time datetime>`),
  or `[data-testid="no-keys"]`. Activity contains an `<iframe title="Activity log">`.
* Activity log (inside the frame): newest events first, `[data-testid="log-entry"]` rows with `log-time`
  (`<time datetime>`, UTC), `log-actor` (a username), `log-action` and `log-detail`. Only a part of the log is
  loaded; the button `Load older events` loads the next part; `[data-testid="log-end"]` is visible once the whole log
  is shown. Key creation is the action `api_key.created` with the detail text `Created API key <key id> (<key name>)`; its
  actor created the key. `api_key.revoked`, logins, role changes and other events are also logged.

## Output

`audit.json`:

```json
{"as_of": "2026-03-01", "total_users": 60,
 "matches": [{"id": "u-0a1b2", "name": "Anna Schmidt", "username": "anna.schmidt", "email": "anna.schmidt@acme.example",
              "role": "editor", "status": "active", "last_login": "2026-01-02T08:30:00Z", "mfa_enabled": false,
              "api_keys": [{"id": "ak_93f1", "name": "CI deploy", "status": "active",
                            "created_at": "2025-06-01T10:11:12Z", "created_by": "admin.jdoe"}]}]}
```

* `as_of`: the dashboard's date; `total_users`: the total number of users in the directory (all of them,
  independent of the criteria).
* `matches`: the matching users **sorted by `id`** (string order). `last_login` is the UTC timestamp from the table
  or `null` for users who never logged in. `mfa_enabled` is a boolean from the Security tab.
* `api_keys`: **all** keys of the user (also revoked ones), sorted by key id; `status` is `active` or `revoked`;
  `created_at` is the `datetime` of the key's `key-created`; `created_by` is the actor of the key's `api_key.created` event.
* An empty result is `"matches": []`. Exit code 0.

For failing validation cases the report names the groups of differences (missing or extra users, differing
fields of reported users such as `mfa_enabled`, `api_keys.created_by`, `last_login`).
