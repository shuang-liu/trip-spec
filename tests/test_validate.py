from __future__ import annotations

from pathlib import Path
import re
import shutil

from jsonschema import Draft202012Validator
import pytest

import trip_spec
from trip_spec.validate import (
    discover_targets,
    load_schemas,
    main,
    parse_strict_yaml,
    validate_trip,
)

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "kansai"


def write_trip(tmp_path: Path, files: dict[str, str | bytes]) -> Path:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    return tmp_path


def test_version_matches_pyproject():
    txt = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', txt, flags=re.MULTILINE)
    assert m is not None
    assert m.group(1) == trip_spec.__version__


def test_all_schemas_are_valid_draft_2020_12():
    schemas = load_schemas()
    assert set(schemas) == {
        "common.schema.json",
        "trip.schema.json",
        "bookings.schema.json",
        "day.schema.json",
        "note-frontmatter.schema.json",
    }
    for name, doc in schemas.items():
        assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema", name
        assert doc["$id"] == name, name
        Draft202012Validator.check_schema(doc)


def test_example_kansai_passes_all_strict_flags():
    errs, stats = validate_trip(
        EXAMPLE,
        no_orphans=True,
        flat_pdfs=True,
        no_stray_root_md=True,
        require_referenced_bookings=True,
    )
    assert errs == []
    assert stats == {"days": 3, "bookings": 5, "notes": 1, "attachments": 0}


def test_minimal_trip_and_extensions_allowed(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "trip.yaml": 'schema: 1\ntitle: "Weekend"\nx_custom: {a: 1}\n',
            "bookings.yaml": "bookings: []\nx_note: ok\n",
            "days/d1.yaml": 'date: "2027-06-01"\ntitle: "Day"\nx_tag: chill\nitems:\n  - notes: "Walk"\n    x_id: 42\n',
            "notes/info.md": "---\norder: 1.5\nx_pin: true\n---\nHello.\n",
        },
    )
    errs, stats = validate_trip(
        tmp_path,
        no_orphans=True,
        flat_pdfs=True,
        no_stray_root_md=True,
        require_referenced_bookings=True,
    )
    assert errs == []
    assert stats == {"days": 1, "bookings": 0, "notes": 1, "attachments": 0}


@pytest.mark.parametrize(
    "yaml_text,expected_substr",
    [
        ("a: 1\n---\nb: 2\n", "multiple YAML documents"),
        ("a: &x 1\nb: *x\n", "anchors"),
        ("a: !!str 1\n", "explicit YAML tags"),
        ("<<: {a: 1}\n", "merge keys"),
        ("a: 1\na: 2\n", "duplicate key 'a'"),
        ("? [a, b]\n: 1\n", "plain strings"),
        ("yes: 1\n", "quote mapping key"),
        ("a: True\n", "lowercase true/false"),
        ("a: 0123\n", "ambiguous unquoted numeric literal"),
        ("a: 0x10\n", "ambiguous unquoted numeric literal"),
        ("a: .inf\n", "non-standard numeric literal"),
        ("a: .nan\n", "non-standard numeric literal"),
        ("a: NO\n", "YAML 1.1 parsers read it as bool"),
        ("a: 2027-04-10\n", "YAML 1.1 parsers read it as timestamp"),
        ("a: 14:30\n", "YAML 1.1 parsers read it as int"),
        ("a: 07:45\n", "quote date/time value"),
        ("a: [unclosed\n", "YAML syntax error"),
    ],
)
def test_strict_yaml_parity(yaml_text: str, expected_substr: str):
    errs: list[str] = []
    parse_strict_yaml(yaml_text, "test.yaml", errs)
    assert any(expected_substr in e for e in errs), errs


def test_invalid_numeric_literal_does_not_emit_duplicate_schema_error(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "trip.yaml": 'schema: 1\ntitle: "T"\n',
            "bookings.yaml": 'bookings:\n  - id: b1\n    type: stay\n    title: "Inn"\n    codes:\n      - value: 0123\n',
        },
    )
    errs, _ = validate_trip(tmp_path)
    assert len(errs) == 1
    assert "bookings.yaml:6:" in errs[0]
    assert "0123" in errs[0]


