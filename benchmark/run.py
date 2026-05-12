"""
Token-savings benchmark: raw source files vs factmem MCP tools.

Measures how many tokens each approach consumes to answer
typical code-discovery questions about any indexed codebase.

Usage:
    # From an existing snapshot:
    uv run python benchmark/run.py --snapshot-dir path/to/snapshot_id=bench

    # Auto-index then benchmark:
    uv run python benchmark/run.py \\
        --root-path /path/to/repo \\
        --project-id my_project \\
        [--output-dir /tmp/factmem_bench] \\
        [--regenerate]
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import click
from tabulate import tabulate
from factmem.mcp.format import format_result
from factmem.mcp import tools as T
from factmem.mcp.loader import load

# ---------------------------------------------------------------------------
# Token counting (rough 4-chars-per-token heuristic)
# ---------------------------------------------------------------------------

def tokens(text: str) -> int:
    return max(1, len(text) // 4)


def tokens_json(obj) -> int:
    return tokens(json.dumps(obj, default=str))


# ---------------------------------------------------------------------------
# Snapshot-based raw token helpers
# (no separate disk walk — the snapshot already stores file text)
# ---------------------------------------------------------------------------

def all_file_tokens(snap) -> int:
    return sum(tokens(f["text"]) for f in snap.files if f.get("text"))


def file_tokens(snap, paths: list[str]) -> int:
    return sum(
        tokens(snap.file_by_path[p]["text"])
        for p in paths
        if p in snap.file_by_path and snap.file_by_path[p].get("text")
    )


# ---------------------------------------------------------------------------
# Snapshot generation
# ---------------------------------------------------------------------------

def generate_snapshot(root: Path, project_id: str, output_path: Path) -> Path:
    snapshot_id = "bench"
    cmd = [
        sys.executable, "-m", "factmem.cli",
        "--project-id", project_id,
        "--snapshot-id", snapshot_id,
        "--root-path", str(root),
        "--output-path", str(output_path),
    ]
    print(f"[index] Running: {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr)
        raise RuntimeError("factmem indexing failed")
    print(f"[index] {result.stdout.strip()}")
    return output_path / f"project_id={project_id}" / f"snapshot_id={snapshot_id}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _source_line_count(entity: dict) -> int:
    """Return number of lines covered by entity's source_ref."""
    ref = entity.get("source_ref") or ""
    m = re.match(r"^.+:(\d+)-(\d+)$", ref)
    if m:
        return int(m.group(2)) - int(m.group(1)) + 1
    return 0


def _called_files(snap, entity_id: str) -> list[str]:
    """Return unique file paths of entities called by entity_id."""
    call_facts = T.get_facts(snap, entity_id, predicate="CALLS")
    return list({
        snap.entity_by_id[f["object"]]["source_ref"].split(":")[0]
        for f in call_facts
        if f.get("object") and f["object"] in snap.entity_by_id
    })


# ---------------------------------------------------------------------------
# Benchmark queries
# ---------------------------------------------------------------------------

