#!/usr/bin/env python3
"""Generate the schema reference tables inside SPEC.md from schema/*.schema.json.

Uses only the Python standard library. Fails if any schema property or $def
lacks a description or is omitted from the generated sections.

Usage:
    python3 tools/gen_spec_tables.py          # rewrite SPEC.md in place
    python3 tools/gen_spec_tables.py --check  # exit 1 if SPEC.md is stale
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
MARKER_RE = re.compile(
    r"(<!-- BEGIN GENERATED: ([a-z0-9-]+) -->\n)([\s\S]*?)(<!-- END GENERATED: \2 -->)"
)


def load_schemas(schema_dir: Path) -> dict[str, dict[str, Any]]:
    return {
        p.name: json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(schema_dir.glob("*.schema.json"))
    }


def _esc_cell(text: str) -> str:
    """Escape pipes and collapse newlines for a GFM table cell."""
    return " ".join(text.strip().splitlines()).replace("|", r"\|")


def _fmt_literal(val: Any) -> str:
    if isinstance(val, bool):
        return "`true`" if val else "`false`"
    if isinstance(val, str):
        return f"`{val}`"
    return f"`{json.dumps(val)}`"


def _resolve_ref(schemas: dict[str, dict[str, Any]], ref: str, cur_file: str) -> tuple[str, dict[str, Any]]:
    file_part, _, frag = ref.partition("#")
    target_file = file_part or cur_file
    node: Any = schemas[target_file]
    if frag:
        for seg in frag.lstrip("/").split("/"):
            node = node[seg.replace("~1", "/").replace("~0", "~")]
    return target_file, node


def _type_label(schemas: dict[str, dict[str, Any]], prop: dict[str, Any], cur_file: str) -> str:
    if "enum" in prop:
        return "enum"
    if "$ref" in prop:
        _tf, target = _resolve_ref(schemas, prop["$ref"], cur_file)
        title = target.get("title")
        if title:
            return f"`{title}`" if target.get("type") == "object" else title
        return str(target.get("type", "any"))
    if "oneOf" in prop:
        return " or ".join(_type_label(schemas, b, cur_file) for b in prop["oneOf"])
    t = prop.get("type")
    if t == "array":
        items = prop.get("items", {})
        if isinstance(items, dict):
            if "oneOf" in items:
                return f"list of ({_type_label(schemas, items, cur_file)})"
            return f"list of {_type_label(schemas, items, cur_file)}"
        return "list"
    if isinstance(t, str):
        return t
    return "any"


def _anyof_info(obj_schema: dict[str, Any]) -> tuple[set[str], str | None]:
    branches = obj_schema.get("anyOf")
    if not branches or not all(isinstance(b, dict) and "required" in b for b in branches):
        return set(), None
    cond_keys: set[str] = set()
    parts: list[str] = []
    for b in branches:
        bprops = b.get("properties", {})
        for k in b["required"]:
            cond_keys.add(k)
            bp = bprops.get(k, {})
            if bp.get("pattern") == r"\S" or bp.get("minLength", 0) >= 1 or bp.get("minItems", 0) >= 1:
                parts.append(f"non-empty `{k}`")
            else:
                parts.append(f"`{k}`")
    if len(parts) == 2:
        note = f"At least one of {parts[0]} or {parts[1]} is required."
    else:
        note = f"At least one of {', '.join(parts[:-1])}, or {parts[-1]} is required."
    return cond_keys, note


def _notes_for(
    prop: dict[str, Any],
    *,
    dep_reqs: list[str] | None = None,
    req_when: list[str] | None = None,
    anyof_note: str | None = None,
    is_markdown_ref: bool = False,
) -> str:
    parts: list[str] = []
    if "const" in prop:
        parts.append(f"Must be {_fmt_literal(prop['const'])}.")
    if "enum" in prop:
        vals = ", ".join(_fmt_literal(v) for v in prop["enum"])
        parts.append(f"One of: {vals}.")
    if "default" in prop:
        parts.append(f"Default: {_fmt_literal(prop['default'])}.")
    if is_markdown_ref and (prop.get("pattern") == r"\S" or prop.get("minLength", 0) >= 1):
        parts.append("Non-empty.")
    if "minimum" in prop and "maximum" in prop:
        parts.append(f"Range: `{prop['minimum']}..{prop['maximum']}`.")
    elif "minimum" in prop:
        parts.append(f"Must be `>= {prop['minimum']}`.")
    elif "maximum" in prop:
        parts.append(f"Must be `<= {prop['maximum']}`.")
    if "exclusiveMinimum" in prop:
        parts.append(f"Must be `> {prop['exclusiveMinimum']}`.")
    if "exclusiveMaximum" in prop:
        parts.append(f"Must be `< {prop['exclusiveMaximum']}`.")
    if prop.get("minItems") == 1:
        parts.append("Non-empty.")
    elif isinstance(prop.get("minItems"), int) and prop["minItems"] > 1:
        parts.append(f"At least {prop['minItems']} items.")
    if prop.get("uniqueItems"):
        parts.append("Items must be unique.")
    mutual = [r for r in (dep_reqs or []) if r in (req_when or [])]
    only_dep = [r for r in (dep_reqs or []) if r not in mutual]
    only_when = [r for r in (req_when or []) if r not in mutual]
    if mutual:
        parts.append("Must be paired with " + ", ".join(f"`{r}`" for r in mutual) + ".")
    if only_dep:
        parts.append("Requires " + ", ".join(f"`{r}`" for r in only_dep) + ".")
    if only_when:
        parts.append("Required when " + " or ".join(f"`{r}`" for r in only_when) + " is set.")
    if anyof_note:
        parts.append(anyof_note)
    desc = prop.get("description", "").strip()
    if desc:
        parts.append(desc)
    return _esc_cell(" ".join(parts))


def _collect_object_rows(
    schemas: dict[str, dict[str, Any]],
    obj_schema: dict[str, Any],
    schema_file: str,
    ptr_prefix: str,
    field_prefix: str,
    rendered: set[str],
    *,
    recurse: bool = True,
    skip_recurse: set[str] | None = None,
) -> list[str]:
    required = set(obj_schema.get("required", []))
    dep_map: dict[str, list[str]] = obj_schema.get("dependentRequired", {})
    rev_dep: dict[str, list[str]] = {}
    for src, targets in dep_map.items():
        for tgt in targets:
            rev_dep.setdefault(tgt, []).append(src)
    cond_keys, anyof_note = _anyof_info(obj_schema)
    rows: list[str] = []

    for name, prop in obj_schema.get("properties", {}).items():
        ptr = f"{schema_file}#{ptr_prefix}/properties/{name}"
        rendered.add(ptr)
        full_name = f"{field_prefix}{name}"
        if name in required:
            req = "yes"
        elif name in cond_keys or name in rev_dep:
            req = "cond."
        else:
            req = "no"
        tlabel = _esc_cell(_type_label(schemas, prop, schema_file))
        is_md_ref = prop.get("$ref") == "common.schema.json#/$defs/markdown"
        notes = _notes_for(
            prop,
            dep_reqs=dep_map.get(name),
            req_when=rev_dep.get(name),
            anyof_note=anyof_note if name in cond_keys else None,
            is_markdown_ref=is_md_ref,
        )
        rows.append(f"| `{full_name}` | {tlabel} | {req} | {notes} |")

        if recurse and (not skip_recurse or name not in skip_recurse):
            rows.extend(
                _collect_nested_rows(
                    schemas, prop, schema_file, f"{ptr_prefix}/properties/{name}", full_name, rendered
                )
            )
    return rows


def _collect_nested_rows(
    schemas: dict[str, dict[str, Any]],
    prop: dict[str, Any],
    schema_file: str,
    ptr: str,
    full_name: str,
    rendered: set[str],
) -> list[str]:
    if prop.get("type") == "object" and "properties" in prop:
        return _collect_object_rows(schemas, prop, schema_file, ptr, f"{full_name}.", rendered)
    if prop.get("type") == "array" and isinstance(prop.get("items"), dict):
        items = prop["items"]
        if items.get("type") == "object" and "properties" in items:
            return _collect_object_rows(
                schemas, items, schema_file, f"{ptr}/items", f"{full_name}[].", rendered
            )
        if "oneOf" in items:
            out: list[str] = []
            for idx, branch in enumerate(items["oneOf"]):
                if branch.get("type") == "object" and "properties" in branch:
                    out.extend(
                        _collect_object_rows(
                            schemas, branch, schema_file, f"{ptr}/items/oneOf/{idx}",
                            f"{full_name}[].", rendered,
                        )
                    )
            return out
    return []


def _table(rows: list[str]) -> str:
    return "\n".join(["| Field | Type | Req | Notes |", "|---|---|---|---|", *rows]) + "\n"


def _expected_pointers(schemas: dict[str, dict[str, Any]]) -> tuple[set[str], list[str]]:
    expected: set[str] = set()
    missing_desc: list[str] = []

    def walk(node: Any, sfile: str, ptr: str) -> None:
        if not isinstance(node, dict):
            return
        if "properties" in node and not ptr.endswith(tuple(f"/anyOf/{i}" for i in range(10))):
            for k, v in node["properties"].items():
                p = f"{sfile}#{ptr}/properties/{k}"
                expected.add(p)
                if not isinstance(v, dict) or not v.get("description", "").strip():
                    missing_desc.append(p)
                walk(v, sfile, f"{ptr}/properties/{k}")
        if isinstance(node.get("items"), dict):
            walk(node["items"], sfile, f"{ptr}/items")
        for idx, b in enumerate(node.get("oneOf", [])):
            walk(b, sfile, f"{ptr}/oneOf/{idx}")
        for k, v in node.get("$defs", {}).items():
            p = f"{sfile}#{ptr}/$defs/{k}"
            expected.add(p)
            if not isinstance(v, dict) or not v.get("description", "").strip():
                missing_desc.append(p)
            walk(v, sfile, f"{ptr}/$defs/{k}")

    for sfile, doc in schemas.items():
        walk(doc, sfile, "")
    return expected, missing_desc


def build_sections(schemas: dict[str, dict[str, Any]]) -> dict[str, str]:
    rendered: set[str] = set()
    common_defs = schemas["common.schema.json"]["$defs"]

    # 1. common-scalars
    scalar_rows = ["| Type | Pattern / Constraint | Description |", "|---|---|---|"]
    for name, d in common_defs.items():
        if d.get("type") == "object":
            continue
        rendered.add(f"common.schema.json#/$defs/{name}")
        label = d.get("title", name)
        if "pattern" in d and d["pattern"] != r"\S":
            constraint = f"`{_esc_cell(d['pattern'])}`"
        elif d.get("contentMediaType"):
            constraint = f"`{d['contentMediaType']}`"
        elif d.get("pattern") == r"\S":
            constraint = "non-whitespace"
        else:
            constraint = "—"
        scalar_rows.append(f"| {label} | {constraint} | {_esc_cell(d['description'])} |")

    # 2. common-objects
    obj_rows: list[str] = []
    for name, d in common_defs.items():
        if d.get("type") != "object":
            continue
        rendered.add(f"common.schema.json#/$defs/{name}")
        obj_rows.extend(
            _collect_object_rows(
                schemas, d, "common.schema.json", f"/$defs/{name}", f"{name}.", rendered
            )
        )

    # 3. trip
    trip_rows = _collect_object_rows(schemas, schemas["trip.schema.json"], "trip.schema.json", "", "", rendered)

    # 4. bookings (top-level + bookings[] + nested objects)
    bk_doc = schemas["bookings.schema.json"]
    rendered.add("bookings.schema.json#/properties/bookings")
    bk_item = bk_doc["properties"]["bookings"]["items"]
    bk_rows = _collect_object_rows(
        schemas, bk_item, "bookings.schema.json", "/properties/bookings/items", "", rendered, recurse=False
    )
    bk_nested_rows: list[str] = []
    for name, prop in bk_item["properties"].items():
        bk_nested_rows.extend(
            _collect_nested_rows(
                schemas, prop, "bookings.schema.json",
                f"/properties/bookings/items/properties/{name}", name, rendered,
            )
        )

    # 5. day + day-items
    day_doc = schemas["day.schema.json"]
    day_rows = _collect_object_rows(
        schemas, day_doc, "day.schema.json", "", "", rendered, skip_recurse={"items"}
    )
    day_item_rows = _collect_object_rows(
        schemas, day_doc["properties"]["items"]["items"],
        "day.schema.json", "/properties/items/items", "", rendered,
    )

    # 6. note-frontmatter
    fm_rows = _collect_object_rows(
        schemas, schemas["note-frontmatter.schema.json"], "note-frontmatter.schema.json", "", "", rendered
    )

    expected, missing_desc = _expected_pointers(schemas)
    if missing_desc:
        raise ValueError("Schema entries missing description:\n  " + "\n  ".join(sorted(missing_desc)))
    undocumented = expected - rendered
    if undocumented:
        raise ValueError("Schema entries omitted from SPEC.md tables:\n  " + "\n  ".join(sorted(undocumented)))

    bk_top_desc = bk_doc["properties"]["bookings"]["description"].strip()
    bk_req = "required" if "bookings" in bk_doc.get("required", []) else "optional"
    return {
        "common-scalars": "\n".join(scalar_rows) + "\n",
        "common-objects": _table(obj_rows),
        "trip": _table(trip_rows),
        "bookings": f"Top-level key: `bookings` ({bk_req}) — {bk_top_desc}\n\nEach entry in `bookings`:\n\n" + _table(bk_rows),
        "bookings-nested": _table(bk_nested_rows),
        "day": _table(day_rows),
        "day-items": _table(day_item_rows),
        "note-frontmatter": _table(fm_rows),
    }


def render_spec(spec_text: str, sections: dict[str, str]) -> str:
    seen: set[str] = set()

    def repl(match: re.Match[str]) -> str:
        name = match.group(2)
        if name not in sections:
            raise ValueError(f"Unknown generated section marker in SPEC.md: {name!r}")
        seen.add(name)
        return f"{match.group(1)}{sections[name]}{match.group(4)}"

    updated = MARKER_RE.sub(repl, spec_text)
    missing = set(sections) - seen
    if missing:
        raise ValueError(f"Missing generated section markers in SPEC.md: {sorted(missing)}")
    return updated


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate SPEC.md field tables from schema/*.schema.json.")
    ap.add_argument("--check", action="store_true", help="Exit non-zero if SPEC.md is out of date.")
    ap.add_argument("--schema-dir", type=Path, default=ROOT / "schema")
    ap.add_argument("--spec", type=Path, default=ROOT / "SPEC.md")
    args = ap.parse_args(argv)

    try:
        schemas = load_schemas(args.schema_dir)
        sections = build_sections(schemas)
        current = args.spec.read_text(encoding="utf-8")
        updated = render_spec(current, sections)
    except ValueError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1

    if args.check:
        if updated != current:
            sys.stderr.write(
                f"error: {args.spec} is out of date; run `python3 tools/gen_spec_tables.py`\n"
            )
            return 1
        print(f"OK — {args.spec.name} matches schema/*.schema.json")
        return 0

    if updated != current:
        args.spec.write_text(updated, encoding="utf-8")
        print(f"Updated {args.spec.name}")
    else:
        print(f"Unchanged — {args.spec.name} is already up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
