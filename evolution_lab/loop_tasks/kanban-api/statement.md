# Kanban board REST API

Finish the kanban service in `/work/task` (package `kanban`, Python standard library only; `sqlite3`, `http.server`,
`asyncio`, `json`, ... are fine, no third-party packages). The starter has a routing skeleton, registration, login and
a minimal board list, keeps everything in memory and is missing most of the specification below. You may restructure
the code freely. The hidden evaluation starts your app, replays long scenarios of HTTP requests (many hundreds of
requests, valid and invalid, including restarts) and compares **every status code, every listed header and every
JSON body exactly** with the behaviour defined here. Read this document completely: exactness matters more than
features.

## 1. Process

- Start command: `python -m kanban --port PORT --data-dir DIR` with the repository as working directory. Listen on
  `127.0.0.1:PORT`. The port must accept connections within 10 seconds. `DIR` may not exist yet (create it).
- All state lives in `DIR` (use sqlite3). The evaluation stops the process with SIGTERM or SIGKILL and starts it again
  with the same `DIR` (and possibly another port). After the restart everything that was ever acknowledged with a
  response must still be there, including users, passwords, tokens, counters and the activity feed. Acknowledged
  writes must survive SIGKILL immediately after the response, so commit before you answer.
- Passwords must not be stored in plain text anywhere in `DIR`. The evaluation searches every file in `DIR` (including
  sqlite journal files) for the passwords it registered.
- **Clock:** every request carries the header `X-Test-Now: YYYY-MM-DDTHH:MM:SSZ` (UTC, whole seconds). That value is
  "now" for this request: use it for all timestamps and token expiry. Never use the real clock when the header is
  present (use the real clock only if it is absent). Time may stay equal between requests and may jump forward.
- Timestamps in responses use exactly the format `YYYY-MM-DDTHH:MM:SSZ`.
- Requests are sent one at a time. The server must nevertheless be a proper HTTP/1.1 server (Content-Length bodies).

## 2. Conventions

**JSON.** Request and response bodies are JSON objects (UTF-8). Request `Content-Type` is ignored. Responses with a
body have the header `Content-Type: application/json; charset=utf-8`; responses with status 204 or 304 have no body
and no `Content-Type`. Response bodies have no fields other than those listed in this document.

**Ids.** Users, boards, columns, cards and activity entries each have their own integer id sequence that starts at 1
and increases by one for every new row of that kind. **Ids are never reused**, not even after deletion of the newest
row and not after a restart (careful with sqlite `INTEGER PRIMARY KEY` without `AUTOINCREMENT`). In a path an id is
`0` or a decimal number without leading zeros; anything else (`01`, `-1`, `1.0`, `abc`, a trailing slash, ...) does
not match any route (404). A syntactically valid id that does not exist, however large (more than 64 bits is legal),
is a normal "not found".

**Routing order.** (1) unknown path -> `404 not_found`; (2) known path but unsupported method -> `405 method_not_allowed`
with header `Allow` listing the supported methods of that path in alphabetical order separated by `, ` (for example
`GET, POST`; `HEAD` and `OPTIONS` are not supported); this happens before authentication; then the steps of the
**check order** below.

**Errors.** Every error response has the body
`{"error": {"code": "<code>", "message": "<text>"}}` (the message is free text and never compared) plus the extra fields
named below. Codes are listed with their status.

**Check order** (the first failing step decides the response):
1. authentication -> 401
2. resources named in the path: board missing **or the caller is not a member** -> `404 not_found`; column, card or
   member missing (or belonging to a different board) -> `404 not_found`
3. role -> `403 forbidden`
4. `If-Match` precondition (card mutations only) -> 428, 412
5. the request body: not valid JSON, empty, or not a JSON object -> `400 invalid_json`; a malformed `cursor` ->
   `400 invalid_cursor`
6. field validation -> `422 validation_failed`
7. other state conflicts and lookups (409, and `404 user_not_found`)

**Validation errors** list every invalid field at once:
`{"error": {"code": "validation_failed", "message": "...", "fields": [{"field": "<name>", "code": "<code>"}, ...]}}`.
Each field appears at most once. Order: the fields in the order they are listed in the endpoint's field table, then
unknown fields sorted alphabetically (code `unknown_field`). Codes, first applicable one wins:
- `required`: a required field is missing or `null`
- `wrong_type`: the JSON type is wrong (also `null` for an optional field that is not nullable). An *integer* is a JSON
  number without fraction or exponent that is not a boolean; `5.0` is not an integer. Strings must be JSON strings.
