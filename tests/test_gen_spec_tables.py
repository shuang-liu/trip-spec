from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_gen():
    spec = importlib.util.spec_from_file_location("gen_spec_tables", ROOT / "tools" / "gen_spec_tables.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_spec_md_is_up_to_date():
    gen = _load_gen()
    assert gen.main(["--check"]) == 0


def test_generator_reflects_new_enum_value_and_rejects_missing_description():
    gen = _load_gen()
    schemas = gen.load_schemas(ROOT / "schema")

    mutated = copy.deepcopy(schemas)
    mutated["bookings.schema.json"]["properties"]["bookings"]["items"]["properties"]["type"]["enum"].append("helicopter")
    sections = gen.build_sections(mutated)
    assert "`helicopter`" in sections["bookings"]

    missing = copy.deepcopy(schemas)
    missing["trip.schema.json"]["properties"]["nickname"] = {"type": "string"}
    with pytest.raises(ValueError, match="missing description"):
        gen.build_sections(missing)


def test_generator_rejects_undocumented_top_level_property():
    gen = _load_gen()
    schemas = gen.load_schemas(ROOT / "schema")
    schemas["bookings.schema.json"]["properties"]["extra_root"] = {
        "type": "string",
        "description": "Not wired into any generated section.",
    }
    with pytest.raises(ValueError, match="omitted from SPEC.md"):
        gen.build_sections(schemas)
