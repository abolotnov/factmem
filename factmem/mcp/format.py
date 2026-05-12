"""Plain-text formatters for factmem tool results.

Each formatter returns a compact, LLM-readable string that avoids
JSON key repetition overhead while preserving all useful information.
Separator is two spaces so the output is easy to parse visually
without adding quoting complexity.
"""


# ---------------------------------------------------------------------------
# Primitive formatters
# ---------------------------------------------------------------------------

def _entity_line(e: dict) -> str:
    """name  type  source_ref"""
    return f"{e['name']}  {e['type']}  {e.get('source_ref', '')}"


def _fact_line(f: dict) -> str:
    """PREDICATE  target  [source_ref]"""
    target = f.get("object") or f.get("value") or ""
    ref = f.get("source_ref") or ""
    parts = [f["predicate"], target]
    if ref:
        parts.append(ref)
    return "  ".join(parts)


# ---------------------------------------------------------------------------
# Per-tool formatters
# ---------------------------------------------------------------------------

def fmt_entities(entities: list[dict]) -> str:
    if not entities:
        return "(no results)"
    return "\n".join(_entity_line(e) for e in entities)


def fmt_entity(entity: dict | None) -> str:
    if not entity:
        return "(not found)"
    lines = [
        f"id: {entity['id']}",
        f"name: {entity['name']}",
        f"type: {entity['type']}",
        f"source_ref: {entity.get('source_ref', '')}",
    ]
    if entity.get("parent_id"):
        lines.append(f"parent: {entity['parent_id']}")
    return "\n".join(lines)


def fmt_facts(facts: list[dict]) -> str:
    if not facts:
        return "(no results)"
    return "\n".join(_fact_line(f) for f in facts)


def fmt_module_context(ctx: dict) -> str:
    parts: list[str] = []

    m = ctx["module"]
    parts.append(f"module: {_entity_line(m)}")

    if ctx.get("contained"):
        parts.append("contains:")
        for e in ctx["contained"]:
            parts.append(f"  {_entity_line(e)}")

    if ctx.get("imports"):
        targets = ", ".join(
            f.get("object") or f.get("value") or ""
            for f in ctx["imports"]
            if f.get("object") or f.get("value")
        )
        if targets:
            parts.append(f"imports: {targets}")

    return "\n".join(parts)


def fmt_test_results(result: dict) -> str:
    parts: list[str] = []

    entity = result.get("entity")
    if entity:
        parts.append(f"entity: {_entity_line(entity)}")

    callers = result.get("test_callers") or []
    if callers:
        parts.append("test_callers:")
        for e in callers:
            parts.append(f"  {_entity_line(e)}")

    modules = result.get("test_modules") or []
    if modules:
        parts.append("test_modules:")
        for e in modules:
            parts.append(f"  {_entity_line(e)}")

    files = result.get("test_files") or []
    if files:
        parts.append("test_files: " + ", ".join(files))

    return "\n".join(parts) if parts else "(no tests found)"


def fmt_change_context(ctx: dict) -> str:
    parts: list[str] = []

    for label, key in [("entity", "entity"), ("owner", "owner"), ("module", "module")]:
        e = ctx.get(key)
        if e:
            parts.append(f"{label}: {_entity_line(e)}")

    if ctx.get("imports"):
        targets = ", ".join(
            f.get("object") or f.get("value") or ""
            for f in ctx["imports"]
            if f.get("object") or f.get("value")
        )
        if targets:
            parts.append(f"imports: {targets}")

    if ctx.get("calls"):
        called = ", ".join(
            f.get("object") or ""
            for f in ctx["calls"]
            if f.get("object")
        )
        if called:
            parts.append(f"calls: {called}")

    for ref, source in (ctx.get("source_slices") or {}).items():
        if source:
            parts.append(f"--- {ref} ---")
            parts.append(source.rstrip())

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Generic dispatcher
# ---------------------------------------------------------------------------

def format_result(result: object) -> str:
    """Convert any tool result to compact plain text."""
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        if result and "predicate" in result[0]:
            return fmt_facts(result)
        return fmt_entities(result)
    if isinstance(result, dict):
        if "module" in result and "contained" in result:
            return fmt_module_context(result)
        if "entity" in result and "source_slices" in result:
            return fmt_change_context(result)
        if "test_callers" in result or "test_modules" in result:
            return fmt_test_results(result)
        # compound result (e.g. benchmark-assembled dicts): format each section
        parts: list[str] = []
        for k, v in result.items():
            parts.append(f"=== {k} ===")
            parts.append(format_result(v))
        return "\n".join(parts)
    return str(result)
