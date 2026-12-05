# URL shortener with analytics and an admin page

Finish the Python package `shortener` in this repository so that `python -m shortener ...` runs an HTTP service with the
behaviour below. Use only the Python 3.13 standard library (plus `pytest` for tests). The service is checked by black-box
HTTP requests (and, for `/admin`, by a Chromium browser driven by Playwright). Everything not listed here is unspecified
and not checked. Where this text gives an exact string, header, status code or number, it is checked exactly.

## Process

```
python -m shortener --port P --data-dir DIR --admin-token T [--rate-limit N] [--rate-window S]
```

* Listen on `127.0.0.1:P`. `--rate-limit` defaults to 10 and `--rate-window` (seconds) to 60.
* All state (links, clicks, rate-limit counters, id counter) lives under `DIR` and must survive both `SIGTERM` and
  `SIGKILL` of the process: every response with a 2xx/3xx status that reports a change is only sent after the change is
  durable. The service is restarted on the same `DIR` (possibly on another port) and must continue seamlessly.
* The service may be started with an arbitrary `TZ` environment variable. All times in this specification are UTC.
* The service must handle concurrent requests without corrupting state.

### Clock

A request may carry the header `X-Test-Now: YYYY-MM-DDTHH:MM:SSZ`. When present and well formed, "now" for that request is
that instant (whole seconds); otherwise "now" is the real clock. Timestamps are always written as `YYYY-MM-DDTHH:MM:SSZ`.

## General HTTP rules

* JSON responses use `Content-Type: application/json; charset=utf-8` and a `Content-Length`. Errors have the shape
  `{"error": {"code": "<code>", "message": "<free text>", ...}}`. Only `code` (and the `fields` list where documented) is
  checked; `message` is free text.
* A path that matches no route below (including paths that are not a valid short code) gets `404` with code `not_found`.
  A known route requested with a wrong method gets `405` with code `method_not_allowed` and an `Allow` header listing the
  allowed methods in alphabetical order separated by `, ` (for example `GET, POST`). Both answers are produced before
  authentication and rate limiting and carry no `X-RateLimit-*` headers.
* Routes: `GET /health` (`200 {"status": "ok"}`, no auth); `GET, POST /api/links`; `DELETE, GET, PATCH /api/links/{code}`;
  `GET /api/links/{code}/stats`; `GET /api/links/{code}/clicks.csv`; `GET /api/admin/links`; `GET /admin`;
  `GET /admin.js`; `GET, HEAD /{code}`. A `{code}` path segment matches `[A-Za-z0-9_-]{3,32}`.

## Authentication and ownership

Every `/api/` request needs `Authorization: Bearer <token>`. The scheme word is case-insensitive, followed by exactly one
space and a token matching `[A-Za-z0-9_-]{8,64}`. Anything else gives `401` code `unauthorized` with the header
`WWW-Authenticate: Bearer` (and no rate-limit headers). Any well-formed token is a valid identity: there is no
registration. A link belongs to the token that created it. A token can only see and change its own links; asking for a
link of another token gives `404 not_found` exactly as for a missing link. The token given with `--admin-token` (the
"admin token") can access every link through the `/api/links/{code}...` routes and is the only token allowed to call
`GET /api/admin/links` (other tokens get `403` code `forbidden`).

Short codes are matched case-insensitively everywhere (`Foo`, `foo` and `FOO` are the same link), but a code keeps the
spelling it was created with in responses.

## Rate limiting

Fixed windows aligned to the Unix epoch: the window of an instant `t` is `floor(t / S)` and ends (resets) at
`(floor(t / S) + 1) * S` as a Unix timestamp. Each token (except the admin token, which is not limited and gets no
rate-limit headers) may make `N` requests per window. Every `/api/` request that passed authentication counts, whatever
its outcome (including 404, 409, 422). Counters are per token and persist across restarts.

* A request that is within the limit gets the headers `X-RateLimit-Limit: N`, `X-RateLimit-Remaining: <N minus the number
  of counted requests in this window including this one>` and `X-RateLimit-Reset: <reset timestamp>`; this holds for
  success and error responses alike.
* A request over the limit is not counted. It gets `429` code `rate_limited`, the same three headers (with `Remaining: 0`)
  and `Retry-After: <reset timestamp minus now>` (whole seconds, at least 1).