- `too_short` / `too_long`: string length (number of Unicode code points, no trimming) below/above the limit; for the
  `labels` array: more than 5 elements is `too_long`
- `out_of_range`: integer outside its range
- `invalid_value`: any other problem (not in the enumeration, wrong date, a `labels` element that is not a string, empty,
  longer than 20 or duplicated, an assignee who is no member of the board, a column of another board, ...)
- `unknown_field`: the body contains a field that the endpoint does not define

An empty object `{}` is valid wherever all fields are optional.

**Query parameters** are decoded as `application/x-www-form-urlencoded` (`+` is a space, UTF-8 percent-decoding); when a
name is repeated the first occurrence counts; unknown parameters are ignored. Integer parameters match `-?(0|[1-9][0-9]*)`
(otherwise `wrong_type`, reported in the 422 list under the parameter name, in the order given for the endpoint).

**Cursor pagination.** `limit` is an integer 1..100 (default 20; out of range -> `out_of_range`). `cursor` is `c`
followed by an id (`c0`, `c17`; regular expression `c(0|[1-9][0-9]*)`; anything else, including an empty value ->
`400 invalid_cursor`). In ascending lists the cursor `cN` means "items with id greater than N"; in the descending
activity feed it means "items with id smaller than N". A page holds at most `limit` items; `next_cursor` is
`"c" + id of the last item of the page` if at least one more item exists after it, and `null` otherwise (exactly
`limit` remaining items give `null`). Pages are computed from the current data on every request (nothing is
remembered between requests).

## 3. Resources and rules

### Authentication

Tokens are 32 lowercase hexadecimal characters from a cryptographically secure source, valid 3600 seconds
(`expires_at = now + 3600`); a token is accepted while `now < expires_at`. Every endpoint except `POST /register` and
`POST /login` needs the header `Authorization: Bearer <token>` (the scheme word is case-insensitive, then exactly one
space, then the token without spaces). All 401 responses carry the header `WWW-Authenticate: Bearer`.
- header missing or not of that form -> `401 unauthorized`
- unknown token (also after logout) -> `401 invalid_token`
- expired token -> `401 token_expired`

| Endpoint | Body fields (type, rules) | Success |
|---|---|---|
| `POST /register` | `username` (required string, 3..20, only `[a-z0-9_]`, else `invalid_value`), `password` (required string 8..64) | `201 {"id", "username"}`; username already taken -> `409 username_taken` |
| `POST /login` | `username`, `password` (required strings, any length) | `200 {"token", "expires_at"}`; unknown user or wrong password -> `401 invalid_credentials` (with `WWW-Authenticate: Bearer`) |
| `POST /logout` | no body | `204`; the token becomes unknown |
| `GET /me` | | `200 {"id", "username"}` |

A user may have several valid tokens at the same time.

### Boards, members and roles

Roles: `owner` (the creator, exactly one per board, never changes), `editor`, `viewer`. Rights: every member may read
everything of the board. `editor` and `owner` may create, change, move and delete cards. Only `owner` may change or delete
the board, manage columns and manage members (exception: any non-owner member may remove himself, see below). A
non-member always gets `404 not_found` for a board and everything below it (also for cards of that board).

