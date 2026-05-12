# factmem CLI Usage

## Install

```bash
uv pip install -e .
```

Two commands are registered: `code-knowledge-index` and `factmem-mcp`.

---

## code-knowledge-index

Parses source code and writes a snapshot of entities, facts, and files as Parquet artifacts.

### Synopsis

```
code-knowledge-index \
  --project-id <id> \
  --snapshot-id <id> \
  --root-path <dir> \
  [--factmem | --output-path <dir>] \
  [--include <glob>]... \
  [--exclude <glob>]... \
  [--language <lang>]... \
  [--verbose]
```

### Options

| Flag | Required | Description |
|------|----------|-------------|
| `--project-id` | yes | Logical project name |
| `--snapshot-id` | yes | Snapshot label — git SHA, branch build ID, or any stable string |
| `--root-path` | yes | Repository root to scan |
| `--factmem` | no* | Write snapshot flat to `<root-path>/.factmem/` for use with `factmem-mcp` |
| `--output-path` | no* | Directory to write artifacts into (legacy nested layout) |
| `--include` | no | Include only files matching glob (relative to root); repeatable |
| `--exclude` | no | Exclude files matching glob (relative to root); repeatable |
| `--language` | no | Restrict to language(s): `python`, `java`, `go`; repeatable |
| `--verbose` | no | Enable debug logging |

\* One of `--factmem` or `--output-path` is required.

### Recommended: flat layout with `--factmem`

```bash
code-knowledge-index \
  --project-id myproject \
  --snapshot-id $(git rev-parse HEAD) \
  --root-path . \
  --factmem
```

Writes directly to `.factmem/` in the repo root. `factmem-mcp` auto-discovers this on startup.

### Output layout

**Flat (`--factmem`):**

```
.factmem/
  manifest.json
  entities.parquet
  facts.parquet
  files.parquet
```

**Nested (`--output-path`):**

```
out/
  project_id=myproject/
    snapshot_id=<sha>/
      manifest.json
      entities.parquet
      facts.parquet
      files.parquet
```

`manifest.json` is written only on successful completion. Non-zero exit on failure.

### Filtering examples

```bash
# Only index src/ directory
code-knowledge-index ... --include "src/**"

# Exclude tests and vendored code
code-knowledge-index ... --exclude "tests/**" --exclude "vendor/**"

# Python only
code-knowledge-index ... --language python
```

---

## factmem-mcp

MCP stdio server that exposes snapshot query tools to models and MCP clients.

### Synopsis

```
factmem-mcp [--snapshot-dir <dir>] [--verbose]
```

If `--snapshot-dir` is omitted, the server walks up from the current working directory looking for a `.factmem/` folder with a valid `manifest.json`. If found, it loads automatically. If not found, it starts unloaded — call the `discover_snapshot` tool to index and load on demand.

### Examples

```bash
# Auto-discover from CWD (recommended)
factmem-mcp

# Explicit snapshot dir (flat layout)
factmem-mcp --snapshot-dir .factmem/

# Explicit snapshot dir (legacy nested layout)
factmem-mcp --snapshot-dir ./out/project_id=myproject/snapshot_id=abc123
```

### Available MCP tools

| Tool | Description |
|------|-------------|
| `discover_snapshot` | Discover or generate a snapshot for the current project. Walks up to the git root, loads `.factmem/` if present, or indexes the repo and creates it. Call this first if the server started without a pre-loaded snapshot. |
| `reindex` | Re-index the codebase and reload the snapshot. Always re-runs the extractor even if a snapshot already exists. Call after editing source files to refresh the index. |
| `resolve_entity` | Find entities by name or id substring; optional `type` and `language` filters |
| `get_entity` | Get entity record by exact entity id |
| `get_facts` | Get facts where entity is subject or object; optional `predicate` filter |
| `get_module_context` | Get module entity + contained symbols + imports |
| `get_source` | Get source text slice for a `source_ref` or entity id |
| `get_change_context` | Full change context: entity + owner + imports + calls + source |
| `find_tests_for` | Find test functions and test files that cover a given entity |

### Wire up to Claude Code

Add to `.claude/settings.json` (server auto-discovers the snapshot from the project root):

```json
{
  "mcpServers": {
    "factmem": {
      "command": "factmem-mcp"
    }
  }
}
```

If the project hasn't been indexed yet, ask the agent to call `discover_snapshot` — it will index the repo and load the snapshot automatically.

---

## Typical workflow

### Local development

```bash
# 1. Index once (or after significant changes)
code-knowledge-index \
  --project-id myproject \
  --snapshot-id $(git rev-parse HEAD) \
  --root-path . \
  --factmem

# 2. Configure Claude Code (one-time, no paths to maintain)
# .claude/settings.json: { "mcpServers": { "factmem": { "command": "factmem-mcp" } } }

# 3. The server auto-discovers .factmem/ on every startup
```

### CI/CD with shared artifacts

```bash
# 1. Index on every push
code-knowledge-index \
  --project-id myproject \
  --snapshot-id "$CI_COMMIT_SHA" \
  --root-path . \
  --output-path ./artifacts/factmem

# 2. Upload artifacts/factmem/ to shared storage

# 3. Serve locally when needed
factmem-mcp \
  --snapshot-dir ./artifacts/factmem/project_id=myproject/snapshot_id="$CI_COMMIT_SHA"
```

---

## Language support

| Language | Extensions | Status                                             |
|----------|------------|----------------------------------------------------|
| Python | `.py` | Parsed — entities, facts, imports, calls extracted |
| Java | `.java` | TBD                                                |
| Go | `.go` | TBD                                                |
