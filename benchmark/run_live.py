"""
Live token benchmark: raw-file heuristic vs actual Claude API usage.

Runs the same queries as benchmark/run.py but sends each to a real Claude
agent with factmem tools available, then reports actual input_tokens
(uploaded) and output_tokens (downloaded) from the API.

Usage:
    # From an existing snapshot:
    uv run python benchmark/run_live.py --snapshot-dir path/to/snapshot

    # Auto-index then benchmark:
    uv run python benchmark/run_live.py \\
        --root-path /path/to/repo \\
        --project-id my_project \\
        [--model claude-haiku-4-5] \\
        [--max-tokens 1000] \\
        [--regenerate] \\
        [--verbose]

Requires ANTHROPIC_API_KEY in environment.
"""
from dotenv import load_dotenv

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import time

import anthropic
import click
from tabulate import tabulate
from factmem.mcp.format import format_result

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
load_dotenv()

DEFAULT_MODEL = "claude-haiku-4-5"
DEFAULT_MAX_TOKENS = 10000

SYSTEM_PROMPT = (
    "You are a code-knowledge assistant. "
    "Use the provided factmem tools to answer questions about the codebase. "
    "Be concise — answer directly using tool results."
)

# ---------------------------------------------------------------------------
# Tool definitions (mirrors server.py)
# ---------------------------------------------------------------------------

TOOL_DEFS = [
    {
        "name": "resolve_entity",
        "description": "Find entities by name or id substring",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Name or id substring"},
                "type": {"type": "string", "description": "Filter: class, function, method, module"},
                "language": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_entity",
        "description": "Get entity record by exact id",
        "input_schema": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "name": "get_facts",
        "description": "Get facts where entity is subject or object",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "predicate": {"type": "string", "description": "Filter: CALLS, IMPORTS, etc."},
            },
            "required": ["entity_id"],
        },
    },
    {
        "name": "get_module_context",
        "description": "Get module entity + contained symbols + imports",
        "input_schema": {
            "type": "object",
            "properties": {"module_id": {"type": "string"}},
            "required": ["module_id"],
        },
    },
    {
        "name": "get_source",
        "description": "Get source text for a source_ref or entity id",
        "input_schema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "Entity id or source_ref like src/foo.py:4-22"},
            },
            "required": ["ref"],
        },
    },
    {
        "name": "get_change_context",
        "description": "Get full change context: entity + owner + imports + calls + source",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Entity name or id"}},
            "required": ["query"],
        },
    },
    {
        "name": "find_tests_for",
        "description": "Find test functions and test files that cover a given entity",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Entity name or id"}},
            "required": ["query"],
        },
    },
]

# ---------------------------------------------------------------------------
# Token counting (heuristic, same as run.py — used only for raw baseline)
# ---------------------------------------------------------------------------


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _all_file_tokens(snap) -> int:
    return sum(_tokens(f["text"]) for f in snap.files if f.get("text"))


def _file_tokens(snap, paths: list[str]) -> int:
    return sum(
        _tokens(snap.file_by_path[p]["text"])
        for p in paths
        if p in snap.file_by_path and snap.file_by_path[p].get("text")
    )


# ---------------------------------------------------------------------------
# Snapshot generation (identical to run.py)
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
# Tool dispatcher
# ---------------------------------------------------------------------------


def _dispatch(snap, name: str, args: dict) -> object:
    from factmem.mcp import tools as T

    if name == "resolve_entity":
        return T.resolve_entity(snap, args["query"],
                                type_filter=args.get("type"),
                                language=args.get("language"))
    if name == "get_entity":
        return T.get_entity(snap, args["entity_id"])
    if name == "get_facts":
        return T.get_facts(snap, args["entity_id"], predicate=args.get("predicate"))
    if name == "get_module_context":
        return T.get_module_context(snap, args["module_id"])
    if name == "get_source":
        return T.get_source(snap, args["ref"])
    if name == "get_change_context":
        return T.get_change_context(snap, args["query"])
    if name == "find_tests_for":
        return T.find_tests_for(snap, args["query"])
    return {"error": f"unknown tool: {name}"}


# ---------------------------------------------------------------------------
# Live agent runner
# ---------------------------------------------------------------------------


def run_live_query(
    client: anthropic.Anthropic,
    snap,
    question: str,
    model: str,
    max_tokens: int,
    verbose: bool = False,
) -> dict:
    """Send one question to Claude with factmem tools. Return actual API usage."""
    messages: list[dict] = [{"role": "user", "content": question}]
    total_input = 0
    total_output = 0
    tool_call_names: list[str] = []
    turns = 0

    while True:
        response = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=SYSTEM_PROMPT,
            tools=TOOL_DEFS,
            messages=messages,
        )

        total_input += response.usage.input_tokens
        total_output += response.usage.output_tokens
        turns += 1

        if verbose:
            print(
                f"    turn {turns}: stop={response.stop_reason} "
                f"in={response.usage.input_tokens} out={response.usage.output_tokens}"
            )

        if response.stop_reason == "max_tokens":
            print(f"    [warn] max_tokens={max_tokens} reached on turn {turns}")
            break

        if response.stop_reason != "tool_use":
            break

        # collect tool calls and send results back
        tool_results = []
        for block in response.content:
            if block.type == "tool_use":
                tool_call_names.append(block.name)
                result = _dispatch(snap, block.name, block.input)
                text_result = format_result(result)
                if verbose:
                    print(f"      tool: {block.name}({block.input}) → {len(text_result)} chars")
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": text_result,
                })

        # must append full response.content (not just text) for correct conversation state
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": tool_results})

    return {
        "input_tokens": total_input,
        "output_tokens": total_output,
        "total_tokens": total_input + total_output,
        "turns": turns,
        "tool_calls": tool_call_names,
    }