def test_strict_integer_and_quote_hint_and_whitespace_strings(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "trip.yaml": 'schema: 1.0\ntitle: "   "\ntitl: "typo"\n',
            "bookings.yaml": (
                "bookings:\n"
                "  - id: b1\n"
                "    type: stay\n"
                '    title: ""\n'
                "    codes:\n"
                "      - value: 10042\n"
                "    updates:\n"
                '      - date: "2027-04-01"\n'
                '        note: "   "\n'
            ),
            "days/d1.yaml": 'date: "2027-04-10"\ntitle: "D"\norder: 2.0\n',
        },
    )
    errs, _ = validate_trip(tmp_path)
    joined = "\n".join(errs)
    assert "trip.yaml:1: schema: expected integer, got float" in joined
    assert "trip.yaml:2: title: must be a non-empty string" in joined
    assert "trip.yaml:3: trip: unknown key 'titl'" in joined
    assert "bookings.yaml:4: bookings[b1].title: must be a non-empty string" in joined
    assert 'bookings.yaml:6: bookings[b1].codes[0].value: expected string, got int — wrap in quotes ("10042")' in joined
    assert "bookings.yaml:9: bookings[b1].updates[0].note: must be a non-empty string" in joined
    assert "days/d1.yaml:3: order: expected integer, got float" in joined
    # Ensure "" on title doesn't emit duplicate minLength + pattern errors.
    assert sum("bookings[b1].title:" in e for e in errs) == 1


def test_schema_bool_rejected_as_integer(tmp_path: Path):
    write_trip(tmp_path, {"trip.yaml": 'schema: true\ntitle: "T"\n'})
    errs, _ = validate_trip(tmp_path)
    assert any("schema: expected integer, got bool" in e for e in errs)


def test_trailing_newline_rejected_by_ecma_dollar(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "trip.yaml": 'schema: 1\ntitle: "T"\nstart: "2027-04-10\\n"\n',
            "bookings.yaml": (
                "bookings:\n"
                '  - id: "bad-id\\n"\n'
                "    type: other\n"
                '    title: "X"\n'
                "    attachments:\n"
                '      - path: "attachments/..\\n"\n'
            ),
        },
    )
    errs, _ = validate_trip(tmp_path)
    joined = "\n".join(errs)
    assert "trip.yaml:3: start: invalid value" in joined
    assert "bookings.yaml:2:" in joined and "invalid value" in joined
    assert "bookings.yaml:6:" in joined and "invalid value" in joined
    assert "missing file" not in joined


def test_calendar_dates_timezones_and_utc_ordering(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "trip.yaml": 'schema: 1\ntitle: "T"\nstart: "2027-04-12"\nend: "2027-04-10"\ntimezone: "Mars/Olympus"\n',
            "bookings.yaml": (
                "bookings:\n"
                "  - id: bad-date\n"
                "    type: activity\n"
                '    title: "Leap"\n'
                '    start: "2027-02-29"\n'
                '    cancel_by: "2027-04-31T10:00"\n'
                "  - id: eastbound-ok\n"
                "    type: flight\n"
                '    title: "OK"\n'
                '    start: "2027-04-12T18:00"\n'
                '    end: "2027-04-12T11:30"\n'
                '    timezone: "Asia/Tokyo"\n'
                '    end_timezone: "America/Los_Angeles"\n'
                "  - id: eastbound-bad\n"
                "    type: flight\n"
                '    title: "Bad"\n'
                '    start: "2027-04-12T18:00"\n'
                '    end: "2027-04-12T01:00"\n'
                '    timezone: "Asia/Tokyo"\n'
                '    end_timezone: "America/Los_Angeles"\n'
                "  - id: same-tz-bad\n"
                "    type: stay\n"
                '    title: "Bad"\n'
                '    start: "2027-04-12T15:00"\n'
                '    end: "2027-04-12T11:00"\n'
                '    timezone: "Asia/Tokyo"\n'
            ),
        },
    )
    errs, _ = validate_trip(tmp_path)
    joined = "\n".join(errs)
    assert "end (2027-04-10) is before start (2027-04-12)" in joined
    assert "unknown IANA timezone 'Mars/Olympus'" in joined
    assert "invalid calendar date '2027-02-29'" in joined
    assert "invalid calendar date '2027-04-31T10:00'" in joined
    assert "eastbound-ok" not in joined
    assert "bookings[eastbound-bad].end is before start in UTC" in joined
    assert "bookings[same-tz-bad].end is before start" in joined


