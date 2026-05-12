# Benchmark

Measures token savings: raw source files sent to an LLM vs factmem MCP tool responses for the same discovery queries.

## Two benchmarks

### `benchmark/run.py` — heuristic (does not use real inference)

Estimates token savings using a `len(text) // 4` approximation. No API calls, no cost. Good for quick iteration and comparing changes to the snapshot format or tool responses.

```bash
uv run python benchmark/run.py \
  --root-path /path/to/your/project \
  --project-id yourproject
```

### `benchmark/run_live.py` — live (uses real inference)

Sends the same queries to an actual Claude agent with factmem tools available and reports real `input_tokens` / `output_tokens` from the API. More accurate — reflects actual model behavior, caching effects, and tool call overhead. Requires `ANTHROPIC_API_KEY`.

```bash
uv run python benchmark/run_live.py \
  --root-path /path/to/your/project \
  --project-id yourproject \
  --model claude-haiku-4-5
```

Both scripts auto-generate a snapshot on first run. Pass `--regenerate` to re-index.

```
Shared options:
  --root-path     Repository root to index and benchmark (required)
  --project-id    Label for the project (default: root directory name)
  --output-dir    Where to write the snapshot (default: <root>/../tmp/factmem_bench)
  --snapshot-dir  Point at an existing snapshot dir to skip indexing
  --regenerate    Force re-index even if snapshot already exists

run_live.py only:
  --model         Claude model to use (default: claude-haiku-4-5)
  --max-tokens    Max output tokens per agent turn (default: 10000)
  --verbose       Print per-turn token counts during each query
```

## Picking a pet codebase

Good benchmark targets:

- **10–100 Python files** — small enough to run fast, large enough for cross-file queries to matter
- **Has some class hierarchy** — so `resolve_entity` and `get_module_context` return non-trivial results
- **Has imports across modules** — so IMPORTS and CALLS facts are populated
- A project your team actually works on daily — the savings are most meaningful when the baseline cost is real

Avoid tiny toy projects (the raw baseline is too small to be meaningful) or monorepos without a clear root (index a sub-package instead).

## What the numbers mean

| Column | Meaning |
|--------|---------|
| `Raw` | Tokens if you send every source file as context (or grep-targeted files for targeted queries) |
| `Smart` | Tokens if you already know exactly which file(s) to read (oracle) |
| `MCP(txt)` | Tokens in the factmem tool response (plain-text format, default) |
| `MCP(json)` | Tokens in the factmem tool response (JSON format, `as_json=true`) |
| `txt/raw` | Reduction of plain-text MCP vs naive all-files approach |
| `json/raw` | Reduction of JSON MCP vs naive all-files approach |
| `txt/smart` | Reduction of plain-text MCP vs oracle single-file approach |
| `json/smart` | Reduction of JSON MCP vs oracle single-file approach |

The `TOTAL` row sums each column across all queries. This models the case where each query is an independent session (a different developer, or a new chat) — each one pays the full raw-file cost. In a single session with multiple questions the raw cost would be paid once; savings would be smaller on the first query and larger on every subsequent one.

## Honest caveats

**Token heuristic.** The script uses `len(text) // 4` (chars-per-token approximation). Real tokenizers vary. JSON responses (MCP output) have more structural overhead per character than Python source, so MCP tokens are very slightly underestimated. Both sides use the same formula — the relative comparison is valid even if absolute numbers are approximate.

**Negative savings are real.** Some queries (e.g. single-file import lookup) show MCP costing *more* than smart-oracle. That is correct and not hidden. `get_module_context` returns the full module record plus contained symbols, not just imports — useful context for an LLM but more bytes than the raw file for a small module. The benchmark keeps these rows.

**MCP responses include metadata raw source doesn't.** Entity IDs, predicates, parent links, source refs. More structured, fewer tokens — but not a direct apples-to-apples comparison. The point is that the structured form answers the question with less token spend, not that it contains less information.

**Call graph facts depend on parser quality.** If CALLS facts are sparse (parser misses dynamic dispatch, lambdas, etc.) the call-graph queries look better than they are. Check the `fact_count` in the manifest — if calls are very few relative to entities, treat those results with scepticism.

## Example output

Run the benchmark on any indexed Python codebase to see a table like:

```
  factmem token-savings benchmark
  project=myproject  snapshot=bench  entities=489  facts=4168  files=35

Query                           Raw    Smart  MCP(txt)  MCP(json)  txt/raw  json/raw  txt/smart  json/smart
-------------------------------  -----  -----  --------  ---------  -------  --------  ---------  ----------
List all classes                65572  65572      3761       6120      94%       91%        94%         91%
List all top-level functions    65572  65572     12055      18200      82%       72%        82%         72%
...
```

Typical results on mid-size Python codebases: **80–97% token reduction** vs the all-files baseline.