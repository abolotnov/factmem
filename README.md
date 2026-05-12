# factmem

A deterministic facts pipeline for codebases. Parses source code into a compact, structured snapshot of entities and facts — so LLMs can answer questions about your code without reading every file.

## The problem

Every time a developer starts a session with an LLM on a shared codebase, the model needs context. Without an index, that means dumping raw source files — tens of thousands of tokens — just to answer basic questions. In a team of five, that's five people burning the same tokens every day on the same repo.

## How it works

`factmem` runs a pipeline against your repo root and emits a snapshot:

- **Entities** — modules, classes, functions, methods (stable semantic IDs, no line numbers in identity)
- **Facts** — `IS`, `DEFINED_IN`, `BELONGS_TO`, `IMPORTS`, `CALLS`, `SOURCE_REF` predicates
- **Files** — source text for slice retrieval

Parsing uses [Tree-sitter](https://tree-sitter.github.io/tree-sitter/) for reliable AST extraction across languages. Snapshots are written as Parquet files. An MCP server loads the snapshot and exposes query tools to models — resolve a symbol, get its facts, trace calls, fetch a source slice.

## MCP tools

| Tool | What it answers |
|---|---|
| `discover_snapshot` | Find or generate the snapshot for this repo |
| `reindex` | Re-index after source files change |
| `resolve_entity` | Find classes, functions, methods by name |
| `get_entity` | Get a single entity record by id |
| `get_facts` | Get all facts for an entity (imports, calls, etc.) |
| `get_module_context` | Module + contained symbols + imports |
| `get_source` | Source text slice for an entity or file range |
| `get_change_context` | Full context for a change: entity + owner + calls + source |
| `find_tests_for` | Which test files and functions cover a given entity |

## Benchmark

**Benchmark on a 35-file Python project:** over 90% token reduction vs naive (send all files) and vs oracle (knowing exactly which file to open). Cross-file queries like call graphs hit even higher — impossible to do efficiently without an index.

> The smaller the size of the application, the less savings occur. Small applications (5-10 average Python files) will likely demonstrate negative token savings.
> Larger codebase will not likely cause the benchmark efficacy to go much higher than indicated below.

```text
factmem live token benchmark
  project=*****  snapshot=current  entities=2353  facts=25233  files=210  model=claude-haiku-4-5  max_tokens/turn=10000

Query                                                                    vanilla(all)    vanilla(oracle)    factmem in    factmem out    factmem total    MCP calls    saved/vanilla    saved/oracle
---------------------------------------------------------------------  --------------  -----------------  ------------  -------------  ---------------  -----------  ---------------  --------------
List all classes                                                              609,799            609,799        10,526            704           11,230            2              98%             98%
List all top-level functions                                                  609,799            609,799        18,310            898           19,208            2              97%             97%
What does .skills.python-fastapi.scripts.analyze_routes import?                   836                836         2,490            226            2,716            1            -225%           -225%
Call graph for market_screener.crawlers.orchestrate_all_crawlers              609,799            609,799         4,015            493            4,508            2              99%             99%
Source of class QueryRequest                                                    2,895              2,895         2,284            197            2,481            1              14%             14%
Change context for GeneratedDocument.filename                                   2,895              2,895         5,880            487            6,367            1            -120%           -120%
Resolve symbol "to_dict"                                                      150,853            150,853         5,880            778            6,658            7              96%             96%
Reconstruct application architecture                                          609,799            609,799       126,803          3,882          130,685            7              79%             79%
Largest class: RepoAgent (1330 lines)                                         609,799             18,969        33,630            817           34,447            3              94%            -82%
Find tests for analyze_fastapi_routes                                          59,543             59,543         3,699            242            3,941            2              93%             93%

TOTAL                                                                       3,266,017          2,675,187       213,517          8,724          222,241                           93%             92%

  vanilla(all)    — vanilla agent: heuristic cost sending all files (or relevant subset)
  vanilla(oracle) — vanilla agent: heuristic cost if it magically knew which file(s) to read
  factmem in      — factmem MCP agent: actual input_tokens (claude-haiku-4-5)
  factmem out     — factmem MCP agent: actual output_tokens (claude-haiku-4-5)
  factmem total   — factmem MCP agent: input + output (total billed tokens)
  MCP calls       — number of factmem tool calls made
  saved/vanilla   — token reduction vs vanilla all-files baseline
  saved/oracle    — token reduction vs vanilla oracle baseline
```

## Quick start

```bash
uv pip install -e .

# Index your repo into .factmem/ (flat layout, auto-discovered by the server)
code-knowledge-index \
  --project-id myproject \
  --snapshot-id $(git rev-parse HEAD) \
  --root-path . \
  --factmem

# Serve via MCP — auto-discovers .factmem/ from CWD, no path needed
factmem-mcp
```

The server also works with an explicit path or with legacy nested layout:

```bash
factmem-mcp --snapshot-dir ./out/project_id=myproject/snapshot_id=<sha>
```

See [USAGE.md](USAGE.md) for full CLI reference and Claude Code integration.

## Roadmap

Code structure is v0.1. The plan is to grow the fact model beyond code:

- [ ] Commit history facts (`CHANGED_BY`, `BROKE_AT`, `FIXED_IN`)
- [ ] Deletion and rename tracking
- [ ] Bug and issue linkage
- [ ] PR authorship and review facts
- [ ] Cross-snapshot diff (what changed between snapshots)
- [ ] Java and Go parsers

The schema is designed to be language- and domain-agnostic from the start. New fact types slot in without breaking existing consumers.

## Contributing

Contributions welcome. The codebase is intentionally small — pipeline, schema, MCP server, that's it.

Good starting points:
- Add a parser for Java or Go (`factmem/pipeline/parse_*.py`, follow `parse_python.py`)
- Add a new predicate and emit it from the Python parser
- Improve MCP tool responses
- Add snapshot diff support

Open an issue before starting anything large so we can align on approach.

