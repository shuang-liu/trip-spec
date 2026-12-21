# Trip Repository Specification (`schema: 1`)

A minimal, viewer-agnostic, Git-native file format for collaborative travel planning by humans and AI agents.

> **Single source of truth:** all field tables in this document are generated directly from the Draft 2020-12 JSON Schemas in [`schema/`](./schema/) via `python3 tools/gen_spec_tables.py`. For the optional, non-normative GitHub Issues comment convention, see [`COMMENTS.md`](./COMMENTS.md).

## Design principles

- **No invented syntax.** Only YAML 1.2 (Core Schema) for structured data and standard Markdown (GFM subset) for prose.
- **No prose scraping.** Clients never infer meaning from localized heading words, bold bullet labels, emojis, punctuation, or filenames. All semantics live in explicit, language-independent keys; prose can be written in any language.
- **Single source of truth.** Every booking (confirmed, pending, unbooked, or cancelled) is defined once in `bookings.yaml` and referenced by `id` from day files. Clients derive *to-book* lists and *cancellation deadlines* directly from `bookings.yaml`.
- **YAML 1.1 / 1.2 parity.** Ambiguous plain scalars must be quoted so every valid file parses identically in both YAML 1.2 parsers and YAML 1.1 parsers (such as PyYAML's `safe_load`).
- **Strict validation, graceful clients.** Validators reject unknown keys (catching typos) except `x_*` extension keys. Clients ignore unknown keys for forward compatibility.
- **Transport- and auth-agnostic.** This specification defines only files on disk (or in a Git tree). Hosting, authentication, and optional comment storage belong outside the core format.

## 1. Directory layout & discovery

A trip lives either in a top-level subdirectory `<trip-id>/` (multi-trip repository, recommended; use URL-safe names like `lowercase-with-hyphens`) or at the repository root (single-trip repository).

```text
<trip-id>/
├── trip.yaml            # required — marks this directory as a trip
├── bookings.yaml        # optional — all bookings & travel documents
├── days/                # optional — one *.yaml file per day or multi-day entry
│   ├── 2027-04-10.yaml
│   └── 2027-04-11.yaml
├── checklist.md         # optional — manual non-booking GFM task lists
├── notes/               # optional — reader-facing *.md reference docs (may use subdirectories)
│   └── overview.md
└── attachments/         # optional — referenced files (e.g. confirmation PDFs, maps, photos)
```

- **Discovery:** a non-dot top-level directory (other than `attachments`) is a trip if and only if it contains a `trip.yaml` file directly inside it. A `trip.yaml` at the repository root marks a single-trip repository.
- **File inclusion:** only non-dot `*.yaml` files directly inside `days/` (use `.yaml`, not `.yml`) and non-dot `*.md` files (case-insensitive extension) anywhere under `notes/` (including subdirectories, skipping hidden segments) are part of the trip.
- **Everything else is ignored:** files such as `AGENTS.md`, `README.md`, `LICENSE`, dotfiles, and subdirectories such as `research/` are outside the specification and ignored by clients without a filename blacklist. (Repositories may optionally forbid stray root `*.md` files via `--no-stray-root-md`.)

## 2. YAML rules

All `.yaml` files (and YAML frontmatter in `notes/**/*.md`) must be valid UTF-8 (LF or CRLF), contain no unresolved Git conflict markers outside fenced code blocks, and follow **YAML 1.2 Core Schema** with these restrictions:

1. **Single document** per file (no `---` multi-document streams).
2. **Forbidden features:** anchors (`&`), aliases (`*`), merge keys (`<<`), explicit tags (`!`), complex/non-string mapping keys, and duplicate keys within a mapping.
3. **YAML 1.1 / 1.2 quoting parity:** quote (or write as a `|` block scalar) any string that either YAML 1.1 or YAML 1.2 would coerce to a non-string, including:
   - Dates and datetimes (`"2027-04-10"`, `"2027-04-10T14:30"`)
   - Times (`"07:45"`, `"14:30"` — always quote `HH:MM`, even with a leading zero)
   - YAML 1.1 booleans and nulls (`"yes"`, `"no"`, `"on"`, `"off"`, `"true"`, `"false"`, `"null"`, `"~"`, in any case)
   - Numeric-looking strings and codes (`"10042"`, `"0429"`, `"0123"`, `"0012345678901"`)
   - Strings starting with YAML indicators such as `#`, `[`, `{`, `*`, `&`, `!`, or containing `: `
   - Ambiguous mapping keys (so keys always remain strings)
4. **Numbers and booleans:** use plain finite decimal numbers (no leading zeros like `0123`, no `0x`/`0o`/`0b`, no underscores, no `.inf`/`.nan`) and lowercase `true` / `false`. Fields typed `integer` must be written without a decimal point (e.g. `1`, not `1.0`).
5. **Prefer `|` literal block scalars for Markdown prose** (`notes: |`). This avoids quoting `[links](...)`, `:`, and `#`, and keeps every line mapped 1:1 to its source line number for diffs and line-level comments.
6. **Extensions:** any mapping may contain custom keys prefixed with `x_` (e.g. `x_budget_group`).

### Common scalar types

Generated from [`schema/common.schema.json`](./schema/common.schema.json) (patterns follow ECMA-262 regex semantics without multiline mode):

<!-- BEGIN GENERATED: common-scalars -->
| Type | Pattern / Constraint | Description |
|---|---|---|
| string | non-whitespace | Non-empty string containing at least one non-whitespace character. |
| markdown | `text/markdown` | Standard Markdown (GFM subset); may be empty. Prefer a `\|` literal block scalar. |
| slug | `^[a-z0-9][a-z0-9_-]*$` | Lowercase ASCII identifier starting with a letter or digit. |
| date | `^[0-9]{4}-[0-9]{2}-[0-9]{2}$` | Valid calendar date (`YYYY-MM-DD`). |
| date/datetime | `^[0-9]{4}-[0-9]{2}-[0-9]{2}(T([01][0-9]\|2[0-3]):[0-5][0-9])?$` | Valid calendar date (`YYYY-MM-DD`) or 24-hour local wall-clock datetime (`YYYY-MM-DDTHH:MM`, `00:00`–`23:59`, no UTC offset). |
| time | `^([01][0-9]\|2[0-3]):[0-5][0-9]$` | 24-hour zero-padded local time (`HH:MM`, `00:00`–`23:59`). |
| timezone | non-whitespace | IANA timezone name (e.g. `Asia/Tokyo`, `America/Los_Angeles`). |
| currency | `^[A-Z]{3}$` | ISO 4217 three-letter uppercase currency code (e.g. `USD`, `JPY`, `EUR`). |
| url | `^https?://\S+$` | Absolute `http://` or `https://` URL without whitespace. |
| attachment path | `^attachments/(?!\.{1,2}(?:/\|$))[^/\\\r\n]+(?:/(?!\.{1,2}(?:/\|$))[^/\\\r\n]+)*$` | Normalized path relative to the trip root under `attachments/` (no leading `/`, `\`, `.`, or `..` segments). |
<!-- END GENERATED: common-scalars -->

### Shared object types

Generated from [`schema/common.schema.json`](./schema/common.schema.json):

<!-- BEGIN GENERATED: common-objects -->
| Field | Type | Req | Notes |
|---|---|---|---|
| `code.label` | string | no | Short label describing the token (e.g. `PNR`, `Door code`). |
| `code.value` | string | yes | Exact token value (always a string; quote numeric-looking values in YAML). |
| `attachment.path` | attachment path | yes | Path relative to the trip root; target file must exist. |
| `attachment.label` | string | no | Human-readable display label for the attachment. |
| `location.name` | string | no | Place, station, airport, or meeting-point name. |
| `location.address` | string | no | Street address. |
| `location.lat` | number | cond. | Range: `-90..90`. Must be paired with `lng`. WGS 84 latitude in decimal degrees. |
| `location.lng` | number | cond. | Range: `-180..180`. Must be paired with `lat`. WGS 84 longitude in decimal degrees. |
| `location.url` | url | no | Map or directions URL. |
<!-- END GENERATED: common-objects -->

## 3. `trip.yaml` (required)

Generated from [`schema/trip.schema.json`](./schema/trip.schema.json):

<!-- BEGIN GENERATED: trip -->
| Field | Type | Req | Notes |
|---|---|---|---|
| `schema` | integer | yes | Must be `1`. Specification schema version. |
| `title` | string | yes | Full trip title. |
| `short_title` | string | no | Compact label for headers and navigation (falls back to `title`). |
| `start` | date | no | Trip start date. |
| `end` | date | no | Trip end date (`>= start` when both are set). |
| `timezone` | timezone | no | Default timezone for the trip. |
| `travelers` | list of object | no | People on the trip, referenced by `id` from `bookings.yaml` and `days/*.yaml`. |
| `travelers[].id` | slug | yes | Unique traveler identifier within `trip.yaml`. |
| `travelers[].name` | string | yes | Full display name. |
| `travelers[].short_name` | string | no | Compact display name (falls back to `name`). |
| `legs` | list of object | no | Ordered trip segments or regions, referenced by `id` from `days/*.yaml`. |
| `legs[].id` | slug | yes | Unique leg identifier within `trip.yaml`. |
| `legs[].title` | string | yes | Full leg title. |
| `legs[].short_title` | string | no | Compact leg label (falls back to `title`). |
| `legs[].timezone` | timezone | no | Default timezone for days in this leg (overrides `trip.yaml` `timezone`). |
<!-- END GENERATED: trip -->

## 4. `bookings.yaml` (optional)

Generated from [`schema/bookings.schema.json`](./schema/bookings.schema.json):

<!-- BEGIN GENERATED: bookings -->
Top-level key: `bookings` (required) — List of booking records (may be empty `[]`).

Each entry in `bookings`:

| Field | Type | Req | Notes |
|---|---|---|---|
| `id` | slug | yes | Unique booking identifier across `bookings.yaml`. |
| `type` | enum | yes | One of: `flight`, `train`, `bus`, `transit`, `ferry`, `cruise`, `car`, `rental`, `transfer`, `stay`, `activity`, `dining`, `pass`, `document`, `other`. Booking or document category. |
| `status` | enum | no | One of: `confirmed`, `pending`, `unbooked`, `cancelled`. Default: `confirmed`. Reservation status (`unbooked` drives derived to-book views). |
| `title` | string | yes | Display title. |
| `short_title` | string | no | Compact title for summaries (falls back to `title`). |
| `subtitle` | string | no | Short secondary line (e.g. route, room type, vehicle class). |
| `url` | url | no | Provider, listing, or booking page URL. |
| `start` | date/datetime | no | Start, check-in, or departure (local time). |
| `end` | date/datetime | cond. | Required when `end_timezone` is set. End, check-out, or arrival (local time). Must be `>= start` unless `end_timezone` differs from `timezone` (e.g. crossing the date line), in which case UTC instants are compared when both include a time. |
| `timezone` | timezone | no | Timezone for `start`, `cancel_by`, `book_opens`, and `book_by` (falls back to `trip.yaml` `timezone`). |
| `end_timezone` | timezone | no | Requires `end`. Timezone for `end` when different from `timezone`. |
| `travelers` | list of slug | no | Non-empty. Items must be unique. Subset of `trip.yaml` `travelers[].id`. Omit when the booking applies to everyone. |
| `tags` | list of string | no | Items must be unique. Optional short labels or badges for display and filtering (e.g. `Free night`, `Points`, `Coin laundry`). |
| `backup_for` | slug | no | Another booking's `id` that this booking serves as a backup or hold for (cannot reference itself). |
| `codes` | list of `code` | no | Explicitly copyable tokens (PNR, order ID, PIN, door code, Wi-Fi, etc.). |
| `location` | `location` | no | Venue, address, coordinates, or map link (or departure/pick-up location when paired with `end_location`). |
| `end_location` | `location` | no | Arrival or drop-off location when different from `location` (e.g. flights, trains, one-way rentals). |
| `contact` | object | no | Provider or host contact details. |
| `cost` | object | no | Price and payment state. |
| `cancel_by` | date/datetime | no | Cancellation deadline in `timezone` (drives derived deadline views). |
| `cancel_note` | string | no | Short cancellation policy note (e.g. `Free cancellation`, `10% fee`). |
| `book_opens` | date/datetime | no | When booking opens in `timezone` (useful for `status: unbooked`). |
| `book_by` | date/datetime | no | Target date or time in `timezone` to finish booking. |
| `participants` | list of object | no | Per-traveler breakdown (e.g. individual e-tickets, seats, permits, or visas). |
| `attachments` | list of `attachment` | no | Referenced confirmation, ticket, receipt, or document files. |
| `updates` | list of object | no | Post-booking changes not reflected in original archived attachments (e.g. seats picked online, later receipt). |
| `notes` | markdown | no | Additional booking notes. |
<!-- END GENERATED: bookings -->

### Nested booking fields

Requiredness (`Req`) below applies when the enclosing object is present:

<!-- BEGIN GENERATED: bookings-nested -->
| Field | Type | Req | Notes |
|---|---|---|---|
| `contact.name` | string | no | Contact person or desk name. |
| `contact.phone` | string | no | Phone number. |
| `contact.email` | string | no | Email address. |
| `cost.amount` | number | no | Must be `>= 0`. Requires `currency`. Cash amount in `currency` (record points, miles, or free-night certificates in `note`). |
| `cost.currency` | currency | cond. | Required when `amount` is set. Currency for `amount`. |
| `cost.status` | enum | no | One of: `paid`, `due`, `estimated`, `free`. Payment status. |
| `cost.note` | string | no | Short pricing or payment note (e.g. deposit, points, free-night certificate, pay at desk). |
| `participants[].traveler` | slug | cond. | At least one of `traveler` or `label` is required. Must match a `travelers[].id` in `trip.yaml`. |
| `participants[].label` | string | cond. | At least one of `traveler` or `label` is required. Display label when not tied to a single traveler ID (or to override it). |
| `participants[].codes` | list of `code` | no | Per-traveler copyable tokens (e.g. ticket number, seat). |
| `participants[].attachments` | list of `attachment` | no | Per-traveler attachments. |
| `participants[].notes` | markdown | no | Per-traveler notes. |
| `updates[].date` | date | yes | Date the change was made or confirmed. |
| `updates[].note` | markdown | yes | Non-empty. Description of the change. |
<!-- END GENERATED: bookings-nested -->

## 5. `days/<slug>.yaml` (optional)

One file per day or multi-day entry — dated (for example `2027-04-10.yaml`, or `2027-04-10--2027-04-11.yaml` when two entries share a start date) or undated (for example `day-1.yaml` with `label: "Day 1"` and optional `order`). **Filenames are never parsed for dates**; `date` and `label` inside the file are authoritative.

Entries sort deterministically: dated entries first by `(0, date, order ?? 0, end_date ?? date, filename)`, followed by undated entries by `(1, order ?? 0, filename)`.

Generated from [`schema/day.schema.json`](./schema/day.schema.json) (nested `bookings[].*` rows apply when using the object form rather than a bare booking `id` slug):

<!-- BEGIN GENERATED: day -->
| Field | Type | Req | Notes |
|---|---|---|---|
| `date` | date | cond. | Required when `end_date` is set. At least one of `date` or `label` is required. Entry start date (omit for undated plans and set `label`). |
| `end_date` | date | no | Requires `date`. Entry end date for multi-day spans (`>= date`). |
| `label` | string | cond. | At least one of `date` or `label` is required. Short display label when `date` is omitted (e.g. `Day 1`, `Fri`, `Weekend`), or to override the formatted date. |
| `order` | integer | no | Default: `0`. Sort tie-breaker when multiple entries share `date` (or primary sort key for undated entries). |
| `leg` | slug | no | Must match a `legs[].id` in `trip.yaml`. |
| `timezone` | timezone | no | Timezone for `items[].time` and `items[].end` on this day (overrides `leg` and `trip.yaml` `timezone`). |
| `title` | string | yes | Entry headline. |
| `subtitle` | string | no | Optional short summary line for the entry. |
| `tags` | list of string | no | Items must be unique. Optional short labels or badges for the day (e.g. `Hand-wash`, `Transit`, `Workday`). |
| `route` | object | no | Transit or driving overview for the day. |
| `route.duration` | string | no | Short display transit or driving duration (e.g. `2h 30m`, `75 min by rail`). |
| `route.distance_km` | number | no | Must be `> 0`. Route distance in kilometers. |
| `route.summary` | markdown | no | Route summary prose. |
| `route.links` | list of object | no | Map or route links. |
| `route.links[].label` | string | yes | Link text. |
| `route.links[].url` | url | yes | Route URL. |
| `bookings` | list of (slug or object) | no | Day-level booking references (stays, flights, car pick-up/drop-off, documents). Each entry is a booking `id` slug or a reference object. |
| `bookings[].id` | slug | yes | Must match a `bookings[].id` in `bookings.yaml`. |
| `bookings[].role` | enum | no | One of: `checkin`, `stay`, `checkout`, `pickup`, `dropoff`, `depart`, `arrive`. How the booking applies on this day. |
| `bookings[].note` | markdown | no | Day-specific note for this booking. |
| `notes` | markdown | no | Day-level prose (e.g. overview, callouts, or tables). |
| `items` | list of object | no | Ordered timeline entries for the day. |
<!-- END GENERATED: day -->

### Timeline entries (`items[]`)

<!-- BEGIN GENERATED: day-items -->
| Field | Type | Req | Notes |
|---|---|---|---|
| `time` | time | cond. | Required when `end` or `approx` is set. Start time. |
| `end` | time | no | Requires `time`. End time (if earlier than `time`, represents an overnight span ending the next day). |
| `approx` | boolean | no | Default: `false`. Requires `time`. Whether `time` is approximate. |
| `optional` | boolean | no | Default: `false`. Whether the item is optional (may combine with `time` or `label`). |
| `highlight` | boolean | no | Default: `false`. Whether the item is a priority or must-do stop. |
| `label` | string | no | Short label used when `time` is omitted (e.g. `1`, `PM`, `Evening`). |
| `title` | string | cond. | At least one of `title`, non-empty `notes`, or non-empty `bookings` is required. Optional short headline for the entry, rendered ahead of `notes`. |
| `travelers` | list of slug | no | Non-empty. Items must be unique. Subset of `trip.yaml` `travelers[].id` when this item applies to specific people. Omit when it applies to everyone. |
| `tags` | list of string | no | Items must be unique. Optional short labels or badges for the entry (e.g. `Rain backup`, `Solo`). |
| `bookings` | list of slug | cond. | At least one of `title`, non-empty `notes`, or non-empty `bookings` is required. Booking IDs (from `bookings.yaml`) attached to this item. |
| `codes` | list of `code` | no | Copyable tokens not tied to a booking. |
| `notes` | markdown | cond. | At least one of `title`, non-empty `notes`, or non-empty `bookings` is required. Item description. |
<!-- END GENERATED: day-items -->

## 6. `checklist.md` (optional)

Standard GFM Markdown for **manual, non-booking** tasks (packing, forms, reminders). Do not duplicate `status: unbooked` bookings here; clients derive those from `bookings.yaml`.

- `## ` headings split the file into grouped sections (content before the first `## ` forms an optional intro section; an optional leading `# ` sets its title).
- `- [ ]`, `- [x]`, `* [ ]`, and `* [x]` (case-insensitive `x`) are task items. Other Markdown (nested bullets, `### ` subheadings, paragraphs, tables) keeps standard Markdown semantics.

## 7. `notes/**/*.md` (optional)

Standard GFM Markdown reference documents (overview, weather backups, restaurants, city guides, etc.), organized flat or in subdirectories under `notes/`, with optional YAML frontmatter starting on line 1 (`---` … `---` or `...`). Each `## ` heading starts a section; content before the first `## ` forms an optional intro section. Notes sort by `(order ?? 100, relative path under notes/)`.

Generated from [`schema/note-frontmatter.schema.json`](./schema/note-frontmatter.schema.json):

<!-- BEGIN GENERATED: note-frontmatter -->
| Field | Type | Req | Notes |
|---|---|---|---|
| `title` | string | no | Document title (falls back to the first `# ` heading before the first `## `, else filename stem). |
| `short_title` | string | no | Compact label for navigation (falls back to `title`). |
| `order` | number | no | Default: `100`. Sort order (ties broken by relative path under `notes/`). |
<!-- END GENERATED: note-frontmatter -->

## 8. Markdown & links

- **Standard semantics only:** inline `` `code` `` is plain code, **not** an implicitly copyable token (use typed `codes` fields for copyable tokens). No emoji, star character, or parenthetical carries special meaning.
- **Allowed link schemes:** `http:`, `https:`, `mailto:`, `tel:`, `#` fragments, and relative paths (no leading `/`, no `//`, no backslashes, and no `javascript:` or `data:`).
- **Inline images (`![alt](path)`):** standard Markdown image syntax is supported in all Markdown fields and files (for example `![Check-in gate](../attachments/checkin.jpg)`). Image targets follow the same allowed-scheme and relative-path containment rules as links, and local images under `attachments/` count as referencing that attachment for `--no-orphans`.
- **Relative link & image resolution:** Markdown links and images resolve relative to the **containing file's directory** (matching standard Git hosts) and must stay inside the trip root (including after resolving symlinks):
  - From `checklist.md` or `bookings.yaml`: `./attachments/file.pdf`, `./notes/overview.md`
  - From `notes/*.md` or `days/*.yaml`: `../attachments/file.pdf`, `../attachments/map.png`, `../notes/restaurants.md`, `../days/2027-04-10.yaml`, `../trip.yaml`
  - From nested notes such as `notes/kyoto/food.md`: `../../attachments/map.png`, `../overview.md`, `../../days/2027-04-10.yaml`
  - *(By contrast, structured `attachments[].path` fields in `bookings.yaml` are always relative to the trip root: `attachments/file.pdf`.)*

## 9. Versioning & validation

- **Format version (`schema`):** the integer `schema` field in `trip.yaml` identifies the format version (currently `1`).
- **Repository releases:** tags on this repository (e.g. `v0.2.0`) version the specification text, JSON Schemas, validator CLI, and GitHub Action. Data repositories should pin a specific tag or commit SHA in CI so validator updates are deliberate.
- **Schema `$ref`s:** each file in `schema/` uses a relative `$id` and relative `$ref` to `common.schema.json`, so sibling references resolve against whatever local directory, branch, or release tag URL you load them from (e.g. `https://raw.githubusercontent.com/shuang-liu/trip-spec/v0.2.0/schema/trip.schema.json`).

Run the reference validator:

```bash
trip-validate path/to/trip-or-repo
```

Optional repository-policy flags:

| Flag | Effect |
|---|---|
| `--no-orphans` | Fail if any non-hidden file in `attachments/` is not referenced by `bookings.yaml`, `days/`, `checklist.md`, or `notes/`. |
| `--no-stray-root-md` | Fail on unexpected `*.md` files directly inside `<trip-id>/` (allows `checklist.md`, `AGENTS.md`, `README.md`, `LICENSE.md`, `CONTRIBUTING.md`, case-insensitive). |
| `--require-referenced-bookings` | Fail if any non-`cancelled` booking in `bookings.yaml` is not referenced by at least one file in `days/`. |