# ---------------------------------------------------------------------------
# Helpers (mirrors run.py)
# ---------------------------------------------------------------------------


def _source_line_count(entity: dict) -> int:
    ref = entity.get("source_ref") or ""
    m = re.match(r"^.+:(\d+)-(\d+)$", ref)
    if m:
        return int(m.group(2)) - int(m.group(1)) + 1
    return 0


def _called_files(snap, entity_id: str) -> list[str]:
    from factmem.mcp import tools as T

    call_facts = T.get_facts(snap, entity_id, predicate="CALLS")
    return list({
        snap.entity_by_id[f["object"]]["source_ref"].split(":")[0]
        for f in call_facts
        if f.get("object") and f["object"] in snap.entity_by_id
    })


# ---------------------------------------------------------------------------
# Query builders
# ---------------------------------------------------------------------------


def build_queries(
    snap,
    client: anthropic.Anthropic,
    model: str,
    max_tokens: int,
    verbose: bool = False,
) -> list[dict]:
    from factmem.mcp import tools as T

    all_raw = _all_file_tokens(snap)
    queries: list[dict] = []

    def q(
        name: str,
        question: str,
        *,
        raw_files: list[str] | None = None,
        smart_files: list[str] | None = None,
    ) -> None:
        raw_tok = _file_tokens(snap, raw_files) if raw_files is not None else all_raw
        smart_tok = _file_tokens(snap, smart_files) if smart_files is not None else all_raw
        idx = len(queries) + 1
        if idx > 1:
            time.sleep(10)
        print(f"  [{idx:02d}] {name} …")
        usage = run_live_query(client, snap, question, model, max_tokens, verbose=verbose)
        queries.append({
            "name": name,
            "raw_tokens": raw_tok,
            "smart_tokens": smart_tok,
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "total_tokens": usage["total_tokens"],
            "turns": usage["turns"],
            "tool_calls": usage["tool_calls"],
        })

    # Q1: enumerate all classes
    q(
        "List all classes",
        "List all the classes defined in this codebase.",
    )

    # Q2: enumerate all top-level functions
    q(
        "List all top-level functions",
        "List all top-level functions defined in this codebase.",
    )

    # Q3: what does a module import?
    module = next(
        (e for e in snap.entities if "routes" in e["id"] and e["type"] == "module"),
        None,
    ) or next((e for e in snap.entities if e["type"] == "module"), None)
    if module:
        file_path = module["source_ref"].split(":")[0] if module.get("source_ref") else None
        q(
            f"What does {module['name']} import?",
            f"What does the module '{module['name']}' import? "
            f"Use get_module_context with module_id: {module['id']}",
            raw_files=[file_path] if file_path else None,
            smart_files=[file_path] if file_path else None,
        )

    # Q4: call graph for a function
    orch = T.resolve_entity(snap, "orchestrat") or T.resolve_entity(snap, "", type_filter="function")
    if orch:
        target = orch[0]
        q(
            f"Call graph for {target['name']}",
            f"Show the call graph for function '{target['name']}' (entity id: {target['id']}).",
        )

    # Q5: source of the first class
    classes = T.resolve_entity(snap, "", type_filter="class")
    if classes:
        cls = classes[0]
        file_path = cls["source_ref"].split(":")[0] if cls.get("source_ref") else None
        q(
            f"Source of class {cls['name']}",
            f"Show the source code of class '{cls['name']}' (entity id: {cls['id']}).",
            raw_files=[file_path] if file_path else None,
            smart_files=[file_path] if file_path else None,
        )

    # Q6: full change context for a method
    methods = T.resolve_entity(snap, "", type_filter="method")
    if methods:
        m = methods[0]
        file_path = m["source_ref"].split(":")[0] if m.get("source_ref") else None
        called = _called_files(snap, m["id"])
        relevant = ([file_path] if file_path else []) + called
        q(
            f"Change context for {m['name']}",
            f"Get the full change context for method '{m['name']}' (entity id: {m['id']}).",
            raw_files=relevant,
            smart_files=relevant,
        )

    # Q7: resolve a symbol by partial name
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
            f"Find and describe the entity named '{target_name}' in the codebase.",
            raw_files=match_files,
            smart_files=match_files,
        )

    # Q8: reconstruct high-level application architecture
    q(
        "Reconstruct application architecture",
        (
            "Reconstruct the high-level application architecture: "
            "list all modules, their import relationships, and top-level classes."
        ),
    )

    # Q9: find the largest class and show its source
    if classes:
        largest_cls = max(classes, key=_source_line_count)
        largest_file = (
            largest_cls["source_ref"].split(":")[0]
            if largest_cls.get("source_ref") else None
        )
        q(
            f"Largest class: {largest_cls['name']} ({_source_line_count(largest_cls)} lines)",
            "Find the largest class in the codebase and show its source code.",
            smart_files=[largest_file] if largest_file else None,
        )

    # Q10: find tests for a function/class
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
            f"Find all tests that cover '{candidate['name']}' (entity id: {candidate['id']}).",
            raw_files=list(test_file_paths),
            smart_files=found_test_files if found_test_files else list(test_file_paths),
        )

    return queries


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _pct_saved(baseline: int, actual: int) -> str:
    if baseline == 0:
        return "n/a"
    saved = 1 - actual / baseline
    return f"{saved * 100:.0f}%"