def build_queries(snap) -> list[dict]:
    """
    Each query dict:
        name        — human label
        mcp_result  — object returned by MCP tool(s)
        raw_tokens  — realistic manual-approach token cost
                      (all files when you'd have to scan everything;
                       grep+read files when that's what you'd actually do)
        smart_tokens— oracle cost: tokens if you already knew the right file(s)
        mcp_tokens  — tokens in MCP response
    """


    all_raw = all_file_tokens(snap)
    queries: list[dict] = []

    def q(
        name: str,
        mcp_result,
        *,
        raw_files: list[str] | None = None,   # realistic manual: grep+read these files
        smart_files: list[str] | None = None,  # oracle: you magically know these files
    ) -> None:
        raw_tok = file_tokens(snap, raw_files) if raw_files is not None else all_raw
        smart_tok = file_tokens(snap, smart_files) if smart_files is not None else all_raw
        queries.append({
            "name": name,
            "mcp_result": mcp_result,
            "raw_tokens": raw_tok,
            "smart_tokens": smart_tok,
            "mcp_txt_tokens": tokens(format_result(mcp_result)),
            "mcp_json_tokens": tokens_json(mcp_result),
        })

    # ------------------------------------------------------------------
    # Q1: enumerate all classes
    # ------------------------------------------------------------------
    q(
        "List all classes",
        T.resolve_entity(snap, "", type_filter="class"),
        # no grep shortcut — have to scan everything or use MCP
    )

    # ------------------------------------------------------------------
    # Q2: enumerate all top-level functions
    # ------------------------------------------------------------------
    q(
        "List all top-level functions",
        T.resolve_entity(snap, "", type_filter="function"),
    )

    # ------------------------------------------------------------------
    # Q3: what does a module import?
    # ------------------------------------------------------------------
    module = next(
        (e for e in snap.entities if "routes" in e["id"] and e["type"] == "module"),
        None,
    ) or next((e for e in snap.entities if e["type"] == "module"), None)
    if module:
        file_path = module["source_ref"].split(":")[0] if module.get("source_ref") else None
        q(
            f"What does {module['name']} import?",
            T.get_module_context(snap, module["id"]),
            raw_files=[file_path] if file_path else None,
            smart_files=[file_path] if file_path else None,
        )

    # ------------------------------------------------------------------
    # Q4: call graph for a function (picks one with "orchestrat" or first)
    # ------------------------------------------------------------------
    orch = T.resolve_entity(snap, "orchestrat") or T.resolve_entity(snap, "", type_filter="function")
    if orch:
        target = orch[0]
        q(
            f"Call graph for {target['name']}",
            T.get_facts(snap, target["id"], predicate="CALLS"),
        )

    # ------------------------------------------------------------------
    # Q5: source of the first class
    # ------------------------------------------------------------------
    classes = T.resolve_entity(snap, "", type_filter="class")
    if classes:
        cls = classes[0]
        file_path = cls["source_ref"].split(":")[0] if cls.get("source_ref") else None
        q(
            f"Source of class {cls['name']}",
            T.get_source(snap, cls["id"]),
            raw_files=[file_path] if file_path else None,
            smart_files=[file_path] if file_path else None,
        )

    # ------------------------------------------------------------------
    # Q6: full change context for a method
    #     Realistic baseline = grep finds the file, then read it + called files.
    # ------------------------------------------------------------------
    methods = T.resolve_entity(snap, "", type_filter="method")
    if methods:
        m = methods[0]
        file_path = m["source_ref"].split(":")[0] if m.get("source_ref") else None
        called = _called_files(snap, m["id"])
        relevant = ([file_path] if file_path else []) + called
        q(
            f"Change context for {m['name']}",
            T.get_change_context(snap, m["id"]),
            raw_files=relevant,   # grep finds method → read its file + callees
            smart_files=relevant,
        )

    # ------------------------------------------------------------------
    # Q7: resolve a symbol by partial name
    #     Realistic raw: grep for the name → read the file(s) where it's defined.
    # ------------------------------------------------------------------
    if snap.entities:
        mid_entity = snap.entities[len(snap.entities) // 2]
        target_name = mid_entity["name"].split(".")[-1]
        matches = T.resolve_entity(snap, target_name)
        match_files = list({
            e["source_ref"].split(":")[0]
            for e in matches
            if e.get("source_ref")
        })
        q(
            f'Resolve symbol "{target_name}"',
            matches,
            raw_files=match_files,   # grep finds the file(s), then read them
            smart_files=match_files,
        )

    # ------------------------------------------------------------------
    # Q8: reconstruct high-level application architecture
    #     What modules exist, what do they import, what classes/functions
    #     live in each? Requires scanning everything without MCP.
    # ------------------------------------------------------------------
    all_modules = T.resolve_entity(snap, "", type_filter="module")
    all_imports = [f for f in snap.facts if f["predicate"] == "IMPORTS"]
    top_level_classes = T.resolve_entity(snap, "", type_filter="class")
    architecture_result = {
        "modules": all_modules,
        "import_graph": all_imports,
        "top_level_classes": top_level_classes,
    }
    q(
        "Reconstruct application architecture",
        architecture_result,
        # no targeted grep possible — must read all files
    )

    # ------------------------------------------------------------------
    # Q9: find the largest class and get its full source
    #     Without MCP: scan all files and parse to find the biggest class.
    #     With MCP: list classes (with source_refs containing line ranges),
    #     identify largest, then fetch source.
    # ------------------------------------------------------------------
    if classes:
        largest_cls = max(classes, key=_source_line_count)
        largest_file = (
            largest_cls["source_ref"].split(":")[0]
            if largest_cls.get("source_ref") else None
        )
        largest_source = T.get_source(snap, largest_cls["id"])
        # MCP cost = class listing (already known from Q1) + source fetch
        # We model it as the two-call sequence a real agent would make.
        q(
            f"Largest class: {largest_cls['name']} ({_source_line_count(largest_cls)} lines)",
            {"class_list": classes, "source": largest_source},
            # raw: must scan all files to find the largest class
            # smart: once you know the file, just read it
            smart_files=[largest_file] if largest_file else None,
        )

    # ------------------------------------------------------------------
    # Q10: find tests for a function/class
    #      Agent is about to change something and needs to know which
    #      tests cover it, without reading every test file.
    #      Pick the entity that is most likely to have test coverage.
    # ------------------------------------------------------------------
    # prefer a non-test entity that has callers or is imported by tests
    test_file_paths = {
        f["path"] for f in snap.files
        if "test" in f["path"].replace("\\", "/").lower()
    }
    candidate = next(
        (e for e in snap.entities
         if e["type"] in ("function", "method", "class")
         and (e.get("source_ref") or "").split(":")[0] not in test_file_paths),
        None,
    )
    if candidate:
        test_result = T.find_tests_for(snap, candidate["id"])
        found_test_files = test_result.get("test_files") or []
        q(
            f"Find tests for {candidate['name']}",
            test_result,
            # raw: must grep through all test files to find coverage
            raw_files=list(test_file_paths),
            # smart: once you know which test files cover it, read only those
            smart_files=found_test_files if found_test_files else list(test_file_paths),
        )

    return queries


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def pct_saved(baseline: int, mcp: int) -> str:
    if baseline == 0:
        return "n/a"
    saved = 1 - mcp / baseline
    return f"{saved * 100:.0f}%"


def print_report(queries: list[dict], manifest: dict) -> None:
    snap_info = (
        f"project={manifest['project_id']}  snapshot={manifest['snapshot_id']}  "
        f"entities={manifest['entity_count']}  facts={manifest['fact_count']}  "
        f"files={manifest['file_count']}"
    )

    total_raw = total_smart = total_txt = total_json = 0
    rows = []
    for entry in queries:
        r = entry["raw_tokens"]
        s = entry["smart_tokens"]
        t = entry["mcp_txt_tokens"]
        j = entry["mcp_json_tokens"]
        total_raw += r
        total_smart += s
        total_txt += t
        total_json += j
        rows.append([
            entry["name"],
            f"{r:,}", f"{s:,}",
            f"{t:,}", f"{j:,}",
            pct_saved(r, t), pct_saved(r, j),
            pct_saved(s, t), pct_saved(s, j),
        ])

    rows.append([""] * 9)
    rows.append([
        "TOTAL",
        f"{total_raw:,}", f"{total_smart:,}",
        f"{total_txt:,}", f"{total_json:,}",
        pct_saved(total_raw, total_txt), pct_saved(total_raw, total_json),
        pct_saved(total_smart, total_txt), pct_saved(total_smart, total_json),
    ])

    headers = ["Query", "Raw", "Smart", "MCP(txt)", "MCP(json)", "txt/raw", "json/raw", "txt/smart", "json/smart"]
    align = ("left",) + ("right",) * 8
    table = tabulate(rows, headers=headers, tablefmt="simple", colalign=align)

    print()
    print("  factmem token-savings benchmark")
    print(f"  {snap_info}")
    print()
    print(table)
    print()
    print("  Raw        — realistic manual cost: grep+read for targeted queries; all files for broad scans")
    print("  Smart      — oracle cost: tokens if you already know exactly which file(s) to read")
    print("  MCP(txt)   — plain-text formatted tool response (default server mode)")
    print("  MCP(json)  — JSON formatted tool response (as_json=true)")
    print("  */raw      — savings vs realistic manual approach")
    print("  */smart    — savings vs oracle single-file approach")
    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@click.command()
@click.option("--snapshot-dir", default=None, type=click.Path(file_okay=False),
              help="Existing snapshot dir (skips indexing). If omitted, --root-path is required.")
@click.option("--root-path", default=None, type=click.Path(exists=True, file_okay=False),
              help="Repository root to index (used when --snapshot-dir is omitted or --regenerate is set).")
@click.option("--project-id", default=None,
              help="Project ID for snapshot generation (defaults to root directory name).")
@click.option("--output-dir", default=None, type=click.Path(file_okay=False),
              help="Base output dir for generated snapshots (default: $FACTMEM_BENCH_DIR or <root>/../tmp/factmem_bench).")
@click.option("--regenerate", is_flag=True, default=False,
              help="Force re-index even if snapshot-dir already exists.")
def main(
    snapshot_dir: str | None,
    root_path: str | None,
    project_id: str | None,
    output_dir: str | None,
    regenerate: bool,
) -> None:

    snap_dir: Path | None = Path(snapshot_dir) if snapshot_dir else None

    if snap_dir is None or regenerate:
        if root_path is None:
            raise click.UsageError("--root-path is required when --snapshot-dir is not provided.")
        root = Path(root_path)
        pid = project_id or root.name
        output_base = Path(
            output_dir
            or os.environ.get("FACTMEM_BENCH_DIR")
            or root.parent / "tmp" / "factmem_bench"
        )
        if snap_dir is None:
            snap_dir = output_base / f"project_id={pid}" / "snapshot_id=bench"
        if regenerate or not (snap_dir / "manifest.json").exists():
            snap_dir = generate_snapshot(root, pid, output_base)

    assert snap_dir is not None
    print(f"[load] Loading snapshot from {snap_dir}")
    snap = load(snap_dir)
    print(f"[load] {len(snap.entities)} entities, {len(snap.facts)} facts, {len(snap.files)} files")

    print("[bench] Building queries …")
    queries = build_queries(snap)

    print_report(queries, snap.manifest)


if __name__ == "__main__":
    main()
