# Task: extract a JavaScript-rendered shop catalog with Playwright

The repository contains `site/`, a development copy of the "Northwind Shop" catalog web app (Python standard
library, `python site/server.py --port 8000`), and the entry point `scrape.py`:

    python scrape.py --base-url http://127.0.0.1:PORT --out result.json

Write the automation so that it extracts **every product** of the shop into `result.json`. Use Playwright for
Python (sync API) with Chromium. Do not hard-wire anything to the development copy: the evaluation starts
**hidden variants of the shop** on a free loopback port and runs your `scrape.py` against each one (one run per
variant, about 100 seconds allowed per run, no internet, working directory is a copy of your repository, no
other Python packages than the standard library and Playwright).

## What differs between variants, and what stays stable

Everything about the page may change: the product data and the number of products (0 to about 45), ids, names,
ordering, network delays (a few ms up to about 1.5 s per request, randomized), page sizes, class names, tag
nesting depth, the internal JSON endpoints (URLs, parameters and payload shapes are private and change; the
endpoints only answer requests that come from the page itself, so scrape through the UI), how many fields live
inside open shadow roots (nested shadow roots are possible), and which of the loading mechanisms below is used.

Stable across all variants (the contract):

* The catalog is at the route `/`. The only things that may be relied on are the following ARIA roles, accessible
  names, visible texts and `data-testid` attributes. Locators that pierce open shadow DOM (Playwright CSS and role
  locators do) can reach every listed element; `page.content()`, XPath and `evaluate` with `querySelector` do not.
* Product list: `[data-testid="product-list"]` contains one `[data-testid="product-card"]` per loaded product.
  The card has the attribute `data-sku`. Other places on the page (for example a "Recently viewed" panel) may
  also contain `product-card` elements: **only cards inside `product-list` are catalog entries.**
* Inside a card: `name`, `brand`, `category`, `price` (current price), `old-price` (only if the product is
  discounted; usually rendered with strike-through), `stock-badge`, and a button with the accessible name
  `Details`. These `data-testid` values are scoped to the card; `brand`, `category` and `stock-badge` (and in
  some variants others) may be inside open shadow roots. Text of these elements may carry extra whitespace and
  visually hidden labels such as "Price: " or "Was ".
* Loading: initially some products are shown. More products arrive by one of: a button with the accessible name
  `Load more`; infinite scrolling (more products load when the end of the page comes into view); or scrolling
  for the first pages and the `Load more` button afterwards. `[data-testid="loading"]` is visible while a page
  is being fetched. `[data-testid="end-of-results"]` becomes visible when the loaded list is complete for the
  current filter (also when the list is empty). A fetch may fail transiently (HTTP 503): then
  `[data-testid="error-banner"]` appears with a button `Retry`, and loading continues only after you click it.
  `[data-testid="result-summary"]` shows `Showing X of N products` for the current filter.
* Filter: a checkbox with the accessible name `Show out of stock`. **Its initial state differs between variants.**
  While it is unchecked, out-of-stock products are not listed at all. Changing it (or the `Sort by` select) restarts
  the list from the beginning. The output must contain out-of-stock products too. The sort order is irrelevant to
  the output.
* Cookie consent: at unpredictable moments (also repeatedly, also while a product dialog is open) a full-screen
  dialog `[data-testid="cookie-banner"]` (role `dialog`, name `Cookie consent`) appears with buttons `Accept all`
  and `Reject all`. While it is visible it covers the page and blocks clicks.
* Product dialog: the `Details` button opens `[data-testid="detail-modal"]` (role `dialog`). It has a close button
  with the accessible name `Close`. Inside it:
  * `[data-testid="spec-area"]` has the attribute `aria-busy="true"` while specifications are being fetched. When
    done it contains `[data-testid="spec-table"]` with one `[data-testid="spec-row"]` per row, each with
    `spec-key` and `spec-value`. If the fetch fails it contains `[data-testid="spec-error"]` with a button
    `Retry` instead. Long tables show only the first rows and a button `Show all specs` below them.
  * `[data-testid="variant-area"]` has `aria-busy="true"` while variants are being fetched. For a product with
    variants it then contains a native `<select>` (`[data-testid="variant-select"]`, accessible name `Variant`)
    whose first option is selected initially. Products without variants have no select. An option's text is the
    variant label, followed by ` (sold out)` if that variant is unavailable.
  * `[data-testid="modal-price"]` shows the price of the selected variant. After you select another variant it
    carries `aria-busy="true"` (and a placeholder text) until the new price has been fetched.