def print_report(queries: list[dict], manifest: dict, model: str, max_tokens: int) -> None:
    snap_info = (
        f"project={manifest['project_id']}  snapshot={manifest['snapshot_id']}  "
        f"entities={manifest['entity_count']}  facts={manifest['fact_count']}  "
        f"files={manifest['file_count']}  model={model}  max_tokens/turn={max_tokens}"
    )

    total_raw = total_smart = total_input = total_output = total_total = 0
    rows = []
    for entry in queries:
        r = entry["raw_tokens"]
        s = entry["smart_tokens"]
        inp = entry["input_tokens"]
        out = entry["output_tokens"]
        tot = entry["total_tokens"]
        total_raw += r
        total_smart += s
        total_input += inp
        total_output += out
        total_total += tot
        rows.append([
            entry["name"],
            f"{r:,}", f"{s:,}",
            f"{inp:,}", f"{out:,}", f"{tot:,}",
            len(entry["tool_calls"]),
            _pct_saved(r, tot),
            _pct_saved(s, tot),
        ])

    rows.append([""] * 9)
    rows.append([
        "TOTAL",
        f"{total_raw:,}", f"{total_smart:,}",
        f"{total_input:,}", f"{total_output:,}", f"{total_total:,}",
        "",
        _pct_saved(total_raw, total_total),
        _pct_saved(total_smart, total_total),
    ])

    headers = [
        "Query", "vanilla(all)", "vanilla(oracle)",
        "factmem in", "factmem out", "factmem total",
        "MCP calls", "saved/vanilla", "saved/oracle",
    ]
    align = ("left",) + ("right",) * 8
    table = tabulate(rows, headers=headers, tablefmt="simple", colalign=align)

    print()
    print("  factmem live token benchmark")
    print(f"  {snap_info}")
    print()
    print(table)
    print()
    print("  vanilla(all)    — vanilla agent: heuristic cost sending all files (or relevant subset)")
    print("  vanilla(oracle) — vanilla agent: heuristic cost if it magically knew which file(s) to read")
    print(f"  factmem in      — factmem MCP agent: actual input_tokens ({model})")
    print(f"  factmem out     — factmem MCP agent: actual output_tokens ({model})")
    print("  factmem total   — factmem MCP agent: input + output (total billed tokens)")
    print("  MCP calls       — number of factmem tool calls made")
    print("  saved/vanilla   — token reduction vs vanilla all-files baseline")
    print("  saved/oracle    — token reduction vs vanilla oracle baseline")
    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


@click.command()
@click.option("--snapshot-dir", default=None, type=click.Path(file_okay=False),
              help="Existing snapshot dir (skips indexing).")
@click.option("--root-path", default=None, type=click.Path(exists=True, file_okay=False),
              help="Repository root to index (used when --snapshot-dir is omitted).")
@click.option("--project-id", default=None,
              help="Project ID for snapshot generation (defaults to root dir name).")
@click.option("--output-dir", default=None, type=click.Path(file_okay=False),
              help="Base output dir for generated snapshots.")
@click.option("--regenerate", is_flag=True, default=False,
              help="Force re-index even if snapshot already exists.")
@click.option("--model", default=DEFAULT_MODEL, show_default=True,
              help="Claude model to use for live queries.")
@click.option("--max-tokens", default=DEFAULT_MAX_TOKENS, show_default=True, type=int,
              help="Max output tokens per agent turn.")
@click.option("--verbose", is_flag=True, default=False,
              help="Print per-turn token counts during each query.")
def main(
    snapshot_dir: str | None,
    root_path: str | None,
    project_id: str | None,
    output_dir: str | None,
    regenerate: bool,
    model: str,
    max_tokens: int,
    verbose: bool,
) -> None:
    from factmem.mcp.loader import load

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise click.UsageError("ANTHROPIC_API_KEY environment variable is required.")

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

    client = anthropic.Anthropic(api_key=api_key)
    print(f"[bench] Running live queries: model={model}  max_tokens/turn={max_tokens} …")
    queries = build_queries(snap, client, model, max_tokens, verbose=verbose)

    print_report(queries, snap.manifest, model, max_tokens)


if __name__ == "__main__":
    main()