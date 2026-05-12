"""Stage 3–5: parse Python source with Tree-sitter, emit entities + facts."""
import json
from pathlib import Path

import tree_sitter_python as tspython
from tree_sitter import Language, Parser, Node

from factmem.schema import Entity, Fact

PY_LANGUAGE = Language(tspython.language())
_parser = Parser(PY_LANGUAGE)


# ---------------------------------------------------------------------------
# ID helpers
# ---------------------------------------------------------------------------

def _module_qname(root_path: Path, file_path: Path) -> str:
    """Derive dotted module name from file path relative to root."""
    rel = file_path.relative_to(root_path)
    parts = list(rel.parts)
    if parts[-1].endswith(".py"):
        parts[-1] = parts[-1][:-3]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _source_ref(file_path: Path, root_path: Path, start_line: int | None = None, end_line: int | None = None) -> str:
    rel = file_path.relative_to(root_path).as_posix()
    if start_line is None:
        return rel
    if end_line is None or end_line == start_line:
        return f"{rel}:{start_line}"
    return f"{rel}:{start_line}-{end_line}"


# ---------------------------------------------------------------------------
# Node helpers
# ---------------------------------------------------------------------------

def _node_text(node: Node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _get_child_by_type(node: Node, type_: str) -> Node | None:
    for child in node.children:
        if child.type == type_:
            return child
    return None


def _get_identifier(node: Node, source: bytes) -> str | None:
    name_node = _get_child_by_type(node, "identifier")
    if name_node:
        return _node_text(name_node, source)
    return None


def _node_lines(node: Node) -> tuple[int, int]:
    return node.start_point[0] + 1, node.end_point[0] + 1


# ---------------------------------------------------------------------------
# Import extraction
# ---------------------------------------------------------------------------

def _extract_imports(tree_root: Node, source: bytes, module_qname: str) -> list[str]:
    """
    Return list of imported module/symbol qualified names (best-effort).
    Handles: import X, import X as Y, from X import Y [as Z], from X import *
    """
    targets: list[str] = []

    def walk(node: Node) -> None:
        if node.type == "import_statement":
            # import foo.bar [as baz]
            for child in node.children:
                if child.type == "dotted_name":
                    targets.append(_node_text(child, source))
                elif child.type == "aliased_import":
                    name = _get_child_by_type(child, "dotted_name")
                    if name:
                        targets.append(_node_text(name, source))
        elif node.type == "import_from_statement":
            # from foo.bar import baz [as qux], ...
            module_node = None
            for child in node.children:
                if child.type == "dotted_name" and module_node is None:
                    module_node = child
                    break
                if child.type == "relative_import":
                    module_node = child
                    break
            mod = _node_text(module_node, source).lstrip(".") if module_node else ""

            for child in node.children:
                if child.type == "dotted_name" and child is not module_node:
                    sym = _node_text(child, source)
                    targets.append(f"{mod}.{sym}" if mod else sym)
                elif child.type == "aliased_import":
                    name = _get_child_by_type(child, "dotted_name") or _get_child_by_type(child, "identifier")
                    if name:
                        sym = _node_text(name, source)
                        targets.append(f"{mod}.{sym}" if mod else sym)
                elif child.type == "wildcard_import":
                    if mod:
                        targets.append(mod)
        for c in node.children:
            walk(c)

    walk(tree_root)
    return targets


# ---------------------------------------------------------------------------
# Call extraction
# ---------------------------------------------------------------------------

def _extract_calls(node: Node, source: bytes) -> list[str]:
    """Return list of raw call target strings within node subtree."""
    calls: list[str] = []

    def walk(n: Node) -> None:
        if n.type == "call":
            func = _get_child_by_type(n, "identifier") or _get_child_by_type(n, "attribute")
            if func:
                calls.append(_node_text(func, source))
        for c in n.children:
            walk(c)

    walk(node)
    return calls


# ---------------------------------------------------------------------------
# Main extractor
# ---------------------------------------------------------------------------

def extract(
    file_path: Path,
    root_path: Path,
    project_id: str,
    snapshot_id: str,
    source: bytes,
) -> tuple[list[Entity], list[Fact]]:
    entities: list[Entity] = []
    facts: list[Fact] = []

    tree = _parser.parse(source)
    root_node = tree.root_node
    mod_qname = _module_qname(root_path, file_path)
    lang = "python"
    mod_id = f"module:{mod_qname}"
    file_ref = _source_ref(file_path, root_path)

    # --- Module entity ---
    entities.append(Entity(
        project_id=project_id,
        snapshot_id=snapshot_id,
        id=mod_id,
        type="module",
        name=mod_qname,
        language=lang,
        parent_id="",
        source_ref=file_ref,
        attrs_json="{}",
    ))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=mod_id, predicate="IS", value="module",
                      source_ref=file_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=mod_id, predicate="SOURCE_REF", value=file_ref,
                      source_ref=file_ref, language=lang))

    # --- Imports ---
    imports = _extract_imports(root_node, source, mod_qname)
    for imp in imports:
        imp_ref = _source_ref(file_path, root_path)
        facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                          subject=mod_id, predicate="IMPORTS",
                          object=f"module:{imp}",
                          source_ref=imp_ref, language=lang))

    # --- Walk top-level for classes and functions ---
    for node in root_node.children:
        if node.type == "class_definition":
            _handle_class(node, source, file_path, root_path, project_id,
                          snapshot_id, mod_id, mod_qname, lang, entities, facts)
        elif node.type == "function_definition":
            _handle_function(node, source, file_path, root_path, project_id,
                             snapshot_id, mod_id, mod_qname, lang, entities, facts)
        elif node.type == "decorated_definition":
            inner = _get_child_by_type(node, "class_definition") or \
                    _get_child_by_type(node, "function_definition")
            if inner and inner.type == "class_definition":
                _handle_class(inner, source, file_path, root_path, project_id,
                              snapshot_id, mod_id, mod_qname, lang, entities, facts)
            elif inner and inner.type == "function_definition":
                _handle_function(inner, source, file_path, root_path, project_id,
                                 snapshot_id, mod_id, mod_qname, lang, entities, facts)

    return entities, facts