## Output

`result.json` is a JSON array with one object per product (all products of the shop, including out-of-stock
ones, each exactly once), **sorted by `sku` ascending** (plain string comparison). Each object has exactly these
keys:

| key | type | meaning |
|---|---|---|
| `sku` | string | the card's `data-sku` |
| `name`, `brand`, `category` | string | the card's texts |
| `currency` | string | ISO 4217 code of the product's displayed price |
| `price_cents` | integer | current price in minor units (see below) |
| `list_price_cents` | integer or null | the `old-price` amount in minor units, `null` if there is none |
| `availability` | string | `in_stock` (`In stock`), `low_stock` (`Only N left`), `out_of_stock` (`Out of stock`), `preorder` (`Pre-order`) |
| `stock_left` | integer or null | N for `low_stock`, otherwise `null` |
| `variants` | array | one object per select option in option order: `{"label": string, "price_cents": integer, "available": boolean}`; `[]` for products without variants. `price_cents` is the price the dialog shows after selecting that option; `label` has the ` (sold out)` suffix removed |
| `specs` | object | spec key text to spec value text, all rows of the table (rows appear in table order) |

Text normalization: every text value (`name`, `brand`, `category`, spec keys and values, variant labels) is the
element's text content with every run of Unicode whitespace (including U+00A0 and U+202F) replaced by one ASCII
space and leading/trailing whitespace removed. Nothing else is changed (case, punctuation, symbols such as `&`,
`"` and `<` stay as shown).

### Prices

The displayed price format depends on the product's locale. Digits are shown with the group separator of the
locale; an amount with a zero minor part is shown **without** decimals only in the `$`/`CA$`/`A$`/`£`/`₹` formats
(`$1,234` means 1234.00), in every other format the decimals are always shown. Below, `NB` is U+00A0 and `NNB` is
U+202F; whitespace characters in prices may be NB, NNB or ordinary spaces and must not matter.

| currency | display example | notes |
|---|---|---|
| USD | `$1,234.50` | |
| CAD | `CA$1,234.50` | |
| AUD | `A$1,234.50` | |
| GBP | `£1,234.50` | |
| EUR | `1.234,50 €` | German: `.` groups, `,` decimals, symbol after |
| EUR | `1 234,50 €` | French: NNB groups, `,` decimals, symbol after |
| EUR | `€ 1.234,50` | Dutch: symbol before, `.` groups, `,` decimals |
| CHF | `CHF 1’234.50` | `’` is U+2019 |
| SEK | `1 234,50 kr` | NB groups, `,` decimals |
| BRL | `R$ 1.234,50` | |
| JPY | `¥1,234` | no minor units: `price_cents` is the yen amount (1234) |
| INR | `₹1,23,456.50` | Indian grouping (3, then 2 digits) |

`price_cents` is the amount multiplied by 100 for every currency except JPY (exponent 0 as in ISO 4217). The
`$` symbol alone means USD, `¥` alone means JPY. Prices below 1 are shown like `$0.99` or `0,99 €`.

## Expectations on your script

* Exit code 0 and a valid `result.json` for every variant, including an empty catalog (`[]`) and a catalog whose
  products are all out of stock while the filter hides them initially.
* Be robust against all the timing behaviour above: wait for the page's own signals (the attributes and
  elements listed) instead of fixed sleeps, handle the cookie dialog whenever it appears, retry failed fetches.
* The check compares the complete output with the variant's data. For failing training cases it reports which
  fields of the products differ (for example `price_cents`, `specs`, `variants`).