def test_dependent_required_bounds_enums_and_anyof_oneof(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "trip.yaml": 'schema: 1\ntitle: "T"\ntravelers:\n  - id: alex\n    name: "Alex"\n',
            "bookings.yaml": (
                "bookings:\n"
                "  - id: b1\n"
                "    type: spaceship\n"
                '    title: "X"\n'
                "    travelers: [alex, alex, ghost]\n"
                "    backup_for: b1\n"
                "    location:\n"
                "      lat: 95\n"
                "    cost:\n"
                "      amount: -5\n"
                "    passengers:\n"
                "      - notes: \"missing id and label\"\n"
                "      - traveler: ghost\n"
                "  - id: b2\n"
                "    type: stay\n"
                '    title: "Y"\n'
                "    backup_for: nope\n"
                "  - id: b1\n"
                "    type: stay\n"
                '    title: "Dup"\n'
            ),
            "days/d1.yaml": (
                'date: "2027-04-10"\n'
                'end_date: "2027-04-09"\n'
                "leg: missing-leg\n"
                'title: "D"\n'
                "route:\n"
                "  distance_km: 0\n"
                "bookings:\n"
                "  - id: b1\n"
                "    role: bogus\n"
                "    extra: 1\n"
                "  - 123\n"
                "  - missing-bk\n"
                "items:\n"
                '  - notes: "   "\n'
                "  - bookings: []\n"
                "  - bookings: [b1]\n"
            ),
        },
    )
    errs, _ = validate_trip(tmp_path)
    joined = "\n".join(errs)
    assert "invalid 'spaceship'" in joined
    assert "duplicate value 'alex'" in joined
    assert "unknown traveler 'ghost'" in joined
    assert "backup_for cannot reference itself" in joined
    assert "backup_for: unknown booking 'nope'" in joined
    assert "duplicate booking id 'b1'" in joined
    assert "'lng' is required when 'lat' is set" in joined
    assert "lat: must be <= 90" in joined
    assert "'currency' is required when 'amount' is set" in joined
    assert "amount: must be >= 0" in joined
    assert "passengers[0]: requires at least one of: 'traveler', 'label'" in joined
    assert "end_date (2027-04-09) is before date (2027-04-10)" in joined
    assert "unknown leg 'missing-leg'" in joined
    assert "distance_km: must be > 0" in joined
    assert "days/d1.yaml:9: bookings[0].role: invalid 'bogus'" in joined
    assert "days/d1.yaml:10: bookings[0]: unknown key 'extra'" in joined
    assert "days/d1.yaml:11: bookings[1]: expected string or mapping, got int" in joined
    assert "unknown booking 'missing-bk'" in joined
    assert "items[0]: requires at least one of: non-empty 'notes', non-empty 'bookings'" in joined
    assert "items[1]: requires at least one of: non-empty 'notes', non-empty 'bookings'" in joined
    assert "items[2]" not in joined


def test_markdown_links_attachments_and_policy_flags(tmp_path: Path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        trip = write_trip(
            tmp_path,
            {
                "trip.yaml": 'schema: 1\ntitle: "T"\n',
                "stray.md": "hello\n",
                "bookings.yaml": (
                    "bookings:\n"
                    "  - id: used\n"
                    "    type: stay\n"
                    '    title: "Used"\n'
                    "    attachments:\n"
                    '      - path: "attachments/ok.pdf"\n'
                    '      - path: "attachments/../trip.yaml"\n'
                    '      - path: "attachments/./ok.pdf"\n'
                    '      - path: "attachments/missing.pdf"\n'
                    "  - id: unused\n"
                    "    type: activity\n"
                    '    title: "Unused"\n'
                    "  - id: gone\n"
                    "    type: activity\n"
                    "    status: cancelled\n"
                    '    title: "Cancelled"\n'
                ),
                "days/d1.yaml": (
                    'date: "2027-04-10"\n'
                    'title: "D"\n'
                    "bookings: [used]\n"
                    "notes: |\n"
                    "  Good [note](../notes/n.md) and [ok](../attachments/ok.pdf).\n"
                    "  Bad [js](javascript:alert(1)) and [root](/etc/passwd).\n"
                    "  Escape [up](../../outside.txt) and [sym](../attachments/link.pdf).\n"
                    "  <!-- [ignored](./nope.md) -->\n"
                    "  `[code](./nope.md)`\n"
                ),
                "notes/n.md": "---\ntitle: \"N\"\nbad_key: 1\n---\nLine 5 [broken](./missing.md)\n",
                "checklist.md": "<<<<<<< HEAD\n- [ ] Task\n",
                "attachments/ok.pdf": b"%PDF-1.4\n",
                "attachments/orphan.pdf": b"%PDF-1.4\n",
                "attachments/Bad Name.PDF": b"%PDF-1.4\n",
                "attachments/sub/nested.pdf": b"%PDF-1.4\n",
                "attachments/.hidden/skip.txt": b"ignore",
            },
        )
        (trip / "attachments" / "link.pdf").symlink_to(outside)

        errs, stats = validate_trip(
            trip,
            no_orphans=True,
            flat_pdfs=True,
            no_stray_root_md=True,
            require_referenced_bookings=True,
        )
        joined = "\n".join(errs)
        assert stats["attachments"] == 5  # .hidden/skip.txt excluded
        assert "stray.md:1: unexpected root Markdown file" in joined
        assert "attachments/../trip.yaml" in joined
        assert "attachments/./ok.pdf" in joined
        assert "missing file 'attachments/missing.pdf'" in joined
        assert "booking 'unused' is not referenced" in joined
        assert "'gone'" not in joined
        assert "days/d1.yaml:6: disallowed link scheme 'javascript'" in joined
        assert "days/d1.yaml:6: root/protocol-relative link not allowed" in joined
        assert "days/d1.yaml:7: relative link escapes trip root: '../../outside.txt'" in joined
        assert "days/d1.yaml:7: relative link escapes trip root: '../attachments/link.pdf'" in joined
        assert "nope.md" not in joined
        assert "notes/n.md:3: frontmatter: unknown key 'bad_key'" in joined
        assert "notes/n.md:5: broken relative link './missing.md'" in joined
        assert "checklist.md:1: unresolved Git conflict marker" in joined
        assert "attachments/orphan.pdf:1: unreferenced attachment" in joined
        assert "attachments/Bad Name.PDF:1: attachment must be a flat lowercase .pdf" in joined
        assert "attachments/sub/nested.pdf:1: attachment must be a flat lowercase .pdf" in joined
        assert "skip.txt" not in joined
    finally:
        outside.unlink(missing_ok=True)


def test_stray_root_md_and_nested_attachments_allowed_without_flags(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "trip.yaml": 'schema: 1\ntitle: "T"\n',
            "plan.md": "ignored unless --no-stray-root-md\n",
            "attachments/sub/note.txt": "ok",
        },
    )
    errs, _ = validate_trip(tmp_path)
    assert errs == []
    errs_strict, _ = validate_trip(tmp_path, no_stray_root_md=True)
    assert any("plan.md:1: unexpected root Markdown file" in e for e in errs_strict)


