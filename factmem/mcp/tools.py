"""MCP tool implementations operating on a loaded SnapshotData."""
import re
from factmem.mcp.loader import SnapshotData


def resolve_entity(
    snap: SnapshotData,
    query: str,
    type_filter: str | None = None,
    language: str | None = None,
) -> list[dict]:
    """Find entities matching query string by name or id substring."""
    q = query.lower()
    results = []
    seen: set[str] = set()

    # exact id match first
    if query in snap.entity_by_id:
        e = snap.entity_by_id[query]
        if _matches_filters(e, type_filter, language):
            results.append(e)
            seen.add(e["id"])

    # exact name match
    for e in snap.entity_by_name.get(query, []):
        if e["id"] not in seen and _matches_filters(e, type_filter, language):
            results.append(e)
            seen.add(e["id"])

    # substring match on id / name
    for e in snap.entities:
        if e["id"] in seen:
            continue
        if q in e["id"].lower() or q in e["name"].lower():
            if _matches_filters(e, type_filter, language):
                results.append(e)
                seen.add(e["id"])

    return results


def get_entity(snap: SnapshotData, entity_id: str) -> dict | None:
    return snap.entity_by_id.get(entity_id)


def get_facts(
    snap: SnapshotData,
    entity_id: str,
    predicate: str | None = None,
) -> list[dict]:
    results = []
    seen: set[int] = set()
    for f in snap.facts_by_subject.get(entity_id, []):
        if predicate is None or f["predicate"] == predicate:
            results.append(f)
            seen.add(id(f))
    for f in snap.facts_by_object.get(entity_id, []):
        if id(f) not in seen and (predicate is None or f["predicate"] == predicate):
            results.append(f)
    return results


def get_module_context(snap: SnapshotData, module_id: str) -> dict | None:
    module = snap.entity_by_id.get(module_id)
    if not module:
        return None

    contained = [e for e in snap.entities if e["parent_id"] == module_id]
    import_facts = [
        f for f in snap.facts_by_subject.get(module_id, [])
        if f["predicate"] == "IMPORTS"
    ]
    source_refs = list({e["source_ref"] for e in [module] + contained if e["source_ref"]})

    return {
        "module": module,
        "contained": contained,
        "imports": import_facts,
        "source_refs": source_refs,
    }


def get_source(snap: SnapshotData, source_ref_or_entity_id: str) -> str | None:
    """
    Return source text slice.
    Accepts a source_ref like 'src/foo.py:4-22' or an entity id.
    """
    ref = source_ref_or_entity_id

    # if entity id, resolve to source_ref
    entity = snap.entity_by_id.get(ref)
    if entity:
        ref = entity["source_ref"]

    if not ref:
        return None

    # parse ref: path, optional :start-end or :line
    m = re.match(r"^(.+?)(?::(\d+)(?:-(\d+))?)?$", ref)
    if not m:
        return None

    path_str, start_str, end_str = m.group(1), m.group(2), m.group(3)
    file_rec = snap.file_by_path.get(path_str)
    if not file_rec:
        return None

    text = file_rec["text"]
    if start_str is None:
        return text

    lines = text.splitlines(keepends=True)
    start = int(start_str) - 1  # 1-indexed → 0-indexed
    end = int(end_str) if end_str else int(start_str)
    return "".join(lines[start:end])


def get_change_context(snap: SnapshotData, entity_id_or_query: str) -> dict | None:
    """
    Return primary entity + owner/module + imports + calls + source slices.
    """
    entity = snap.entity_by_id.get(entity_id_or_query)
    if not entity:
        matches = resolve_entity(snap, entity_id_or_query)
        if not matches:
            return None
        entity = matches[0]

    entity_id = entity["id"]
    owner = snap.entity_by_id.get(entity.get("parent_id", ""))
    module = None
    if owner and owner["type"] != "module":
        module = snap.entity_by_id.get(owner.get("parent_id", ""))
    elif owner and owner["type"] == "module":
        module = owner

    _seen_imports: set[int] = set()
    import_facts = []
    for _f in snap.facts_by_subject.get(entity_id, []):
        if _f["predicate"] == "IMPORTS":
            import_facts.append(_f)
            _seen_imports.add(id(_f))
    for _f in snap.facts_by_subject.get(module["id"] if module else "", []):
        if _f["predicate"] == "IMPORTS" and id(_f) not in _seen_imports:
            import_facts.append(_f)

    call_facts = [
        f for f in snap.facts_by_subject.get(entity_id, [])
        if f["predicate"] == "CALLS"
    ]

    slices: dict[str, str | None] = {}
    for e in [entity, owner, module]:
        if e and e.get("source_ref"):
            slices[e["source_ref"]] = get_source(snap, e["id"])

    return {
        "entity": entity,
        "owner": owner,
        "module": module,
        "imports": import_facts,
        "calls": call_facts,
        "source_slices": slices,
    }