* Redirects, `/health`, `/admin` and `/admin.js` are neither limited nor counted.

Request handling order for `/api/` routes: route/method (404/405) -> authentication (401) -> rate limit (429) -> link
lookup and ownership (404/403) -> body parsing (400/422) -> conflict (409) -> effect.

## Links

A link has: `code`, `short_url` (`http://<value of the request's Host header>/<code>`), `url` (the normalized target),
`permanent` (bool), `created_at`, `expires_at` (timestamp or `null`), `disabled` (bool), `status` and `clicks`
(number of recorded clicks). `status` is `disabled` if `disabled` is true, else `expired` if `expires_at` is not null and
now >= `expires_at`, else `active`. Responses show exactly these nine fields.

### POST /api/links

Body: a JSON object (anything else, including invalid JSON and an empty body, gives `400` code `invalid_json`). Fields:

| field | rules |
|---|---|
| `url` | required, string. Must normalize successfully (below). |
| `alias` | optional, string or `null` (= absent). 3 to 32 characters, matching `[A-Za-z0-9][A-Za-z0-9_-]*`, and (compared case-insensitively) not one of the reserved words `api admin static health login links robots favicon`. |
| `expires_at` | optional, string or `null` (= never). Strict format `YYYY-MM-DDTHH:MM:SSZ`, a real calendar date and time, and strictly later than now. |
| `permanent` | optional boolean, default `false`. |

Any other field is rejected. Validation failures give `422`, code `validation_failed` and a list `fields` of
`{"field": "<name>", "code": "<reason>"}` objects, one per offending field, ordered as the table above and then unknown
fields in alphabetical order. Reasons: `required` (missing or `null`), `wrong_type` (wrong JSON type; also `null` for
`permanent`), `too_long` (alias over 32 characters, url over 2048 characters, see below), `too_short` (alias under 3
characters), `reserved` (alias is a reserved word), `invalid_value` (everything else), `unknown_field`. For `alias`, length is checked
first (`too_short`/`too_long`), then the character pattern (`invalid_value`), then the reserved words (`reserved`).

If the alias is already used by any link of any token (case-insensitive) the answer is `409` code `alias_taken`. Without an
alias the service generates a code: exactly 7 characters from the alphabet `23456789abcdefghjkmnpqrstuvwxyz`, unique among
all existing links (case-insensitive) and not a reserved word. Success: `201`, header `Location: /api/links/<code>` and
the link as body.

### URL normalization

The same rules decide validity and the stored `url`. Input is processed in this order:

