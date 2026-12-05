# Task: make a list of bookings through a JavaScript booking wizard

The repository contains `site/`, a development copy of the "Lakeside Studio" booking web app (Python standard
library, `python site/server.py --port 8001`, log in as `demo` / `demo-pass`), and the entry point `book.py`:

    python book.py --base-url http://127.0.0.1:PORT --input requests.json --out codes.json

`book.py` logs in and makes **every booking in the input file through the web UI** (Playwright for Python, sync
API, Chromium), then writes the result file. The evaluation starts **hidden variants of the web app** on a free
loopback port and runs your script against each one (about 100 seconds per run, no internet, only the standard
library and Playwright available). Afterwards the evaluation reads the server's final state through a private
channel that the script does not have, and compares it with the state that follows from the rules below.
Bookings that the server did not receive through the wizard do not exist; there is no way around the UI (the
API requires the page's own headers and the session; do not try to call it directly).

## Input file

```json
{"username": "u123", "password": "p4f2a1",
 "bookings": [
   {"ref": "r1", "category": "Hair", "service": "Haircut", "option": "Short hair",
    "date": "2026-03-14", "time": "10:30",
    "name": "  Anna   Schmidt ", "email": " Anna.Schmidt@Example.COM", "phone": "(0151) 234-5678",
    "notes": "Please use the side entrance.",
    "attachment": {"filename": "info-12.txt", "content": "Allergic to nuts\n"}}
 ]}
```

`attachment` is `null` when there is none. `category`, `service`, `option` are the visible texts of the
choices in the wizard. `date` is `YYYY-MM-DD`, `time` is 24-hour `HH:MM` (it may not be on the slot grid, for
example `10:10`). Process the bookings **strictly in the listed order, one after the other**: earlier bookings
change what is available for later ones.

## What differs between variants, and what stays stable

May change: services, categories, options, opening hours and slot lengths, which days are open, availability,
network delays (some requests are slow), whether the session expires after N requests, the first day of the week
in the calendar, 12-hour or 24-hour slot labels, the order of the form fields, class names, DOM nesting depth,
whether the three dropdowns of the first step are native `<select>` elements or custom comboboxes, the country
calling code of the phone hint, the internal API (private).

Stable (the contract):

* Routes: `/login` (a real HTML form with a hidden `csrf_token` field; a browser submits it correctly by itself)
  with fields labelled `Username` and `Password` and a button `Log in`. After login `/book` shows the wizard.
  If the session has expired, any request answers with a redirect to `/login`; after logging in again you must
  start the current booking from the beginning (`/book`). A request answered with that expiry never changes
  server state, and the confirmation of an already created booking is never affected.
* The wizard has five steps in this order: `Service`, `Date`, `Time`, `Details`, `Review`.
  `[data-testid="wizard-step"]` are the stepper items, the current one has `aria-current="step"`. Buttons:
  `Next` (steps 1 to 4), `Back`, and on the last step `Confirm booking`.
* Step `Service`: three controls with the accessible names `Category`, `Service`, `Option` (role `combobox`: a native
  `<select>` or a custom widget, per variant). A custom combobox is a button with `role="combobox"` that opens a
  `role="listbox"` (accessible name equal to the combobox name) with `role="option"` items. `Service` and `Option`
  are filled by asynchronous requests after the previous choice; they are disabled and carry `aria-busy="true"`
  while loading. Choosing a different earlier value resets the later ones.
* Step `Date`: a calendar, `role="grid"` named `Calendar`, with `aria-busy="true"` while its month is loading.
  `[data-testid="calendar-title"]` shows `March 2026`. Buttons `Previous month` / `Next month` (disabled at the
  limits). Day buttons have `role="gridcell"` and the accessible name `Weekday, D Month YYYY` (for example
  `Saturday, 14 March 2026`); days without any free slot for the chosen service (and closed days, holidays and days
  outside the booking horizon) have `aria-disabled="true"`. The calendar is not a native date input.
* Step `Time`: `role="radiogroup"` named `Time slots` (`aria-busy="true"` while loading) with one `role="radio"`
  button per slot of the day. The label is `HH:MM` (24-hour) or `h:mm AM/PM` (12-hour) depending on the variant.
  A slot that is taken is `disabled`. Slot lists are loaded when the step is shown.
* Step `Details`: fields with the labels `Full name`, `Email`, `Phone`, `Notes` and `Attachment` (a file input,
  optional). `[data-testid="phone-hint"]` contains the text `Country code +NN` for this variant. After a file
  has been chosen the page uploads it; `[data-testid="upload-status"]` reads `Uploaded: <file name>` when done
  and `Next` must not be used before that. Field errors appear as `[data-testid="error-<field>"]` (`name`, `email`,
  `phone`, `notes`) and the wizard does not advance.
* Step `Review`: `[data-testid="review-summary"]` lists the choices. `Confirm booking` creates the booking.
* Result: after a successful booking the page shows `[data-testid="booking-code"]` (the booking code, for example
  `BK-7QX49A`; it reads `Generating…` and has `aria-busy="true"` until the real code is available).
* Failure messages appear in `[data-testid="booking-error"]` (role `alert`).

## Rules for the data typed into the form

The form only accepts clean values. Normalize the input like this before typing it:

* `name`: leading and trailing whitespace removed, every run of whitespace replaced by one space.
* `email`: leading and trailing whitespace removed, converted to lower case.
* `phone`: remove spaces, hyphens, dots and parentheses. Then: if the result starts with `00`, replace those two
  digits by `+`; otherwise if it starts with `0`, replace that single `0` by the country calling code shown in the
  phone hint (`+49`, `+44`, ...); otherwise if it does not start with `+`, put a `+` in front. The form accepts
  `+` followed by 7 to 15 digits.
* `notes`: leading and trailing whitespace removed; if the result has more than 200 characters, keep only the first
  200 characters (a limit of 200 is enforced).
* `attachment`: upload a UTF-8 text file with exactly the given file name and exact content (no added newline).

## Which slot to book

For a request with date D and time T, book **the earliest free slot (date, time) that is not before (D, T)**,
considering all open days of the calendar after D as well, where "free" is what the wizard offers for the chosen
service at the moment you choose. The comparison is by date first, then by the `HH:MM` slot time (T need not be a
slot time). So: if the requested slot is taken, the next free slot of the same day after it, and when the day has
none, the earliest free slot of the next day with a free slot (closed days are skipped by the calendar).

Slots may disappear **between loading the slot list and submitting**: when you confirm, the server may answer
with `That time slot is no longer available` (shown in `booking-error`, and the wizard returns to step `Time` with
a refreshed list). Then apply the same rule again with the refreshed availability, still measured from the
original (D, T), and submit again. Repeat as often as needed.

If no free slot exists in the calendar from (D, T) on, nothing is booked and the booking is `unavailable`.
The server allows at most one booking per email address and date. If it answers `You already have a booking
on this date` (shown in `booking-error`), the booking request is `rejected`: do not try other slots or dates.

## Output

`codes.json` is a JSON object with one entry per `ref` of the input:

```json
{"r1": {"status": "booked", "code": "BK-7QX49A", "date": "2026-03-14", "time": "10:30"},
 "r2": {"status": "unavailable", "code": null, "date": null, "time": null},
 "r3": {"status": "rejected", "code": null, "date": null, "time": null}}
```

For `booked`, `date`/`time` are the slot that was actually booked (24-hour `HH:MM`) and `code` is the code from
the confirmation page. Exit with status 0 after all bookings have been processed.

## How it is checked

For each variant the evaluation compares (a) the complete list of bookings the server holds at the end (category,
service, option, date, time, normalized name, email, phone, notes and attachment name/content, in creation
order; no extra and no duplicate bookings) with the expected list, and (b) your result file with the server's
state (statuses, slots and codes). For failing training cases the report names the groups of fields that differ
(slot, service, contact, attachment) and result file problems.

Wait for the page's own signals (aria-busy attributes, enabled controls, status texts) instead of fixed sleeps;
delays differ per variant and per request.
