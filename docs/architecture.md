# Architecture

## Modules

`src/planmap/`, no third-party dependencies.

| Module | Responsibility |
|---|---|
| `model.py` | Task, Decision, Check, Claim; field and actor-name validation; file mapping |
| `frontmatter.py` | the YAML subset: parse and encode |
| `store.py` | find and create the project, which folder may be one, one project per server process, format marker, read and write files and claims, lock, ids |
| `shared.py` | records that the working copies of one clone share: find the git common directory by reading files, read and write them, which of them count |
| `graph.py` | blockers, readiness (including assumed, others' claims and other working copies), cycles, ordering, due checks |
| `ops.py` | changes: add task, add decision, update; actor and claim rules; replies to a change |
| `query.py` | all text answers of the tools, paging; `overview` sections `changes` and `progress` take the journal from the caller |
| `similar.py` | similar-title detection (used by ops, query, importer) |
| `importer.py` | parse input, plan, write, reconcile, report, the whole import run |
| `sources.py` | where an imported record comes from: parse references, read the named files, check lines and commits |
| `doctor.py` | `planmap doctor`: read-only checks of the installation, the project and its two connection files |
| `connect.py` | `planmap setup`: plan the changes to the connection and rules files, show them, write them |
| `tomlread.py` | a TOML 1.0 reader, as Python 3.10 has none (used by `connect.py` and `doctor.py`) |
| `validate.py` | consistency of files and graph, its report |
| `display.py` | output safety: `safe` escapes control and bidirectional characters, `Stream` wraps stdout and stderr of the CLI |
| `journal.py` | the change journal: events from a change, append under the lock, tolerant reading, `since` |
| `osfiles.py` | what differs between systems: links and junctions, opening, replacing, locking |
| `errors.py` | error types |
| `server.py` | MCP over stdio: protocol, tool definitions, argument checks, dispatch |
| `cli.py` | arguments, one call per command, print, exit code |

## Flow

    server / cli  ->  ops (changes) or query (reads)  ->  store  ->  .planmap/
                      cli runs the six tool commands through server.call_tool,
                      so arguments, checks and answers are the same
                      ops  ->  query, only to word the reply to a change
                      graph, similar, model are shared
    cli setup  ->  connect  ->  connection and rules files in the project root, then doctor's checks
    shared  ->  <git common dir>/planmap/   (next, get, search, overview, update)

Hints in answers (paging footers, `force`, `since`) are worded once, in `query.py`: `server.call_tool(..., cli=True)`, passed only by `cli.py`, turns them into `planmap` commands; MCP words are unchanged.

`query.py` must not import `ops.py`. Tool output and CLI messages are English;
Russian words remain only as recognized input (importer, similar).

## Invariants

- No cache: every call re-reads the files.
- Every change happens under the project lock and re-reads before writing.
- Writes are atomic (temporary file, then rename or hard link); new records never overwrite.
- A file that cannot be parsed is reported and never rewritten.
- Unknown frontmatter keys survive a rewrite.
- A project with a newer or unreadable format marker is refused before anything is read or written.
- The journal is written after the record, under the same lock; a failure to write it is a warning, never an undone change. Reading it skips what it cannot use.
- A claim and its task are written together: a failure of either leaves both as before.
- A new claim replaces the old in one step; the old stays under a second name (a hard link, else a copy) until the task is written. A process killed at any point leaves the old claim or the new one, never none. A stray `.tmp` in `claims/` is ignored by readers and reported by `validate`.
- After a rename or link the folder is `fsync`ed on POSIX (`osfiles.sync_directory`); Windows has no such call.
- `import` asks git before it takes the project lock and plans again under the lock from the answers it has: no external program runs while the lock is held.
- Claims are local state: ignored by git, never part of a task file. A claim is in force only while its task is `in_progress` (`Graph`), so a claim left by a killed process on another task holds nothing.
- Readiness is decided in one place (`Graph.is_ready`): `approved`, not `assumed`, no `waits`, no foreign claim, no counting record of another working copy, no blockers, no open children, not parked by a parent. What `next` lists under `ideas` is decided beside it (`Graph.is_idea_to_decide`).
- The shared record is written after the claim and the task file, under the project lock and then the shared one; a failure to share is a warning, never an undone change.
- The cost of an answer grows with the plan, not with its depth: what a task takes from its
  parents is computed for all tasks in one pass (`Graph._index`), cycles are searched only inside
  strongly connected parts, and nothing recurses. Checked by `tests/test_growth.py`;
  `tools/scale.py` times the commands on 10 000 invented tasks (not in CI).
- Cycle model: each task has a start and an end event; children inherit the
  parent's dependencies; a parent ends after its children.

## Security

- Paths come only from validated ids. Symbolic links inside `.planmap/` are not followed.
- `import` additionally reads the files the user names (the imported one and every
  `--source`), never a path only mentioned in them. It looks commits up with the
  local `git rev-parse`: no shell, no `GIT_*` from the environment, no network, and
  git only from absolute folders of `PATH`. Wrong input is found before any write.
- Two modules write outside `.planmap/`. `shared.py` writes into `planmap/` of the
  git common directory of the project's own repository. A `.git` file is accepted only
  when that directory points back at it, so a planted file cannot aim writes elsewhere.
- `doctor` reads the project and `.mcp.json` and `.codex/config.toml` in its root,
  without following links and up to 1 MB. It starts no program, not even one named
  in those files, and reads no user-level client settings.
- Descriptions and unknown fields leave only through `get`, framed as stored data.
- Everything the CLI prints passes through `display.Stream`: control characters (including `ESC`) and bidirectional marks are shown as `\u` escapes, never sent to the terminal.
- One-line fields (title, reasons, `waits`, actors, commit, check texts) are checked on write and on read: no line breaks, no invisible or bidirectional characters; text bodies refuse controls and turn `U+2028/9` into newlines.
- The MCP server reads a request line of at most 16 MiB, answers over-deep or broken input with an error code and never exits on a bad request.
- An OS failure while reading or writing is reported as `could not write/read <path>: <reason>`, exit code 2, never a traceback.
- `connect.py` (only `planmap setup`, only with `--write`) writes `.mcp.json`,
  `.codex/config.toml`, `AGENTS.md`, `CLAUDE.md` and `.claude/CLAUDE.md` in the project
  root: shown first, no link followed, no existing line printed, and no
  second set of rules where a file the client reads already mentions planmap. No other
  command edits an agent's configuration, and user-level settings are never touched.

## Platforms and protocol (current state)

- Linux, Windows and macOS, Python 3.10 and 3.14, checked by CI
  (`.github/workflows/test.yml`). System differences live only in `osfiles.py`.
- Ids that Windows reserves for devices are refused everywhere. Files are read with
  LF or CRLF, with or without a byte order mark.
- MCP over stdio, both eras in one process: versions 2024-11-05 to 2025-11-25 with
  `initialize`, and the stateless 2026-07-28 revision (`server/discover`,
  `tools/list`, `tools/call`, `subscriptions/listen`, which is acknowledged and
  reports nothing). The request itself selects the era.
- Clients checked, on Linux only: Claude Code 2.1.330 (2026-07-28) and codex-cli
  0.160.0 (`initialize`).
- Project root: nearest `.planmap/` from the working directory up to the repository
  root, or from `planmap mcp --root`. No `PLANMAP_ROOT`: a variable set in a shell
  profile would point agents of every project at one plan. Client variables such as
  `CLAUDE_PROJECT_DIR` are not read: both checked clients start the server in the
  folder they were launched from (measurements: [research.md](internal/research.md)).

## Isolation

- The home directory (as the process environment names it, however its path is
  spelled), folders above it and
  the file system root are never a project: `init` refuses, an existing
  `.planmap/` there is ignored.
- Outside a project the server sends no instructions, lists no tools and refuses
  calls. The project is looked up on every request. Both protocol eras follow the
  same rules.
- A server process serves one project: once found, it accepts no other.
- With `--root`, the plan is served only to a process working at or below that
  project's root.
- A damaged or newer `.planmap/` still counts as a project, so a call can explain.
- Nothing is written outside `.planmap/` except the shared records of a clone's working
  copies in its git directory and, on `setup --write`, the files named above: no project
  list, cache or user settings.
- Not covered: an agent with file or shell access under the same OS user.

## Testing

`unittest` only; fixtures are invented. `tools/measure.py` builds 500 invented tasks
and estimates tokens from character counts (not a real tokenizer);
`tests/test_budget.py` enforces the pessimistic estimate, and a separate limit of 1500 for the default `overview`. The real numbers (measured once with `claude -p` on invented data) are in [vision.md](internal/vision.md).
CI runs the tests, the budget and `tools/smoke.py` (clean install and a run of the
installed program) on three systems.