def _handle_class(
    node: Node, source: bytes,
    file_path: Path, root_path: Path,
    project_id: str, snapshot_id: str,
    mod_id: str, mod_qname: str, lang: str,
    entities: list[Entity], facts: list[Fact],
) -> None:
    name = _get_identifier(node, source)
    if not name:
        return
    start, end = _node_lines(node)
    cls_qname = f"{mod_qname}.{name}"
    cls_id = f"class:{cls_qname}"
    src_ref = _source_ref(file_path, root_path, start, end)

    # bases
    bases: list[str] = []
    arg_list = _get_child_by_type(node, "argument_list")
    if arg_list:
        for child in arg_list.children:
            if child.type in ("identifier", "dotted_name"):
                bases.append(_node_text(child, source))

    attrs = json.dumps({"bases": bases}) if bases else "{}"

    entities.append(Entity(
        project_id=project_id, snapshot_id=snapshot_id,
        id=cls_id, type="class", name=name, language=lang,
        parent_id=mod_id, source_ref=src_ref, attrs_json=attrs,
    ))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=cls_id, predicate="IS", value="class",
                      source_ref=src_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=cls_id, predicate="DEFINED_IN", object=mod_id,
                      source_ref=src_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=cls_id, predicate="SOURCE_REF", value=src_ref,
                      source_ref=src_ref, language=lang))

    # methods
    body = _get_child_by_type(node, "block")
    if body:
        for child in body.children:
            mnode = child
            if child.type == "decorated_definition":
                mnode = _get_child_by_type(child, "function_definition") or child
            if mnode.type == "function_definition":
                _handle_method(mnode, source, file_path, root_path, project_id,
                               snapshot_id, cls_id, cls_qname, mod_id, lang,
                               entities, facts)


def _handle_function(
    node: Node, source: bytes,
    file_path: Path, root_path: Path,
    project_id: str, snapshot_id: str,
    mod_id: str, mod_qname: str, lang: str,
    entities: list[Entity], facts: list[Fact],
) -> None:
    name = _get_identifier(node, source)
    if not name:
        return
    start, end = _node_lines(node)
    fn_qname = f"{mod_qname}.{name}"
    fn_id = f"function:{fn_qname}"
    src_ref = _source_ref(file_path, root_path, start, end)

    ret = _get_return_type(node, source)
    attrs = json.dumps({"return_type": ret}) if ret else "{}"

    entities.append(Entity(
        project_id=project_id, snapshot_id=snapshot_id,
        id=fn_id, type="function", name=name, language=lang,
        parent_id=mod_id, source_ref=src_ref, attrs_json=attrs,
    ))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=fn_id, predicate="IS", value="function",
                      source_ref=src_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=fn_id, predicate="DEFINED_IN", object=mod_id,
                      source_ref=src_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=fn_id, predicate="SOURCE_REF", value=src_ref,
                      source_ref=src_ref, language=lang))

    # calls
    body = _get_child_by_type(node, "block")
    if body:
        for raw_call in _extract_calls(body, source):
            facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                              subject=fn_id, predicate="CALLS",
                              object=f"function:{raw_call}",
                              source_ref=src_ref, language=lang))


def _handle_method(
    node: Node, source: bytes,
    file_path: Path, root_path: Path,
    project_id: str, snapshot_id: str,
    cls_id: str, cls_qname: str, mod_id: str, lang: str,
    entities: list[Entity], facts: list[Fact],
) -> None:
    name = _get_identifier(node, source)
    if not name:
        return
    start, end = _node_lines(node)
    meth_qname = f"{cls_qname}.{name}"
    meth_id = f"method:{meth_qname}"
    src_ref = _source_ref(file_path, root_path, start, end)

    ret = _get_return_type(node, source)
    attrs = json.dumps({"return_type": ret}) if ret else "{}"

    entities.append(Entity(
        project_id=project_id, snapshot_id=snapshot_id,
        id=meth_id, type="method", name=f"{cls_qname.split('.')[-1]}.{name}",
        language=lang, parent_id=cls_id, source_ref=src_ref, attrs_json=attrs,
    ))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=meth_id, predicate="IS", value="method",
                      source_ref=src_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=meth_id, predicate="DEFINED_IN", object=mod_id,
                      source_ref=src_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=meth_id, predicate="BELONGS_TO", object=cls_id,
                      source_ref=src_ref, language=lang))
    facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                      subject=meth_id, predicate="SOURCE_REF", value=src_ref,
                      source_ref=src_ref, language=lang))

    # calls
    body = _get_child_by_type(node, "block")
    if body:
        for raw_call in _extract_calls(body, source):
            facts.append(Fact(project_id=project_id, snapshot_id=snapshot_id,
                              subject=meth_id, predicate="CALLS",
                              object=f"function:{raw_call}",
                              source_ref=src_ref, language=lang))


def _get_return_type(node: Node, source: bytes) -> str | None:
    for child in node.children:
        if child.type == "type":
            return _node_text(child, source)
    return None
