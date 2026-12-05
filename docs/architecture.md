# Architecture

## Modules

`src/planmap/`, no third-party dependencies.

| Module now | After P-02 | Responsibility |
|---|---|---|
| `model.py` | same | Task, Decision, Check; field validation; file mapping |
| `frontmatter.py` | same | the YAML subset: parse and encode |
| `store.py` | same | find the project, read and write files, lock, ids |
| `graph.py` | same | blockers, readiness, cycles, ordering, due checks |
| `ops.py` | same | changes: add task, add decision, update |
| `views.py` | `query.py` | text answers: next, search, get, overview |
| `similar.py` | same | similar-title detection (used by ops, views, importer) |
| `importer.py` | same | parse input, plan, write, reconcile, report |
| `validate.py` | same | consistency of files and graph |
| `errors.py` | same | error types |
| `mcp.py` | `server.py` | MCP over stdio |
| `cli.py` | same | command line |

Known debt for P-02: `mcp.py` formats some answers itself (`_add`, `_update`) and
`cli.py` orchestrates import and formats `validate`. CLI messages are partly Russian.

## Flow

    mcp / cli  ->  ops (changes) or views (reads)  ->  store  ->  .planmap/
                          graph, similar, model are shared

## Invariants

- No cache: every call re-reads the files.
- Every change happens under the project lock and re-reads before writing.
- Writes are atomic (temporary file, then rename or hard link); new records never overwrite.
- A file that cannot be parsed is reported and never rewritten.
- Unknown frontmatter keys survive a rewrite.
- Cycle model: each task has a start and an end event; children inherit the
  parent's dependencies; a parent ends after its children.

## Security

- Paths come only from validated ids. Symbolic links inside `.planmap/` are not followed.
- `import` additionally reads the files the user names.
- Descriptions leave only through `get`, framed as stored data.
- The tool never edits the configuration of any agent.

## Platforms and protocol (current state)

- Linux only: `store.py` uses `fcntl`, `O_NOFOLLOW` and `O_NONBLOCK`, so Windows
  fails at import. macOS is untested. Addressed by P-05.
- MCP versions 2024-11-05 to 2025-11-25 (with `initialize`). The 2026-07-28
  revision removes that handshake; clients that speak only it cannot connect. P-06.
- Project root: nearest `.planmap/` from the working directory up to the repository
  root, or `planmap mcp --root`. Planned order (P-06): `--root`, `PLANMAP_ROOT`,
  `CLAUDE_PROJECT_DIR`, working directory.

## Testing

`unittest` only; fixtures are invented. `tools/measure.py` builds 500 invented tasks
and estimates tokens from character counts (not a real tokenizer);
`tests/test_budget.py` enforces the pessimistic estimate.
