"""Pipeline tests against the sample fixture."""
import re
import tempfile
from pathlib import Path

import pytest

from factmem.pipeline.extractor import run
from factmem.pipeline.writer import write_snapshot
from factmem.mcp.loader import load
from factmem.mcp import tools as T

FIXTURE_ROOT = Path(__file__).parent / "fixtures"
PROJECT_ID = "test_project"
SNAPSHOT_ID = "test_snap"


@pytest.fixture(scope="module")
def snap():
    return run(
        project_id=PROJECT_ID,
        snapshot_id=SNAPSHOT_ID,
        root_path=FIXTURE_ROOT,
    )


@pytest.fixture(scope="module")
def snap_data(snap):
    with tempfile.TemporaryDirectory() as tmp:
        out = write_snapshot(snap, Path(tmp))
        yield load(out)


# --- Entity presence ---

def test_module_entity_exists(snap):
    ids = {e.id for e in snap.entities}
    assert "module:fixtures.sample" in ids or any("sample" in i for i in ids)


def test_class_entity_exists(snap):
    ids = {e.id for e in snap.entities}
    assert any("Person" in i and i.startswith("class:") for i in ids)


def test_function_entity_exists(snap):
    ids = {e.id for e in snap.entities}
    assert any("parse_person" in i and i.startswith("function:") for i in ids)


def test_method_entities_exist(snap):
    ids = {e.id for e in snap.entities}
    methods = [i for i in ids if i.startswith("method:")]
    assert len(methods) >= 2  # get_data + __init__ + _validate


# --- ID rules ---

def test_no_line_numbers_in_ids(snap):
    line_pattern = re.compile(r":\d+")
    for e in snap.entities:
        assert not line_pattern.search(e.id), f"Line number in ID: {e.id}"


# --- Required predicates ---

def test_required_predicates_present(snap):
    predicates = {f.predicate for f in snap.facts}
    for required in ("IS", "DEFINED_IN", "BELONGS_TO", "SOURCE_REF", "IMPORTS", "CALLS"):
        assert required in predicates, f"Missing predicate: {required}"


def test_every_entity_has_source_ref_fact(snap):
    entity_ids = {e.id for e in snap.entities}
    source_ref_subjects = {f.subject for f in snap.facts if f.predicate == "SOURCE_REF"}
    missing = entity_ids - source_ref_subjects
    assert not missing, f"Entities missing SOURCE_REF: {missing}"


def test_every_method_has_belongs_to(snap):
    method_ids = {e.id for e in snap.entities if e.type == "method"}
    belongs_subjects = {f.subject for f in snap.facts if f.predicate == "BELONGS_TO"}
    missing = method_ids - belongs_subjects
    assert not missing, f"Methods missing BELONGS_TO: {missing}"


# --- MCP tools ---

def test_resolve_entity(snap_data):
    results = T.resolve_entity(snap_data, "Person")
    assert any(r["type"] == "class" for r in results)


def test_get_entity(snap_data):
    entity_id = next(e["id"] for e in snap_data.entities if e["type"] == "class")
    e = T.get_entity(snap_data, entity_id)
    assert e is not None
    assert e["id"] == entity_id


def test_get_facts(snap_data):
    entity_id = next(e["id"] for e in snap_data.entities if e["type"] == "class")
    facts = T.get_facts(snap_data, entity_id)
    assert len(facts) > 0


def test_get_module_context(snap_data):
    mod_id = next(e["id"] for e in snap_data.entities if e["type"] == "module")
    ctx = T.get_module_context(snap_data, mod_id)
    assert ctx is not None
    assert ctx["module"]["id"] == mod_id
    assert len(ctx["contained"]) > 0


def test_get_source_returns_text(snap_data):
    entity_id = next(e["id"] for e in snap_data.entities if e["type"] == "class")
    text = T.get_source(snap_data, entity_id)
    assert text is not None
    assert len(text) > 0


def test_get_change_context(snap_data):
    ctx = T.get_change_context(snap_data, "get_data")
    assert ctx is not None
    assert ctx["entity"]["type"] == "method"
