# trip-spec

A minimal, viewer-agnostic, Git-native specification for collaborative travel planning by humans and AI agents.

- **[`SPEC.md`](./SPEC.md)** — normative file-format specification (`schema: 1`): YAML 1.2 Core Schema + standard Markdown, zero prose scraping, YAML 1.1/1.2 quoting parity. All field tables are generated from `schema/`.
- **[`schema/`](./schema/)** — canonical JSON Schemas (Draft 2020-12): `common`, `trip`, `bookings`, `day`, and `note-frontmatter`.
- **[`COMMENTS.md`](./COMMENTS.md)** — optional, non-normative convention for line-level comments using plain GitHub Issues and versioned permalinks.
- **[`src/trip_spec/`](./src/trip_spec/)** — reference validator CLI (`trip-validate`), driven directly by `schema/*.schema.json` via `jsonschema` plus strict YAML parity, calendar-date/timezone, cross-file reference, and Markdown link checks.
- **[`action.yml`](./action.yml)** — reusable composite GitHub Action for validating trip repositories in CI.
- **[`examples/kansai/`](./examples/kansai/)** — fictional 3-day starter trip.

## Quick look

```text
<trip-id>/
├── trip.yaml            # required — manifest (schema: 1, title, dates, travelers, legs)
├── bookings.yaml        # optional — single source of truth for bookings & travel docs
├── days/*.yaml          # optional — one file per day or multi-day entry
├── checklist.md         # optional — manual non-booking GFM task lists
├── notes/*.md           # optional — reader-facing Markdown docs (optional frontmatter)
└── attachments/         # optional — referenced files (e.g. confirmation PDFs)
```

## Validate locally

Requires Python 3.10+. Install a pinned release tag into a virtual environment (or via `pipx` / `uvx`):

```bash
python3 -m pip install "git+https://github.com/shuang-liu/trip-spec@v0.1.0"
trip-validate path/to/trip-or-repo
```

Enable optional repository-policy checks as needed:

```bash
trip-validate \
  --no-orphans \
  --flat-pdfs \
  --no-stray-root-md \
  --require-referenced-bookings \
  path/to/trip-or-repo
```

## Validate in GitHub Actions

Add a workflow to your trip data repository, pinned to a release tag (or commit SHA):

```yaml
name: Validate trips

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: shuang-liu/trip-spec@v0.1.0
        with:
          no-orphans: true
          flat-pdfs: true
          no-stray-root-md: true
          require-referenced-bookings: true
```

All `with:` inputs are optional (`path` defaults to `.`; policy flags default to `false`; `python-version` defaults to `3.12`).

## Editor schema validation

Each schema file uses a relative `$id` and relative `$ref` to `common.schema.json`, so you can reference any pinned tag directly (for example with `yaml-language-server`):

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/shuang-liu/trip-spec/v0.1.0/schema/trip.schema.json
```

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python tools/gen_spec_tables.py          # regenerate SPEC.md tables after editing schema/
.venv/bin/python tools/gen_spec_tables.py --check  # verify SPEC.md matches schema/
.venv/bin/pytest
```

## Contributing

Contributions from humans, AI agents, and human–agent teams are welcome.

- Edit [`schema/*.schema.json`](./schema/) as the single source of truth for fields, types, enums, and constraints, then run `python3 tools/gen_spec_tables.py` (never hand-edit generated blocks in `SPEC.md`).
- Keep the specification viewer-agnostic, free of prose-scraping rules, and free of tool- or vendor-specific instruction files.
- Never commit personal travel data or secrets; keep `examples/` and `tests/` strictly fictional.

## License

[MIT](./LICENSE)