def find_tests_for(snap: SnapshotData, entity_id_or_query: str) -> dict:
    """
    Find tests related to an entity.

    Two discovery paths:
      1. Direct callers — test functions/methods that CALL this entity.
      2. Importing modules — test modules that IMPORT this entity's module,
         matched by file-path prefix so `from pkg.mod import fn` is caught.

    Returns:
        entity        — the resolved target entity
        test_callers  — test-file entities that directly call the target
        test_modules  — test modules that import the target's module
        test_files    — unique test file paths (union of both paths)
    """
    entity = snap.entity_by_id.get(entity_id_or_query)
    if not entity:
        matches = resolve_entity(snap, entity_id_or_query)
        if not matches:
            return {"entity": None, "test_callers": [], "test_modules": [], "test_files": []}
        entity = matches[0]

    entity_id = entity["id"]

    # pre-compute set of entity ids that live in test files
    test_entity_ids: set[str] = {
        e["id"] for e in snap.entities
        if _is_test_path((e.get("source_ref") or "").split(":")[0])
    }

    # --- path 1: direct CALLS from test entities ---
    # The parser may record calls through module aliases (e.g. "T.resolve_entity"
    # instead of "factmem.mcp.tools.resolve_entity"), so match on both the full
    # entity id and any facts_by_object key whose suffix equals the short name.
    short_name = entity.get("name", "").split(".")[-1]
    entity_type = entity.get("type", "function")
    call_keys: set[str] = {entity_id}
    for key in snap.facts_by_object:
        if key == entity_id:
            continue
        # e.g. "function:T.resolve_entity" or "function:resolve_entity"
        suffix = key.removeprefix(f"{entity_type}:")
        if suffix == short_name or suffix.endswith(f".{short_name}"):
            call_keys.add(key)

    test_callers: list[dict] = []
    seen_callers: set[str] = set()
    for key in call_keys:
        for f in snap.facts_by_object.get(key, []):
            if f["predicate"] == "CALLS" and f["subject"] in test_entity_ids:
                caller = snap.entity_by_id.get(f["subject"])
                if caller and caller["id"] not in seen_callers:
                    test_callers.append(caller)
                    seen_callers.add(caller["id"])

    # --- path 2: test modules that IMPORT the entity's module ---
    # derive dotted module path from the entity's source file
    entity_file = (entity.get("source_ref") or "").split(":")[0]
    entity_module_path = (
        entity_file.replace("\\", "/")
                   .removesuffix(".py")
                   .replace("/", ".")
    )

    test_modules: list[dict] = []
    seen_modules: set[str] = set()
    if entity_module_path:
        for f in snap.facts:
            if f["predicate"] != "IMPORTS" or f["subject"] not in test_entity_ids:
                continue
            obj_path = (f.get("object") or "").removeprefix("module:")
            # match exact module or any sub-symbol (from pkg.mod import sym)
            if obj_path == entity_module_path or obj_path.startswith(entity_module_path + "."):
                subj = snap.entity_by_id.get(f["subject"])
                if subj and subj["id"] not in seen_modules:
                    test_modules.append(subj)
                    seen_modules.add(subj["id"])

    test_files: list[str] = list({
        e["source_ref"].split(":")[0]
        for e in test_callers + test_modules
        if e.get("source_ref")
    })

    return {
        "entity": entity,
        "test_callers": test_callers,
        "test_modules": test_modules,
        "test_files": test_files,
    }


def _is_test_path(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    return "test" in p


def _matches_filters(e: dict, type_filter: str | None, language: str | None) -> bool:
    if type_filter and e["type"] != type_filter:
        return False
    if language and e["language"] != language:
        return False
    return True