def test_directory_hygiene_and_discovery(tmp_path: Path):
    write_trip(
        tmp_path,
        {
            "alpha/trip.yaml": 'schema: 1\ntitle: "Alpha"\n',
            "alpha/bookings.yml": "bookings: []\n",
            "alpha/days/bad.yml": 'date: "2027-01-01"\ntitle: "B"\n',
            "alpha/days/sub/x.yaml": 'date: "2027-01-01"\ntitle: "X"\n',
            "alpha/notes/sub/x.md": "hi\n",
            "alpha/notes/unclosed.md": "---\ntitle: Oops\n",
            "beta/trip.yml": 'schema: 1\ntitle: "Beta"\n',
            "docs/readme.md": "not a trip\n",
            "attachments/trip.yaml": "ignored folder name\n",
        },
    )
    trips, disc_errs = discover_targets(tmp_path)
    assert [prefix for _, prefix in trips] == ["alpha/"]
    assert disc_errs == ["beta/trip.yml:1: use trip.yaml, not trip.yml"]

    errs, _ = validate_trip(tmp_path / "alpha", "alpha/")
    joined = "\n".join(errs)
    assert "alpha/bookings.yml:1: use .yaml extension" in joined
    assert "alpha/days/bad.yml:1: use .yaml extension" in joined
    assert "alpha/days/sub:1: subdirectories inside days/" in joined
    assert "alpha/notes/sub:1: subdirectories inside notes/" in joined
    assert "alpha/notes/unclosed.md:1: unclosed YAML frontmatter" in joined


def test_cli_exit_codes(tmp_path: Path, capsys):
    assert main([
        "--no-orphans", "--flat-pdfs", "--no-stray-root-md",
        "--require-referenced-bookings", str(EXAMPLE),
    ]) == 0
    assert "OK — kansai: 3 days, 5 bookings, 1 notes, 0 attachments" in capsys.readouterr().out

    assert main([str(tmp_path)]) == 1
    assert "no trip.yaml found" in capsys.readouterr().out

    # Multi-trip root discovery via examples/
    assert main([str(ROOT / "examples")]) == 0
    assert "OK — kansai:" in capsys.readouterr().out

    # Copy example and test non-UTF-8 detection.
    bad = tmp_path / "bad"
    shutil.copytree(EXAMPLE, bad)
    (bad / "checklist.md").write_bytes(b"\xff\xfe")
    assert main([str(bad)]) == 1
    assert "invalid UTF-8" in capsys.readouterr().out
