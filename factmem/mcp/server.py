"""MCP stdio server exposing snapshot query tools."""
import logging
import os
import sys
from pathlib import Path

import click
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types

from factmem.mcp.loader import load, find_factmem_dir, SnapshotData
from factmem.mcp import tools as T
from factmem.mcp.format import format_result

log = logging.getLogger(__name__)


class SnapHolder:
    def __init__(self, snap: SnapshotData | None = None) -> None:
        self.snap = snap


def _find_repo_root(start: Path) -> Path:
    current = start.resolve()
    while True:
        if (current / ".git").exists():
            return current
        parent = current.parent
        if parent == current:
            return start.resolve()
        current = parent


def _do_index(start: Path) -> SnapshotData:
    from factmem.pipeline import extractor
    from factmem.pipeline.writer import write_snapshot_flat

    repo_root = _find_repo_root(start)
    factmem_dir = repo_root / ".factmem"
    snap_obj = extractor.run(
        project_id=repo_root.name,
        snapshot_id="latest",
        root_path=repo_root,
    )
    write_snapshot_flat(snap_obj, factmem_dir)
    return load(factmem_dir)


def build_server(holder: SnapHolder) -> Server:
    server = Server("factmem")

    _AS_JSON_PROP = {"as_json": {"type": "boolean", "description": "Return raw JSON instead of plain text (default: false)"}}

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name="resolve_entity",
                description="Find entities by name or id substring",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "type": {"type": "string"},
                        "language": {"type": "string"},
                        **_AS_JSON_PROP,
                    },
                    "required": ["query"],
                },
            ),
            types.Tool(
                name="get_entity",
                description="Get entity record by exact id",
                inputSchema={
                    "type": "object",
                    "properties": {"entity_id": {"type": "string"}, **_AS_JSON_PROP},
                    "required": ["entity_id"],
                },
            ),
            types.Tool(
                name="get_facts",
                description="Get facts where entity is subject or object",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "entity_id": {"type": "string"},
                        "predicate": {"type": "string"},
                        **_AS_JSON_PROP,
                    },
                    "required": ["entity_id"],
                },
            ),
            types.Tool(
                name="get_module_context",
                description="Get module entity + contained symbols + imports",
                inputSchema={
                    "type": "object",
                    "properties": {"module_id": {"type": "string"}, **_AS_JSON_PROP},
                    "required": ["module_id"],
                },
            ),
            types.Tool(
                name="get_source",
                description="Get source text slice for a source_ref or entity id",
                inputSchema={
                    "type": "object",
                    "properties": {"ref": {"type": "string"}, **_AS_JSON_PROP},
                    "required": ["ref"],
                },
            ),
            types.Tool(
                name="get_change_context",
                description="Get full change context: entity + owner + imports + calls + source",
                inputSchema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}, **_AS_JSON_PROP},
                    "required": ["query"],
                },
            ),
            types.Tool(
                name="find_tests_for",
                description="Find test functions and test files that cover a given entity",
                inputSchema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}, **_AS_JSON_PROP},
                    "required": ["query"],
                },
            ),
            types.Tool(
                name="discover_snapshot",
                description=(
                    "Discover and load a factmem snapshot. Walks up from root_path to find the "
                    "git repo root, then loads or auto-generates a snapshot in <repo_root>/.factmem/. "
                    "Must be called before other tools if no --snapshot-dir was provided at startup."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "root_path": {
                            "type": "string",
                            "description": "Directory to start discovery from (defaults to CWD)",
                        },
                    },
                    "required": [],
                },
            ),
            types.Tool(
                name="reindex",
                description=(
                    "Re-index the codebase and reload the snapshot. Always re-runs the extractor "
                    "even if a snapshot already exists. Call after editing source files."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "root_path": {
                            "type": "string",
                            "description": "Directory to start from (defaults to CWD)",
                        },
                    },
                    "required": [],
                },
            ),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
        import json

        if name not in ("discover_snapshot", "reindex") and holder.snap is None:
            return [types.TextContent(
                type="text",
                text="No snapshot loaded. Call discover_snapshot first.",
            )]

        as_json: bool = arguments.get("as_json", False)

        if name == "resolve_entity":
            result = T.resolve_entity(holder.snap, arguments["query"],
                                      type_filter=arguments.get("type"),
                                      language=arguments.get("language"))
        elif name == "get_entity":
            result = T.get_entity(holder.snap, arguments["entity_id"])
        elif name == "get_facts":
            result = T.get_facts(holder.snap, arguments["entity_id"],
                                 predicate=arguments.get("predicate"))
        elif name == "get_module_context":
            result = T.get_module_context(holder.snap, arguments["module_id"])
        elif name == "get_source":
            result = T.get_source(holder.snap, arguments["ref"])
        elif name == "get_change_context":
            result = T.get_change_context(holder.snap, arguments["query"])
        elif name == "find_tests_for":
            result = T.find_tests_for(holder.snap, arguments["query"])
        elif name == "discover_snapshot":
            start = Path(arguments.get("root_path") or os.getcwd())
            repo_root = _find_repo_root(start)
            factmem_dir = repo_root / ".factmem"
            if (factmem_dir / "manifest.json").exists():
                holder.snap = load(factmem_dir)
                status = "loaded"
            else:
                holder.snap = _do_index(start)
                status = "indexed"
            result = {
                "status": status,
                "snapshot_dir": str(factmem_dir),
                "project_id": holder.snap.project_id,
                "snapshot_id": holder.snap.snapshot_id,
                "entity_count": len(holder.snap.entities),
                "fact_count": len(holder.snap.facts),
                "file_count": len(holder.snap.files),
            }
        elif name == "reindex":
            start = Path(arguments.get("root_path") or os.getcwd())
            holder.snap = _do_index(start)
            result = {
                "status": "indexed",
                "snapshot_dir": str(_find_repo_root(start) / ".factmem"),
                "project_id": holder.snap.project_id,
                "snapshot_id": holder.snap.snapshot_id,
                "entity_count": len(holder.snap.entities),
                "fact_count": len(holder.snap.facts),
                "file_count": len(holder.snap.files),
            }
        else:
            result = {"error": f"Unknown tool: {name}"}

        text = json.dumps(result, indent=2, default=str) if as_json else format_result(result)
        return [types.TextContent(type="text", text=text)]

    return server


@click.command("factmem-mcp")
@click.option("--snapshot-dir", required=False, default=None,
              type=click.Path(file_okay=False),
              help="Path to snapshot directory (contains manifest.json). "
                   "If omitted, auto-discovers from CWD or call discover_snapshot.")
@click.option("--verbose", is_flag=True)
def mcp_main(snapshot_dir: str | None, verbose: bool) -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.DEBUG if verbose else logging.INFO)

    holder = SnapHolder()

    if snapshot_dir:
        snap = load(Path(snapshot_dir))
        log.info("Loaded snapshot %s/%s: %d entities, %d facts",
                 snap.project_id, snap.snapshot_id, len(snap.entities), len(snap.facts))
        holder.snap = snap
    else:
        factmem_dir = find_factmem_dir(Path.cwd())
        if factmem_dir is not None:
            snap = load(factmem_dir)
            log.info("Auto-discovered snapshot %s/%s from %s",
                     snap.project_id, snap.snapshot_id, factmem_dir)
            holder.snap = snap
        else:
            log.info("No snapshot found. Clients should call discover_snapshot.")

    server = build_server(holder)
    import asyncio

    async def _run():
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())

    asyncio.run(_run())