Board object: `{"id", "name", "owner_id", "created_at", "role"}` (`role` is the caller's role).

- `POST /boards` `{name: required string 1..50}` -> `201` board object, header `Location: /boards/<id>`.
- `GET /boards` -> `200 {"items": [board objects], "next_cursor"}` for the boards where the caller is a member, ascending
  by id, query `limit`, `cursor`. (Validation of the query: `cursor` first (400), then `limit` (422).)
- `GET /boards/{b}` -> `200` board object plus `"columns": [column objects with "cards"]` in column order; every column
  object contains `"cards": [card objects]` in card order.
- `PATCH /boards/{b}` `{name: optional string 1..50}` (owner) -> `200` board object. Activity `board_renamed` only if the name
  actually changed.
- `DELETE /boards/{b}` (owner) -> `204`; deletes columns, cards, members and activity of the board.
- `GET /boards/{b}/members` -> `200 {"items": [{"user_id", "username", "role"}]}` ordered by `user_id`, no pagination.
- `POST /boards/{b}/members` (owner) `{username: required string (any length), role: required, one of "editor","viewer"}` ->
  `201 {"user_id", "username", "role"}`. After validation: unknown username -> `404 user_not_found`; already a member
  (including the owner) -> `409 already_member`.
- `PATCH /boards/{b}/members/{u}` (owner) `{role: required, "editor"|"viewer"}` -> `200 {"user_id","username","role"}`. Target is
  no member -> `404 not_found` (step 2); target is the owner -> `409 owner_immutable` (step 7). Setting the same role
  again is a success without activity.
- `DELETE /boards/{b}/members/{u}` -> `204`. Target is no member -> `404 not_found` (step 2). A caller who removes someone else
  must be the owner (else `403`). Anyone may remove himself. Removing the owner -> `409 owner_immutable`. Cards of the board
  assigned to the removed user become unassigned (`assignee_id` = null), their `version` increases by one and their
  `updated_at` becomes now.

### Columns

Column object: `{"id", "board_id", "name", "wip_limit", "position", "card_count"}`. `position` is the 0-based index in the board's
column order and is always dense (0..n-1). `wip_limit` is `null` (no limit) or an integer.

- `POST /boards/{b}/columns` (owner) `{name: required string 1..30, wip_limit: optional nullable integer 1..1000, position: optional
  integer 0..<number of existing columns>}` -> `201` column object. Default position: last. Inserting at a position shifts
  the later columns. Names are unique per board, compared with `str.casefold()`: a clash -> `409 duplicate_column_name`.
- `PATCH /boards/{b}/columns/{c}` (owner) `{name: optional string 1..30, wip_limit: optional nullable integer 1..1000, position: optional
  integer 0..<columns-1>}` -> `200` column object. State errors, in this order: duplicate name (a *different* column with
  the same casefolded name) -> `409 duplicate_column_name`; `wip_limit` (not null) smaller than the current number of
  cards -> `409 wip_limit_below_count` with extra error fields `column_id`, `wip_limit` (the requested value),
  `count`. Activity `column_updated` lists the fields that really changed; nothing is logged if nothing changed.
- `DELETE /boards/{b}/columns/{c}` (owner) -> `204`; a column that still has cards -> `409 column_not_empty`. The positions of the
  remaining columns become dense again.

### Cards

Card object: `{"id", "board_id", "column_id", "position", "title", "description", "labels", "assignee_id", "due_date", "created_by",
"created_at", "updated_at", "version"}`. `position` is the dense 0-based index in the column. `version` starts at 1.
The ETag of a card is the string `"<version>"` including the double quotes (for example `"3"`).

Fields (create and patch): `title` string 1..100 (required on create), `description` string 0..1000 (default `""`), `labels` array of at
most 5 distinct strings of length 1..20 (default `[]`, case-sensitive), `assignee_id` nullable integer = a member of the
board (default null), `due_date` nullable string `YYYY-MM-DD` that is a real calendar date, year >= 1 (default null).
In this order. Create additionally accepts `position` (after `due_date`).

- `POST /boards/{b}/columns/{c}/cards` (editor, owner) -> `201` card object, headers `ETag: "1"` and `Location: /cards/<id>`.
  `position` (integer 0..<cards in the column>) inserts at that index and shifts the later cards; default is the end. The
  column's WIP limit is checked in step 7: if the limit is not null and the column already holds `wip_limit` cards ->
  `409 wip_limit_reached` with extra fields `column_id`, `wip_limit`, `count` (cards currently in the column).
- `GET /cards/{id}` -> `200` card object with header `ETag`. If the request has `If-None-Match` and it matches (see below) ->
  `304`, no body, with the `ETag` header.
- `PATCH /cards/{id}` (editor, owner) with any of `title`, `description`, `labels`, `assignee_id`, `due_date` (no `position`,
  `column_id`, ... : those are `unknown_field`) -> `200` card object with `ETag`. `version` increases by one and `updated_at` is set only
  if at least one field's value actually changes (`{}` or the same values: nothing changes, same ETag, no activity).
- `POST /cards/{id}/move` (editor, owner) `{column_id: required integer (a column of the same board, else invalid_value), position:
  optional integer}` -> `200` card object with `ETag`. Allowed positions: moving to **another** column: 0..<cards in the
  target>; moving inside the **same** column: 0..<cards-1> (the final index of the card). Default position: the end of the
  target column (inside the same column: the last index). While `column_id` is invalid, `position` is only checked as an integer >= 0
  (`wrong_type`, `out_of_range`). A move to another column is refused with `409 wip_limit_reached` (fields as above) if the target
  column is full; moves inside one column are never refused. Both columns become dense again; the other cards keep their
  `version`. A move that changes nothing (same column, same index) is a success without version change or activity.
  Otherwise the card's `version` increases and `updated_at` is set.
- `DELETE /cards/{id}` (editor, owner) -> `204`; the column becomes dense again.

**If-Match** (step 4, `PATCH`, `DELETE` and `move` of a card): header missing -> `428 precondition_required`. Otherwise the header is split at
commas, whitespace around each part is removed, and the precondition holds if some part is `*` or equals the current ETag
exactly (so `W/"2"`, `2`, `"02"` never match). Otherwise -> `412 precondition_failed` with the current `ETag` header. `If-None-Match` for
`GET` uses the same matching. Role (403) is checked before the precondition, the precondition before the body.

**Card list** `GET /boards/{b}/cards` -> `200 {"items": [card objects], "next_cursor", "total"}` ascending by id (not by position).
Filters (all optional, combined with AND): `column_id` (integer), `q` (non-empty: `q.casefold()` is a substring of
`title.casefold()` or `description.casefold()`; empty `q` = no filter), `assignee_id` (integer or the literal `none` = unassigned),
`label` (exact, case-sensitive match of one label), `limit`, `cursor`. `total` is the number of cards matching the filters
(independent of cursor and limit). 422 list order: `limit`, `column_id`, `assignee_id`.

### Activity feed

`GET /boards/{b}/activity` (any member) -> `200 {"items": [entry], "next_cursor"}`, newest first (descending id, the id counter is global
over all boards), cursor semantics as above. Query: `limit`, `cursor`, `action` (one of the action names, else `invalid_value`),
`card_id` (integer). 422 list order: `limit`, `action`, `card_id`.

Entry: `{"id", "at", "actor_id", "action", "card_id", "details"}` where `at` is now, `card_id` is the card or `null`.
Entries are written for successful changes only (never for rejected requests, no-ops, or for creating the board) in the same
transaction as the change:

| action | card_id | details |
|---|---|---|
| `board_renamed` | null | `{"name": <new name>}` |
| `column_created` | null | `{"column_id", "name"}` |
| `column_updated` | null | `{"column_id", "fields": [changed names among name, wip_limit, position, sorted alphabetically]}` |
| `column_deleted` | null | `{"column_id", "name"}` |
| `card_created` | the card | `{"title", "column_id"}` |
| `card_updated` | the card | `{"fields": [changed field names, sorted alphabetically]}` |
| `card_moved` | the card | `{"from_column_id", "to_column_id", "from_position", "to_position"}` |
| `card_deleted` | the card | `{"title"}` |
| `member_added` | null | `{"user_id", "role"}` |
| `member_updated` | null | `{"user_id", "role": <new role>, "previous_role"}` |
| `member_removed` | null | `{"user_id", "role": <removed role>, "unassigned_card_ids": [ids ascending]}` |

## 4. Examples

```
POST /register {"username":"ann","password":"secret-pw"}            -> 201 {"id":1,"username":"ann"}
POST /boards {"name":"Plan"}  (Bearer token)                         -> 201 {"id":1,"name":"Plan","owner_id":1,"created_at":"2030-01-01T00:00:00Z","role":"owner"}
POST /register {"username":"A","password":"x","extra":1}             -> 422 fields: [{"field":"username","code":"too_short"},
                                                                          {"field":"password","code":"too_short"},{"field":"extra","code":"unknown_field"}]
PATCH /cards/7 (no If-Match)                                         -> 428 precondition_required
PATCH /cards/7 If-Match: "1"  when the card is at version 2          -> 412 precondition_failed, ETag: "2"
POST /boards/1/columns/3/cards when column 3 has wip_limit 2 and 2 cards
   -> 409 {"error":{"code":"wip_limit_reached","message":"...","column_id":3,"wip_limit":2,"count":2}}
```
