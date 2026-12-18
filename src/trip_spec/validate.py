#!/usr/bin/env python3
"""Reference validator for the Trip Repository Specification (schema: 1).

Structural rules (fields, types, enums, bounds, patterns, unknown keys) are
loaded directly from ``schema/*.schema.json`` (JSON Schema Draft 2020-12).
This module adds what JSON Schema cannot express:

- Strict YAML 1.2 Core Schema subset and YAML 1.1 / 1.2 quoting parity
- Exact 1-indexed source line numbers for diagnostics
- Strict integer vs. float distinction (``1.0`` is not a YAML integer)
- ECMA-262 end-of-string semantics for ``$`` in schema ``pattern`` regexes
- Real calendar dates, IANA timezones, and UTC ordering across timezones
- Cross-field and cross-file references (travelers, legs, bookings, backups)
- Markdown link schemes, relative-path containment, and attachment existence
- Git conflict markers and optional repository-policy flags
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from functools import lru_cache
from importlib import resources
import json
import math
from pathlib import Path
import posixpath
import re
import sys
from typing import Any
from urllib.parse import unquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jsonschema import Draft202012Validator, ValidationError
from jsonschema.validators import extend as extend_validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
import yaml

from . import __version__

SCHEMA_BASE_URI = "https://trip-spec.invalid/schema/"

DATE_RE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})\Z")
DATETIME_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([01][0-9]|2[0-3]):([0-5][0-9])\Z"
)
TIME_LIKE_RE = re.compile(r"^[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?\Z")
DATE_LIKE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(?:\Z|[Tt ])")
SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")
ALLOWED_SCHEMES = {"http", "https", "mailto", "tel"}
CONFLICT_RE = re.compile(r"^(<<<<<<<|=======|>>>>>>>)(\s|$)")
FENCE_RE = re.compile(r"^ {0,3}```")
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(((?:[^()\s]+|\([^()\s]*\))+)\)")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
FLAT_PDF_RE = re.compile(r"^[^\s/\\)]+\.pdf\Z")
ALLOWED_ROOT_MD = {"checklist.md", "agents.md", "readme.md", "license.md", "contributing.md"}

YAML12_NULL = {"", "~", "null", "Null", "NULL"}
YAML12_BOOL = {"true", "True", "TRUE", "false", "False", "FALSE"}
YAML12_INT_RE = re.compile(r"^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)\Z")
YAML12_FLOAT_RE = re.compile(
    r"^(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))\Z"
)
PLAIN_DEC_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)\Z")
PLAIN_DEC_NUM_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?\Z")

try:
    ZoneInfo("UTC")
    HAS_TZDATA = True
except ZoneInfoNotFoundError:
    HAS_TZDATA = False


def _ecma_dollar_to_python(pattern: str) -> str:
    """Replace unescaped ``$`` outside character classes with ``\\Z``.

    Python's ``re`` lets ``$`` match right before a trailing newline, whereas
    JSON Schema's ECMA-262 regex dialect (without ``/m``) matches only EOF.
    """
    out: list[str] = []
    in_class = False
    escaped = False
    for ch in pattern:
        if escaped:
            out.append(ch)
            escaped = False
        elif ch == "\\":
            out.append(ch)
            escaped = True
        elif in_class:
            if ch == "]":
                in_class = False
            out.append(ch)
        elif ch == "[":
            in_class = True
            out.append(ch)
        elif ch == "$":
            out.append(r"\Z")
        else:
            out.append(ch)
    return "".join(out)


def _is_strict_integer(_checker: Any, instance: Any) -> bool:
    return isinstance(instance, int) and not isinstance(instance, bool)


def _validate_pattern(validator: Any, patrn: str, instance: Any, _schema: Any):
    if validator.is_type(instance, "string") and not re.search(
        _ecma_dollar_to_python(patrn), instance
    ):
        yield ValidationError(f"{instance!r} does not match {patrn!r}")


_YamlDraft202012Validator = extend_validator(
    Draft202012Validator,
    validators={"pattern": _validate_pattern},
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", _is_strict_integer),
)


def _iter_schema_texts() -> dict[str, str]:
    """Read bundled ``schema/*.schema.json`` (wheel) or repo-root ``schema/`` (source)."""
    pkg_dir = resources.files("trip_spec").joinpath("schema")
    if pkg_dir.is_dir():
        found = {
            entry.name: entry.read_text(encoding="utf-8")
            for entry in pkg_dir.iterdir()
            if entry.is_file() and entry.name.endswith(".schema.json")
        }
        if found:
            return dict(sorted(found.items()))
    repo_dir = Path(__file__).resolve().parents[2] / "schema"
    if repo_dir.is_dir():
        return {
            p.name: p.read_text(encoding="utf-8")
            for p in sorted(repo_dir.glob("*.schema.json"))
        }
    raise RuntimeError("Could not locate trip-spec schema/*.schema.json files")


@lru_cache(maxsize=1)
def load_schemas() -> dict[str, dict[str, Any]]:
    """Return parsed JSON Schema documents keyed by filename."""
    return {name: json.loads(text) for name, text in _iter_schema_texts().items()}


@lru_cache(maxsize=1)
def _schema_registry() -> Registry:
    reg: Registry = Registry()
    for name, doc in load_schemas().items():
        # Strip relative $id only when binding to the synthetic offline base URI
        # so sibling $refs always resolve locally without network access.
        bound = dict(doc)
        bound["$id"] = f"{SCHEMA_BASE_URI}{name}"
        reg = reg.with_resource(bound["$id"], Resource.from_contents(bound, default_specification=DRAFT202012))
    return reg


@lru_cache(maxsize=None)
def get_validator(schema_name: str) -> Draft202012Validator:
    """Return a compiled offline Draft 2020-12 validator for ``schema_name``."""
    schemas = load_schemas()
    if schema_name not in schemas:
        raise KeyError(f"Unknown schema: {schema_name}")
    bound = dict(schemas[schema_name])
    bound["$id"] = f"{SCHEMA_BASE_URI}{schema_name}"
    return _YamlDraft202012Validator(bound, registry=_schema_registry())


class _StrictSafeLoader(yaml.SafeLoader):
    """SafeLoader used purely for composing YAML nodes with YAML 1.1 implicit tags."""


class YVal:
    """Parsed YAML value carrying its 1-indexed source line and scalar style."""

    __slots__ = ("kind", "value", "line", "raw", "style", "key_lines")

    def __init__(self, kind, value, line, raw=None, style=None, key_lines=None):
        self.kind = kind  # "map" | "seq" | "str" | "int" | "float" | "bool" | "null" | "invalid"
        self.value = value
        self.line = line
        self.raw = raw
        self.style = style
        self.key_lines = key_lines or {}


def _yaml12_plain_kind(raw: str) -> str:
    if raw in YAML12_NULL:
        return "null"
    if raw in YAML12_BOOL:
        return "bool"
    if YAML12_INT_RE.match(raw):
        return "int"
    if YAML12_FLOAT_RE.match(raw):
        return "float"
    return "str"


def _strip_html_comments_outside_fences(text: str) -> str:
    if "<!--" not in text:
        return text
    parts = re.split(
        r"(^ {0,3}```[\s\S]*?^ {0,3}```[^\r\n]*|^ {0,3}```[\s\S]*$)",
        text,
        flags=re.MULTILINE,
    )
    for i in range(0, len(parts), 2):
        parts[i] = HTML_COMMENT_RE.sub(lambda m: re.sub(r"[^\r\n]", "", m.group(0)), parts[i])
    return "".join(parts)


def _check_conflicts(text: str, rel: str, errors: list[str], line_offset: int = 0) -> None:
    in_fence = False
    for idx, line in enumerate(text.splitlines(), 1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence and CONFLICT_RE.match(line):
            errors.append(f"{rel}:{idx + line_offset}: unresolved Git conflict marker")


def parse_strict_yaml(
    text: str, rel: str, errors: list[str], line_offset: int = 0
) -> YVal | None:
    """Parse a single YAML document enforcing YAML 1.2 Core + YAML 1.1 quoting parity."""
    doc_count = 0
    bad_syntax = False
    try:
        for ev in yaml.parse(text, Loader=_StrictSafeLoader):
            ln = ev.start_mark.line + 1 + line_offset
            if isinstance(ev, yaml.DocumentStartEvent):
                doc_count += 1
                if doc_count > 1:
                    errors.append(f"{rel}:{ln}: multiple YAML documents are not allowed")
                    bad_syntax = True
            elif isinstance(ev, yaml.AliasEvent):
                errors.append(f"{rel}:{ln}: YAML aliases (*{ev.anchor}) are not allowed")
                bad_syntax = True
            else:
                anchor = getattr(ev, "anchor", None)
                if anchor is not None:
                    errors.append(f"{rel}:{ln}: YAML anchors (&{anchor}) are not allowed")
                    bad_syntax = True
                tag = getattr(ev, "tag", None)
                if tag is not None:
                    errors.append(f"{rel}:{ln}: explicit YAML tags ({tag}) are not allowed")
                    bad_syntax = True
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        ln = (mark.line + 1 + line_offset) if mark is not None else (1 + line_offset)
        msg = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        errors.append(f"{rel}:{ln}: YAML syntax error: {msg}")
        return None

    if bad_syntax:
        return None

    try:
        root = yaml.compose(text, Loader=_StrictSafeLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        ln = (mark.line + 1 + line_offset) if mark is not None else (1 + line_offset)
        msg = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        errors.append(f"{rel}:{ln}: YAML syntax error: {msg}")
        return None

    if root is None:
        return YVal("null", None, 1 + line_offset)

    def convert(node: yaml.Node) -> YVal:
        ln = node.start_mark.line + 1 + line_offset
        if isinstance(node, yaml.MappingNode):
            out: dict[str, YVal] = {}
            klines: dict[str, int] = {}
            for k_node, v_node in node.value:
                k_ln = k_node.start_mark.line + 1 + line_offset
                if not isinstance(k_node, yaml.ScalarNode):
                    errors.append(f"{rel}:{k_ln}: mapping keys must be plain strings")
                    continue
                if k_node.style is None and k_node.value == "<<":
                    errors.append(f"{rel}:{k_ln}: YAML merge keys (<<) are not allowed")
                    continue
                if k_node.style is None and (
                    _yaml12_plain_kind(k_node.value) != "str"
                    or k_node.tag != "tag:yaml.org,2002:str"
                ):
                    errors.append(
                        f"{rel}:{k_ln}: quote mapping key {k_node.value!r} so it stays a string"
                    )
                key = k_node.value
                if key in out:
                    errors.append(
                        f"{rel}:{k_ln}: duplicate key {key!r} (first seen at line {klines[key]})"
                    )
                    continue
                out[key] = convert(v_node)
                klines[key] = k_ln
            return YVal("map", out, ln, key_lines=klines)

        if isinstance(node, yaml.SequenceNode):
            return YVal("seq", [convert(c) for c in node.value], ln)

        assert isinstance(node, yaml.ScalarNode)
        raw = node.value
        if node.style is not None:
            return YVal("str", raw, ln, raw=raw, style=node.style)

        k12 = _yaml12_plain_kind(raw)
        tag11 = node.tag
        if k12 == "null":
            return YVal("null", None, ln, raw=raw)
        if k12 == "bool":
            if raw not in ("true", "false"):
                errors.append(
                    f"{rel}:{ln}: use lowercase true/false instead of {raw!r} (or quote as string)"
                )
            return YVal("bool", raw.lower() == "true", ln, raw=raw)
        if k12 == "int":
            if not PLAIN_DEC_INT_RE.match(raw):
                errors.append(
                    f'{rel}:{ln}: ambiguous unquoted numeric literal {raw!r} — quote it if it is a string (e.g. "{raw}") or write a plain decimal integer'
                )
                return YVal("invalid", raw, ln, raw=raw)
            return YVal("int", int(raw), ln, raw=raw)
        if k12 == "float":
            if not PLAIN_DEC_NUM_RE.match(raw):
                errors.append(
                    f"{rel}:{ln}: non-standard numeric literal {raw!r} — use a finite decimal number or quote it as a string"
                )
                return YVal("invalid", raw, ln, raw=raw)
            val = float(raw)
            if not math.isfinite(val):
                errors.append(f"{rel}:{ln}: number {raw!r} must be finite")
                return YVal("invalid", raw, ln, raw=raw)
            return YVal("float", val, ln, raw=raw)

        if tag11 != "tag:yaml.org,2002:str":
            short_tag = tag11.rsplit(":", 1)[-1]
            errors.append(
                f'{rel}:{ln}: quote {raw!r} (e.g. "{raw}") — YAML 1.1 parsers read it as {short_tag}'
            )
            return YVal("str", raw, ln, raw=raw)
        if TIME_LIKE_RE.match(raw) or DATE_LIKE_RE.match(raw):
            errors.append(
                f'{rel}:{ln}: quote date/time value "{raw}" for YAML 1.1/1.2 consistency'
            )
        return YVal("str", raw, ln, raw=raw)

    return convert(root)


def _to_plain(node: YVal, path: tuple[Any, ...], invalid_paths: set[tuple[Any, ...]]) -> Any:
    if node.kind == "map":
        return {k: _to_plain(v, path + (k,), invalid_paths) for k, v in node.value.items()}
    if node.kind == "seq":
        return [_to_plain(v, path + (i,), invalid_paths) for i, v in enumerate(node.value)]
    if node.kind == "invalid":
        invalid_paths.add(path)
        return None
    return node.value


def _node_at(root: YVal, path: tuple[Any, ...]) -> YVal:
    cur = root
    for seg in path:
        if isinstance(seg, str) and cur.kind == "map" and seg in cur.value:
            cur = cur.value[seg]
        elif isinstance(seg, int) and cur.kind == "seq" and 0 <= seg < len(cur.value):
            cur = cur.value[seg]
        else:
            break
    return cur


def _format_ctx(root: YVal, path: tuple[Any, ...], root_label: str) -> str:
    if not path:
        return root_label
    parts: list[str] = []
    cur = root
    for idx, seg in enumerate(path):
        if isinstance(seg, str):
            parts.append(f".{seg}" if parts else seg)
            if cur.kind == "map" and seg in cur.value:
                cur = cur.value[seg]
        else:
            label = str(seg)
            if cur.kind == "seq" and 0 <= seg < len(cur.value):
                cur = cur.value[seg]
                if (
                    root_label == "bookings.yaml"
                    and idx == 1
                    and path[0] == "bookings"
                    and cur.kind == "map"
                    and "id" in cur.value
                    and cur.value["id"].kind == "str"
                    and _is_slug(cur.value["id"].value)
                ):
                    label = cur.value["id"].value
            parts.append(f"[{label}]")
    prefix = f"{root_label}." if root_label == "frontmatter" else ""
    return prefix + "".join(parts)


_JSON_TYPE_NAMES = {
    "object": "mapping",
    "array": "list",
    "string": "string",
    "integer": "integer",
    "number": "number",
    "boolean": "boolean (true/false)",
    "null": "null",
}
_KIND_TO_JSON_TYPE = {
    "map": "object",
    "seq": "array",
    "str": "string",
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "null": "null",
}


def _resolve_ref(ref: str, current_file: str) -> tuple[str, dict[str, Any]]:
    schemas = load_schemas()
    file_part, _, frag = ref.partition("#")
    target_file = file_part or current_file
    doc: Any = schemas[target_file]
    if frag:
        for seg in frag.lstrip("/").split("/"):
            seg = seg.replace("~1", "/").replace("~0", "~")
            doc = doc[seg]
    return target_file, doc


def _branch_json_type(branch: dict[str, Any], current_file: str) -> str | None:
    if "type" in branch and isinstance(branch["type"], str):
        return branch["type"]
    if "$ref" in branch:
        tf, target = _resolve_ref(branch["$ref"], current_file)
        return _branch_json_type(target, tf)
    return None


def _format_schema_error(
    err: ValidationError,
    root: YVal,
    rel: str,
    root_label: str,
    schema_file: str,
    invalid_paths: set[tuple[Any, ...]],
) -> list[tuple[int, str]]:
    path = tuple(err.absolute_path)
    if path in invalid_paths:
        return []
    node = _node_at(root, path)
    ctx = _format_ctx(root, path, root_label)
    v = err.validator
    vv = err.validator_value

    if v == "additionalProperties" and vv is False and node.kind == "map":
        props = set(err.schema.get("properties", {}).keys())
        pats = [re.compile(_ecma_dollar_to_python(p)) for p in err.schema.get("patternProperties", {})]
        out: list[tuple[int, str]] = []
        for k in node.value:
            if k not in props and not any(p.search(k) for p in pats):
                ln = node.key_lines.get(k, node.line)
                out.append((ln, f"{rel}:{ln}: {ctx}: unknown key {k!r}"))
        if out:
            return out

    if v == "required" and node.kind == "map":
        return [
            (node.line, f"{rel}:{node.line}: {ctx}: missing required key {k!r}")
            for k in sorted(vv)
            if k not in node.value
        ]

    if v == "dependentRequired" and node.kind == "map":
        out = []
        for prop, reqs in sorted(vv.items()):
            if prop in node.value:
                for req in reqs:
                    if req not in node.value:
                        out.append(
                            (node.line, f"{rel}:{node.line}: {ctx}: {req!r} is required when {prop!r} is set")
                        )
        if out:
            return out

    if v == "type":
        expected = (
            _JSON_TYPE_NAMES.get(vv, str(vv))
            if isinstance(vv, str)
            else " or ".join(_JSON_TYPE_NAMES.get(t, str(t)) for t in vv)
        )
        hint = (
            f' — wrap in quotes ("{node.raw}")'
            if vv == "string" and node.raw is not None and node.kind in ("int", "float", "bool")
            else ""
        )
        return [(node.line, f"{rel}:{node.line}: {ctx}: expected {expected}, got {node.kind}{hint}")]

    if v == "const":
        return [(node.line, f"{rel}:{node.line}: {ctx}: expected {vv!r}, got {node.value!r}")]

    if v == "enum":
        return [(node.line, f"{rel}:{node.line}: {ctx}: invalid {node.value!r} (expected one of {list(vv)})")]

    if v == "minLength" or (v == "pattern" and vv == r"\S"):
        return [(node.line, f"{rel}:{node.line}: {ctx}: must be a non-empty string")]

    if v == "pattern":
        return [(node.line, f"{rel}:{node.line}: {ctx}: invalid value {node.value!r} (must match {vv})")]

    if v in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        op = {"minimum": ">=", "maximum": "<=", "exclusiveMinimum": ">", "exclusiveMaximum": "<"}[v]
        return [(node.line, f"{rel}:{node.line}: {ctx}: must be {op} {vv} (got {node.value!r})")]

    if v == "uniqueItems" and node.kind == "seq":
        seen: list[Any] = []
        out = []
        for item in node.value:
            key = (item.kind, item.value)
            if key in seen:
                out.append((item.line, f"{rel}:{item.line}: {ctx}: duplicate value {item.value!r}"))
            else:
                seen.append(key)
        if out:
            return out

    if v == "oneOf" and isinstance(vv, list):
        actual_type = _KIND_TO_JSON_TYPE.get(node.kind)
        branch_types = [_branch_json_type(b, schema_file) for b in vv if isinstance(b, dict)]
        matching_idxs = {
            i for i, bt in enumerate(branch_types) if bt is not None and bt == actual_type
        }
        if len(matching_idxs) == 1:
            target_idx = next(iter(matching_idxs))
            out = []
            for sub in err.context:
                if sub.relative_schema_path and sub.relative_schema_path[0] == target_idx:
                    out.extend(
                        _format_schema_error(sub, root, rel, root_label, schema_file, invalid_paths)
                    )
            if out:
                return out
        if branch_types and all(branch_types):
            names = " or ".join(_JSON_TYPE_NAMES.get(t, t) for t in branch_types if t)
            return [(node.line, f"{rel}:{node.line}: {ctx}: expected {names}, got {node.kind}")]

    if v == "anyOf" and isinstance(vv, list) and all(isinstance(b, dict) and "required" in b for b in vv):
        if any(path + (k,) in invalid_paths for b in vv for k in b["required"]):
            return []
        labels: list[str] = []
        for b in vv:
            bprops = b.get("properties", {})
            for k in b["required"]:
                bp = bprops.get(k, {})
                if bp.get("pattern") == r"\S" or bp.get("minLength", 0) >= 1 or bp.get("minItems", 0) >= 1:
                    labels.append(f"non-empty {k!r}")
                else:
                    labels.append(repr(k))
        return [(node.line, f"{rel}:{node.line}: {ctx}: requires at least one of: {', '.join(labels)}")]

    return [(node.line, f"{rel}:{node.line}: {ctx}: {err.message}")]


def _validate_against_schema(
    root: YVal, schema_file: str, rel: str, root_label: str, errors: list[str]
) -> None:
    invalid_paths: set[tuple[Any, ...]] = set()
    plain = _to_plain(root, (), invalid_paths)
    validator = get_validator(schema_file)
    collected: list[tuple[int, str]] = []
    for err in validator.iter_errors(plain):
        collected.extend(
            _format_schema_error(err, root, rel, root_label, schema_file, invalid_paths)
        )
    # Deduplicate while preserving clean line-sorted order.
    seen: set[str] = set()
    for _ln, msg in sorted(collected, key=lambda pair: (pair[0], pair[1])):
        if msg not in seen:
            seen.add(msg)
            errors.append(msg)


def _parse_iso_date(s: str) -> date | None:
    m = DATE_RE.match(s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _parse_iso_date_or_dt(s: str) -> tuple[date, datetime | None] | None:
    if DATE_RE.match(s):
        d = _parse_iso_date(s)
        return (d, None) if d is not None else None
    m = DATETIME_RE.match(s)
    if not m:
        return None
    try:
        dt = datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4)), int(m.group(5)),
        )
        return (dt.date(), dt)
    except ValueError:
        return None


def _load_tz(s: str) -> ZoneInfo | None:
    if not HAS_TZDATA:
        return None
    try:
        return ZoneInfo(s)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return None


def _within_dir(target: Path, base_resolved: Path) -> bool:
    try:
        return target.resolve().is_relative_to(base_resolved)
    except OSError:
        return False


def _check_markdown_links(
    text: str,
    trip_dir: Path,
    trip_resolved: Path,
    file_rel_to_trip: str,
    disp_rel: str,
    base_line: int,
    is_literal_block: bool,
    referenced_atts: set[str],
    errors: list[str],
    flat_pdfs: bool,
) -> None:
    clean = _strip_html_comments_outside_fences(text)
    base_dir = posixpath.dirname(file_rel_to_trip)
    in_fence = False
    for idx, line in enumerate(clean.splitlines()):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        ln = (base_line + idx) if is_literal_block else base_line
        scan = INLINE_CODE_RE.sub("", line)
        for m in MD_LINK_RE.finditer(scan):
            href = m.group(1).strip()
            if not href or href.startswith("#"):
                continue
            if href.startswith("//") or href.startswith("/"):
                errors.append(f"{disp_rel}:{ln}: root/protocol-relative link not allowed: {href!r}")
                continue
            sm = SCHEME_RE.match(href)
            if sm:
                scheme = sm.group(1).lower()
                if scheme not in ALLOWED_SCHEMES:
                    errors.append(f"{disp_rel}:{ln}: disallowed link scheme {scheme!r} in {href!r}")
                continue
            path_part = unquote(href.split("#", 1)[0].split("?", 1)[0])
            if not path_part:
                continue
            if "\\" in path_part:
                errors.append(f"{disp_rel}:{ln}: backslash in relative link: {href!r}")
                continue
            joined = posixpath.normpath(posixpath.join(base_dir, path_part) if base_dir else path_part)
            if joined == ".." or joined.startswith("../") or joined.startswith("/"):
                errors.append(f"{disp_rel}:{ln}: relative link escapes trip root: {href!r}")
                continue
            target = trip_dir / joined
            if not _within_dir(target, trip_resolved):
                errors.append(f"{disp_rel}:{ln}: relative link escapes trip root: {href!r}")
                continue
            if not target.exists():
                errors.append(f"{disp_rel}:{ln}: broken relative link {href!r} (resolved to {joined!r})")
                continue
            if joined.startswith("attachments/") and target.is_file():
                sub = joined[len("attachments/"):]
                if flat_pdfs and not FLAT_PDF_RE.match(sub):
                    errors.append(
                        f"{disp_rel}:{ln}: attachment link must target a flat lowercase .pdf with no whitespace or ')': {href!r}"
                    )
                referenced_atts.add(sub)


def _walk_semantic_fields(
    root: YVal,
    node: YVal,
    subschema: dict[str, Any],
    schema_file: str,
    path: tuple[Any, ...],
    *,
    root_label: str,
    trip_dir: Path,
    trip_resolved: Path,
    file_rel: str,
    disp_rel: str,
    referenced_atts: set[str],
    errors: list[str],
    flat_pdfs: bool,
) -> None:
    """Walk parsed YAML alongside its JSON Schema to run format/link/file checks."""
    ref = subschema.get("$ref")
    if ref:
        tf, target = _resolve_ref(ref, schema_file)
        def_key = f"{tf}#{ref.partition('#')[2]}" if "#" in ref else tf
        if node.kind == "str":
            ctx = _format_ctx(root, path, root_label)
            val = node.value
            if def_key == "common.schema.json#/$defs/isoDate":
                if DATE_RE.match(val) and _parse_iso_date(val) is None:
                    errors.append(f"{disp_rel}:{node.line}: {ctx}: invalid calendar date {val!r}")
            elif def_key == "common.schema.json#/$defs/isoDateOrDateTime":
                if (DATE_RE.match(val) or DATETIME_RE.match(val)) and _parse_iso_date_or_dt(val) is None:
                    errors.append(f"{disp_rel}:{node.line}: {ctx}: invalid calendar date {val!r}")
            elif def_key == "common.schema.json#/$defs/timezone":
                if val.strip() and HAS_TZDATA and _load_tz(val) is None:
                    errors.append(f"{disp_rel}:{node.line}: {ctx}: unknown IANA timezone {val!r}")
            elif def_key == "common.schema.json#/$defs/attachmentPath":
                parts = val.split("/")
                if (
                    re.search(_ecma_dollar_to_python(target["pattern"]), val)
                    and len(parts) >= 2
                    and all(seg not in ("", ".", "..") for seg in parts)
                ):
                    sub = "/".join(parts[1:])
                    if flat_pdfs and not FLAT_PDF_RE.match(sub):
                        errors.append(
                            f"{disp_rel}:{node.line}: {ctx}: must be a flat lowercase .pdf with no whitespace or ')' (got {val!r})"
                        )
                    target_path = trip_dir / val
                    if not _within_dir(target_path, trip_resolved):
                        errors.append(f"{disp_rel}:{node.line}: {ctx}: attachment path escapes trip root: {val!r}")
                    elif not target_path.is_file():
                        errors.append(f"{disp_rel}:{node.line}: {ctx}: missing file {val!r}")
                    else:
                        referenced_atts.add(sub)
        _walk_semantic_fields(
            root, node, target, tf, path,
            root_label=root_label, trip_dir=trip_dir, trip_resolved=trip_resolved,
            file_rel=file_rel, disp_rel=disp_rel, referenced_atts=referenced_atts,
            errors=errors, flat_pdfs=flat_pdfs,
        )
        return

    if subschema.get("contentMediaType") == "text/markdown" and node.kind == "str":
        is_lit = node.style == "|"
        base_ln = node.line + 1 if is_lit else node.line
        _check_markdown_links(
            node.value, trip_dir, trip_resolved, file_rel, disp_rel,
            base_ln, is_lit, referenced_atts, errors, flat_pdfs,
        )
        return

    if "oneOf" in subschema:
        actual = _KIND_TO_JSON_TYPE.get(node.kind)
        for branch in subschema["oneOf"]:
            if isinstance(branch, dict) and _branch_json_type(branch, schema_file) == actual:
                _walk_semantic_fields(
                    root, node, branch, schema_file, path,
                    root_label=root_label, trip_dir=trip_dir, trip_resolved=trip_resolved,
                    file_rel=file_rel, disp_rel=disp_rel, referenced_atts=referenced_atts,
                    errors=errors, flat_pdfs=flat_pdfs,
                )
        return

    if node.kind == "map" and "properties" in subschema:
        for k, prop_schema in subschema["properties"].items():
            if k in node.value:
                _walk_semantic_fields(
                    root, node.value[k], prop_schema, schema_file, path + (k,),
                    root_label=root_label, trip_dir=trip_dir, trip_resolved=trip_resolved,
                    file_rel=file_rel, disp_rel=disp_rel, referenced_atts=referenced_atts,
                    errors=errors, flat_pdfs=flat_pdfs,
                )
    elif node.kind == "seq" and isinstance(subschema.get("items"), dict):
        item_schema = subschema["items"]
        for i, child in enumerate(node.value):
            _walk_semantic_fields(
                root, child, item_schema, schema_file, path + (i,),
                root_label=root_label, trip_dir=trip_dir, trip_resolved=trip_resolved,
                file_rel=file_rel, disp_rel=disp_rel, referenced_atts=referenced_atts,
                errors=errors, flat_pdfs=flat_pdfs,
            )


def _split_frontmatter(text: str) -> tuple[str | None, int, bool]:
    """Return ``(frontmatter_text, body_start_line_0idx, unclosed_error)``."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return (None, 0, False)
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") in ("---", "..."):
            return ("".join(lines[1:i]), i + 1, False)
    return (None, 0, True)


def _str_field(m: dict[str, YVal], key: str) -> str | None:
    node = m.get(key)
    return node.value if node is not None and node.kind == "str" else None


def _is_slug(s: str) -> bool:
    pat = load_schemas()["common.schema.json"]["$defs"]["slug"]["pattern"]
    return bool(re.search(_ecma_dollar_to_python(pat), s))


def validate_trip(
    trip_dir: Path,
    label_prefix: str = "",
    *,
    no_orphans: bool = False,
    flat_pdfs: bool = False,
    no_stray_root_md: bool = False,
    require_referenced_bookings: bool = False,
) -> tuple[list[str], dict[str, int]]:
    """Validate a single trip directory. Returns ``(errors, stats)``."""
    errors: list[str] = []
    stats = {"days": 0, "bookings": 0, "notes": 0, "attachments": 0}
    trip_resolved = trip_dir.resolve()
    schemas = load_schemas()
    disp = lambda rel: f"{label_prefix}{rel}" if label_prefix else rel

    for bad_yml in ("trip.yml", "bookings.yml"):
        if (trip_dir / bad_yml).exists():
            errors.append(f"{disp(bad_yml)}:1: use .yaml extension, not .yml")
    if no_stray_root_md:
        for entry in sorted(trip_dir.iterdir()):
            if entry.is_file() and not entry.name.startswith(".") and entry.suffix.lower() == ".md":
                if entry.name.lower() not in ALLOWED_ROOT_MD:
                    errors.append(
                        f"{disp(entry.name)}:1: unexpected root Markdown file — put reader-facing docs in notes/ or drafts in a subdirectory"
                    )

    trip_path = trip_dir / "trip.yaml"
    if not trip_path.is_file():
        errors.append(f"{disp('trip.yaml')}:1: missing required trip.yaml")
        return errors, stats

    def read_utf8(path: Path, rel: str) -> str | None:
        try:
            txt = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"{disp(rel)}:1: invalid UTF-8: {exc}")
            return None
        _check_conflicts(txt, disp(rel), errors)
        return txt

    referenced_atts: set[str] = set()

    def check_doc(root: YVal, schema_file: str, file_rel: str, root_label: str) -> None:
        _validate_against_schema(root, schema_file, disp(file_rel), root_label, errors)
        _walk_semantic_fields(
            root, root, schemas[schema_file], schema_file, (),
            root_label=root_label, trip_dir=trip_dir, trip_resolved=trip_resolved,
            file_rel=file_rel, disp_rel=disp(file_rel), referenced_atts=referenced_atts,
            errors=errors, flat_pdfs=flat_pdfs,
        )

    # 1. trip.yaml
    traveler_ids: set[str] = set()
    leg_ids: set[str] = set()
    default_tz: str | None = None
    trip_txt = read_utf8(trip_path, "trip.yaml")
    if trip_txt is not None:
        t_root = parse_strict_yaml(trip_txt, disp("trip.yaml"), errors)
        if t_root is not None:
            check_doc(t_root, "trip.schema.json", "trip.yaml", "trip")
            if t_root.kind == "map":
                tm = t_root.value
                ds = _parse_iso_date(_str_field(tm, "start") or "")
                de = _parse_iso_date(_str_field(tm, "end") or "")
                if ds and de and de < ds:
                    errors.append(f"{disp('trip.yaml')}:{tm['end'].line}: end ({de}) is before start ({ds})")
                tz_s = _str_field(tm, "timezone")
                if tz_s and tz_s.strip():
                    default_tz = tz_s
                for field, id_set, noun in (("travelers", traveler_ids, "traveler"), ("legs", leg_ids, "leg")):
                    seq = tm.get(field)
                    if seq and seq.kind == "seq":
                        for it in seq.value:
                            if it.kind == "map":
                                ident = _str_field(it.value, "id")
                                if ident and _is_slug(ident):
                                    if ident in id_set:
                                        errors.append(f"{disp('trip.yaml')}:{it.value['id'].line}: duplicate {noun} id {ident!r}")
                                    id_set.add(ident)

    # 2. bookings.yaml
    booking_ids: dict[str, tuple[str, int]] = {}
    backup_refs: list[tuple[str, str, int]] = []
    bk_path = trip_dir / "bookings.yaml"
    if bk_path.is_file():
        bk_txt = read_utf8(bk_path, "bookings.yaml")
        if bk_txt is not None:
            b_root = parse_strict_yaml(bk_txt, disp("bookings.yaml"), errors)
            if b_root is not None:
                check_doc(b_root, "bookings.schema.json", "bookings.yaml", "bookings.yaml")
                seq = b_root.value.get("bookings") if b_root.kind == "map" else None
                if seq and seq.kind == "seq":
                    for i, it in enumerate(seq.value):
                        stats["bookings"] += 1
                        if it.kind != "map":
                            continue
                        m = it.value
                        raw_id = _str_field(m, "id")
                        bid = raw_id if raw_id and _is_slug(raw_id) else None
                        ctx = f"bookings[{bid}]" if bid else f"bookings[{i}]"
                        status = _str_field(m, "status") or "confirmed"
                        if bid:
                            if bid in booking_ids:
                                errors.append(
                                    f"{disp('bookings.yaml')}:{m['id'].line}: duplicate booking id {bid!r} (first at line {booking_ids[bid][1]})"
                                )
                            else:
                                booking_ids[bid] = (status, m["id"].line)

                        b_start = _parse_iso_date_or_dt(_str_field(m, "start") or "")
                        b_end = _parse_iso_date_or_dt(_str_field(m, "end") or "")
                        if b_start and b_end:
                            tz_name = (_str_field(m, "timezone") or "").strip() or default_tz
                            end_tz_name = (_str_field(m, "end_timezone") or "").strip() or tz_name
                            if tz_name and end_tz_name and end_tz_name != tz_name:
                                tz_obj = _load_tz(tz_name)
                                end_tz_obj = _load_tz(end_tz_name)
                                if b_start[1] and b_end[1] and tz_obj and end_tz_obj:
                                    u1 = b_start[1].replace(tzinfo=tz_obj).astimezone(timezone.utc)
                                    u2 = b_end[1].replace(tzinfo=end_tz_obj).astimezone(timezone.utc)
                                    if u2 < u1:
                                        errors.append(f"{disp('bookings.yaml')}:{m['end'].line}: {ctx}.end is before start in UTC")
                            elif b_start[1] and b_end[1]:
                                if b_end[1] < b_start[1]:
                                    errors.append(
                                        f"{disp('bookings.yaml')}:{m['end'].line}: {ctx}.end is before start (set end_timezone if crossing timezones)"
                                    )
                            elif b_end[0] < b_start[0]:
                                errors.append(f"{disp('bookings.yaml')}:{m['end'].line}: {ctx}.end is before start")

                        tseq = m.get("travelers")
                        if tseq and tseq.kind == "seq":
                            for j, tn in enumerate(tseq.value):
                                if tn.kind == "str" and _is_slug(tn.value) and tn.value not in traveler_ids:
                                    errors.append(f"{disp('bookings.yaml')}:{tn.line}: {ctx}.travelers[{j}]: unknown traveler {tn.value!r}")

                        pseq = m.get("passengers")
                        if pseq and pseq.kind == "seq":
                            for j, pn in enumerate(pseq.value):
                                if pn.kind == "map":
                                    tid = _str_field(pn.value, "traveler")
                                    if tid and _is_slug(tid) and tid not in traveler_ids:
                                        errors.append(
                                            f"{disp('bookings.yaml')}:{pn.value['traveler'].line}: {ctx}.passengers[{j}].traveler: unknown traveler {tid!r}"
                                        )

                        bf = _str_field(m, "backup_for")
                        if bf and _is_slug(bf) and bid:
                            backup_refs.append((bid, bf, m["backup_for"].line))

    for bid, bf, ln in backup_refs:
        if bf == bid:
            errors.append(f"{disp('bookings.yaml')}:{ln}: bookings[{bid}].backup_for cannot reference itself")
        elif bf not in booking_ids:
            errors.append(f"{disp('bookings.yaml')}:{ln}: bookings[{bid}].backup_for: unknown booking {bf!r}")

    # 3. days/*.yaml
    referenced_bookings: set[str] = set()
    days_dir = trip_dir / "days"
    if days_dir.is_dir():
        for entry in sorted(days_dir.iterdir()):
            if entry.name.startswith("."):
                continue
            rel = f"days/{entry.name}"
            if entry.is_dir():
                errors.append(f"{disp(rel)}:1: subdirectories inside days/ are not allowed")
                continue
            if entry.suffix == ".yml":
                errors.append(f"{disp(rel)}:1: use .yaml extension, not .yml")
                continue
            if entry.suffix != ".yaml":
                errors.append(f"{disp(rel)}:1: unexpected file in days/ (expected *.yaml)")
                continue
            stats["days"] += 1
            d_txt = read_utf8(entry, rel)
            if d_txt is None:
                continue
            d_root = parse_strict_yaml(d_txt, disp(rel), errors)
            if d_root is None:
                continue
            check_doc(d_root, "day.schema.json", rel, "day")
            if d_root.kind != "map":
                continue
            dm = d_root.value
            dd = _parse_iso_date(_str_field(dm, "date") or "")
            de = _parse_iso_date(_str_field(dm, "end_date") or "")
            if dd and de and de < dd:
                errors.append(f"{disp(rel)}:{dm['end_date'].line}: end_date ({de}) is before date ({dd})")
            lid = _str_field(dm, "leg")
            if lid and _is_slug(lid) and lid not in leg_ids:
                errors.append(f"{disp(rel)}:{dm['leg'].line}: unknown leg {lid!r} (not defined in trip.yaml)")

            bseq = dm.get("bookings")
            if bseq and bseq.kind == "seq":
                for j, bn in enumerate(bseq.value):
                    if bn.kind == "str" and _is_slug(bn.value):
                        if bn.value not in booking_ids:
                            errors.append(f"{disp(rel)}:{bn.line}: bookings[{j}]: unknown booking {bn.value!r}")
                        referenced_bookings.add(bn.value)
                    elif bn.kind == "map":
                        bid = _str_field(bn.value, "id")
                        if bid and _is_slug(bid):
                            if bid not in booking_ids:
                                errors.append(f"{disp(rel)}:{bn.value['id'].line}: bookings[{j}].id: unknown booking {bid!r}")
                            referenced_bookings.add(bid)

            iseq = dm.get("items")
            if iseq and iseq.kind == "seq":
                for j, inode in enumerate(iseq.value):
                    if inode.kind != "map":
                        continue
                    ibseq = inode.value.get("bookings")
                    if ibseq and ibseq.kind == "seq":
                        for k, bn in enumerate(ibseq.value):
                            if bn.kind == "str" and _is_slug(bn.value):
                                if bn.value not in booking_ids:
                                    errors.append(f"{disp(rel)}:{bn.line}: items[{j}].bookings[{k}]: unknown booking {bn.value!r}")
                                referenced_bookings.add(bn.value)

    if require_referenced_bookings:
        for bid, (status, ln) in sorted(booking_ids.items(), key=lambda kv: kv[1][1]):
            if status != "cancelled" and bid not in referenced_bookings:
                errors.append(f"{disp('bookings.yaml')}:{ln}: booking {bid!r} is not referenced by any file in days/")

    # 4. checklist.md
    cl_path = trip_dir / "checklist.md"
    if cl_path.is_file():
        cl_txt = read_utf8(cl_path, "checklist.md")
        if cl_txt is not None:
            _check_markdown_links(
                cl_txt, trip_dir, trip_resolved, "checklist.md", disp("checklist.md"),
                1, True, referenced_atts, errors, flat_pdfs,
            )

    # 5. notes/*.md
    notes_dir = trip_dir / "notes"
    if notes_dir.is_dir():
        for entry in sorted(notes_dir.iterdir()):
            if entry.name.startswith("."):
                continue
            rel = f"notes/{entry.name}"
            if entry.is_dir():
                errors.append(f"{disp(rel)}:1: subdirectories inside notes/ are not allowed")
                continue
            if entry.suffix.lower() != ".md":
                errors.append(f"{disp(rel)}:1: unexpected file in notes/ (expected *.md)")
                continue
            stats["notes"] += 1
            n_txt = read_utf8(entry, rel)
            if n_txt is None:
                continue
            fm_txt, body_idx, unclosed = _split_frontmatter(n_txt)
            if unclosed:
                errors.append(f"{disp(rel)}:1: unclosed YAML frontmatter (missing closing ---)")
            elif fm_txt is not None and fm_txt.strip():
                fm_root = parse_strict_yaml(fm_txt, disp(rel), errors, line_offset=1)
                if fm_root is not None and fm_root.kind != "null":
                    check_doc(fm_root, "note-frontmatter.schema.json", rel, "frontmatter")
            body_lines = n_txt.splitlines(keepends=True)[body_idx:]
            _check_markdown_links(
                "".join(body_lines), trip_dir, trip_resolved, rel, disp(rel),
                body_idx + 1, True, referenced_atts, errors, flat_pdfs,
            )

    # 6. attachments/
    att_dir = trip_dir / "attachments"
    if att_dir.is_dir():
        on_disk: set[str] = set()
        for p in sorted(att_dir.rglob("*")):
            rel_parts = p.relative_to(att_dir).parts
            if any(part.startswith(".") for part in rel_parts) or p.is_dir():
                continue
            sub = "/".join(rel_parts)
            on_disk.add(sub)
            if flat_pdfs and not FLAT_PDF_RE.match(sub):
                errors.append(f"{disp('attachments/' + sub)}:1: attachment must be a flat lowercase .pdf with no whitespace or ')'")
        stats["attachments"] = len(on_disk)
        if no_orphans:
            for sub in sorted(on_disk - referenced_atts):
                errors.append(f"{disp('attachments/' + sub)}:1: unreferenced attachment (not linked from bookings.yaml, days/, checklist.md, or notes/)")

    return errors, stats


def discover_targets(root: Path) -> tuple[list[tuple[Path, str]], list[str]]:
    """Discover a root trip or top-level ``<trip-id>/`` trips under ``root``."""
    if (root / "trip.yaml").is_file():
        return [(root, "")], []
    trips: list[tuple[Path, str]] = []
    errs: list[str] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name == "attachments":
            continue
        if (entry / "trip.yaml").is_file():
            trips.append((entry, f"{entry.name}/"))
        elif (entry / "trip.yml").is_file():
            errs.append(f"{entry.name}/trip.yml:1: use trip.yaml, not trip.yml")
    return trips, errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="trip-validate",
        description="Validate Trip Repository Specification (schema: 1) trips.",
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("paths", nargs="*", help="Trip directory or repo root (defaults to current directory).")
    ap.add_argument("--no-orphans", action="store_true", help="Fail if any file in attachments/ is unreferenced.")
    ap.add_argument("--flat-pdfs", action="store_true", help="Require attachments to be flat lowercase .pdf files without spaces or ')'.")
    ap.add_argument("--no-stray-root-md", action="store_true", help="Fail on unexpected *.md files directly in the trip root.")
    ap.add_argument("--require-referenced-bookings", action="store_true", help="Fail if a non-cancelled booking is not referenced in days/.")
    args = ap.parse_args(argv)

    raw_paths = [Path(p) for p in args.paths] or [Path.cwd()]
    all_errors: list[str] = []
    summaries: list[str] = []
    for target in raw_paths:
        if not target.is_dir():
            all_errors.append(f"{target}: not a directory")
            continue
        trips, disc_errs = discover_targets(target)
        all_errors.extend(disc_errs)
        if not trips and not disc_errs:
            all_errors.append(f"{target}: no trip.yaml found (neither directly nor in a top-level subdirectory)")
            continue
        for tdir, prefix in trips:
            errs, st = validate_trip(
                tdir,
                prefix,
                no_orphans=args.no_orphans,
                flat_pdfs=args.flat_pdfs,
                no_stray_root_md=args.no_stray_root_md,
                require_referenced_bookings=args.require_referenced_bookings,
            )
            all_errors.extend(errs)
            name = prefix.rstrip("/") or tdir.resolve().name
            summaries.append(
                f"{name}: {st['days']} days, {st['bookings']} bookings, {st['notes']} notes, {st['attachments']} attachments"
            )

    if all_errors:
        for e in all_errors:
            print(f"ERROR: {e}")
        print(f"\nValidation failed with {len(all_errors)} error(s).")
        return 1

    for s in summaries:
        print(f"OK — {s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