1. Leading and trailing whitespace (as removed by Python's `str.strip()`) is removed. If more than 2048 characters remain
   the error is `too_long`. Every other failure below is `invalid_value`.
2. The text must not contain any character U+0000..U+0020 or U+007F.
3. It must start with `http://` or `https://` (scheme compared case-insensitively; stored in lower case).
4. Everything from the first `#` is dropped (the fragment).
5. The authority is the text up to the first `/` or `?` (or the end). It must not be empty and must not contain `@`, `[`
   or `]`.
6. If the authority contains `:`, the text after the last `:` is the port: 1 to 5 ASCII digits with a value from 1 to
   65535 (leading zeros allowed), otherwise invalid. A port equal to the scheme default (80 for http, 443 for https) is
   dropped; any other port is kept in decimal without leading zeros.
7. The host (the authority without the port) must be pure ASCII, else invalid. It is lower-cased and one trailing `.` is
   removed. Then: it is at most 253 characters; it consists of dot-separated labels of 1 to 63 characters from
   `[a-z0-9-]`, not starting or ending with `-`. If all labels are digits only, it must be a dotted-quad IPv4 address
   (exactly 4 labels, each 0-255 without leading zeros, except `0` itself). Otherwise the last label must not be digits
   only, and the host must contain a `.` or be exactly `localhost`.
8. The rest (starting at the first `/` or `?`, or empty) is split at its first `?` into path and query. An empty path
   becomes `/`.
9. Percent-normalization is applied to path and query separately: a `%` must be followed by two hex digits (else
   invalid); an escape that denotes an unreserved character (`A-Z a-z 0-9 - . _ ~`) is replaced by that character, every
   other escape is kept with upper-case hex digits. A literal character is kept if it is unreserved or one of
   `! $ & ' ( ) * + , ; = : @ / ?`; every other literal character (for example `"`, `<`, `>`, `\`, `^`, `` ` ``, `{`, `|`,
   `}`, `[`, `]`, `%` handled above, and all non-ASCII characters) is replaced by the percent-escapes of its UTF-8 bytes
   with upper-case hex digits.
10. Dot segments are removed from the (already normalized) path: the path is split on `/`; a segment `.` is dropped; a
    segment `..` drops the previous kept segment if there is one (at the root it is ignored); if the last segment is `.` or
    `..` the path ends with `/`. Empty segments (`//`) are kept.
11. The query is split on `&`. Empty parts and parts whose name (the text before the first `=`, compared
    case-insensitively after step 9) starts with `utm_` are dropped. The remaining parts keep their order and are joined with
    `&`. If nothing remains, the `?` is dropped too.

Result: `scheme://host[:port]path[?query]`. Examples:

| input | normalized |
|---|---|
| `HTTP://Example.COM:80/a/./b/../c?utm_source=x&a=1&&B=%7e#frag` | `http://example.com/a/c?a=1&B=~` |
| `https://example.com` | `https://example.com/` |
| `http://a.b?x=[1]` | `http://a.b/?x=%5B1%5D` |
| `  https://EXAMPLE.org./%e2%82%AC/%2e%2E/x  ` | `https://example.org/x` |
| `http://example.com:0080/p%2fq?%75tm_a=1` | `http://example.com/p%2Fq` |
| `http://1.2.3.4:8080/x y` | invalid (inner space) |
| `ftp://example.com/`, `http://user@example.com/`, `http://example.com:70000/`, `http://localhost.:80`, `http://exa_mple.com/`, `http://example/` | invalid, except `http://localhost.:80` which gives `http://localhost/` |

### GET /api/links

Own links in creation order. Query: `limit` 1..100 (default 20); `cursor`. Response `{"items": [...], "next_cursor": ...}`.
Every link receives an integer id when it is created: ids are 1, 2, 3, ... in creation order across all tokens and are
never reused (not even after deletion; failed creations do not use an id). `next_cursor` is `null` when there are no
more links after the returned page, otherwise the string `c<id>` of the last returned link. A `cursor` of the form
`c<id>` (`c` then a decimal integer without leading zeros, 0 allowed) returns the own links with an id greater than
`<id>`, even if that link has since been deleted. Any other cursor gives `400` code `invalid_cursor`. This check comes
first; then `limit`: a value that is not a decimal integer (optional `-`, no `+`, no leading zeros) gives `422`
`validation_failed` with field `limit`, reason `wrong_type`; an integer outside 1..100 gives reason `out_of_range`.
If a query parameter is repeated, the first occurrence counts.

### GET, PATCH, DELETE /api/links/{code}

`GET` returns the link. `DELETE` removes the link and its clicks and answers `204` with an empty body; afterwards the code
may be used again. `PATCH` takes a JSON object (validation as for POST, after the lookup) with the optional fields
`disabled` (bool), `permanent` (bool) and `expires_at` (as for POST: future timestamp, or `null` to remove the expiry);
unknown fields are rejected with `unknown_field`, `null` for a boolean is `wrong_type`. Problems are listed in the
order `disabled`, `expires_at`, `permanent`, then unknown fields alphabetically. Missing fields stay unchanged
and `{}` is valid. Answer `200` with the link.

## Redirects

`GET /{code}` and `HEAD /{code}` (no authentication). Unknown or disabled: `404` `not_found`. Otherwise, if
now >= `expires_at`: `410` code `link_expired`. Otherwise `301` for a permanent link and `302` for the others, with
`Location: <stored url>` and an empty body, and `Cache-Control: public, max-age=86400` (permanent) or `Cache-Control:
no-store` (others). A `GET` that redirects records one click (with the request's now); `HEAD` records nothing; errors
record nothing.

For each click the service stores the raw `Referer` header value (empty if absent), the *referrer host* and the *user
agent class*:

* Referrer host: `(direct)` if the header is absent or empty. Otherwise, if it starts (case-insensitively) with `http://`
  or `https://`, take the text up to the first `/`, `?` or `#`, drop everything up to and including its last `@`, drop a
  trailing `:` followed by zero or more digits, and lower-case the rest; if that is empty or the header does not start
  with such a scheme the host is `(unknown)`.
* User agent class (case-insensitive substring tests on the `User-Agent` header, first match wins): `bot` if it contains
  `bot`, `crawler`, `spider`, `slurp`, `curl` or `wget`; else `mobile` if it contains `iphone`, `ipad`, `android` or
  `mobile`; else `desktop` if it contains `mozilla`; else `other` (also when the header is absent).

## Analytics

`GET /api/links/{code}/stats?from=YYYY-MM-DD&to=YYYY-MM-DD` (both optional; the first occurrence of a repeated parameter
counts). Dates are UTC calendar days, inclusive. Defaults: `from` is the UTC date of `created_at`, `to` is the UTC date of
now. A date must be a real date in exactly `YYYY-MM-DD` form, otherwise `422` `validation_failed` with field `from` or
`to` and reason `invalid_value`; if both are given and `to` is before `from` the offending field is `to` (`invalid_value`);
a range of more than 366 days gives field `to`, reason `out_of_range`. Problems of `from` are listed before problems of
`to`. Response:

```
{"code": "<code>", "from": "<date>", "to": "<date>", "total": <clicks in range>,
 "by_day": [{"date": "<date>", "clicks": <n>}, ...],       // every day of the range, zero filled, ascending
 "by_referrer": [{"host": "<referrer host>", "clicks": <n>}, ...],   // clicks desc, then host ascending; only hosts with clicks
 "by_ua": {"bot": <n>, "mobile": <n>, "desktop": <n>, "other": <n>}}
```

A click belongs to the UTC day of its recorded time; only clicks in the range count.

### CSV export

`GET /api/links/{code}/clicks.csv` returns all clicks (no range), oldest first, with `Content-Type: text/csv; charset=utf-8`
and `Content-Disposition: attachment; filename="clicks-<code>.csv"`. Lines end with CRLF (including the last). The first
line is `timestamp,referrer_host,referrer,ua_class`; each click is `<timestamp>,<referrer host>,<raw referrer>,<ua class>`.
A field that starts with `=`, `+`, `-` or `@` gets a leading `'` first. Then a field containing `,`, `"`, CR or LF is
wrapped in double quotes with inner quotes doubled.

## Admin API

`GET /api/admin/links?sort=&order=` (admin token only) returns `{"items": [...], "total": <number of links>}` with every
link of every token. `sort` is one of `created_at` (default), `code` (compared by Unicode code points after converting to lower case), `url` (by code points), `clicks` (numeric),
`status` (by code points of the status word), and `created_at` (by timestamp); `order` is `asc` or `desc` (default `desc`). Other values give `422`
`validation_failed` with field `sort` / `order` and reason `invalid_value` (`sort` first). Links with equal sort keys
stay in ascending id order in both directions.

## Admin page

`GET /admin` serves a static HTML page (`Content-Type: text/html; charset=utf-8`, no authentication; it loads its script
from `/admin.js`). The page works in a real browser and exposes:

* a text/password input with the accessible name `Admin token` and a button named `Load` (pressing Enter in the input
  has the same effect). Loading requests `/api/admin/links` with that token. On `401`/`403` an element
  `[data-testid=admin-error]` shows `Access denied` (other failures: `Request failed`) and the table and total are
  hidden; on success the error is hidden.
* `[data-testid=total]`: `<n> links` (`1 link` for one, `0 links` for none).
* a table with column headers named `Code`, `URL`, `Status`, `Clicks`, `Created` (role `columnheader`, each containing a
  button with that name) and rows `[data-testid=link-row]` with the attribute `data-code`, five cells in that order
  (code, normalized url, status, clicks, `created_at`) and a sixth cell with the buttons `Disable` (or `Enable` when the
  link is disabled) and `Delete`.
* Initially (after the first load) rows are in the server's default order and every header has `aria-sort="none"`. Clicking
  a header button sorts by that column ascending (`aria-sort="ascending"`); clicking the same column again toggles between
  descending and ascending. Other headers show `aria-sort="none"`. The order is the one the admin API returns for that
  `sort`/`order`. Sorting before a successful load does nothing.
* `Disable`/`Enable` toggles the link through the API and refreshes the table. `Delete` asks `window.confirm("Delete
  <code>?")`; if accepted the link is deleted and the table refreshed, otherwise nothing happens.

## Working in this repository

`shortener/` contains a partial implementation; `tests/` holds a few visible tests that show the request/response style.
The hidden check exercises many more situations than the visible tests.
