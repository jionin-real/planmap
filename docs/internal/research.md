# Research

Snapshot as of 2026-12-06. Studied from documentation and partly from source code; third-party tools were not installed or run.

## Existing tools (stage 0)

| Project | License, stars | In short |
|---|---|---|
| [Backlog.md](https://github.com/MrLesk/Backlog.md) | MIT, ~7.6k | a file per task, dependencies, refusal on cycles, readiness, decisions; 24 MCP tools; no ROI, checks, import, or custom ids like `JS-LIBS` |
| [beads](https://github.com/gastownhall/beads) | MIT, ~29k | storage in a Dolt database, not in files; 18 MCP tools |
| [taskmd](https://github.com/driangle/taskmd) | MIT, 79 | a file per task, 9 tools; statuses are fixed; no ROI or checks |
| [beans](https://github.com/hmans/beans) | Apache-2.0, ~970 | pre-1.0, no MCP found |
| [veggiemonk/backlog](https://github.com/veggiemonk/backlog) | Apache-2.0, 8 | archived |
| [Task Master](https://github.com/eyaltoledano/claude-task-master) | MIT + Commons Clause | requires an LLM |

Estimate of tool descriptions from reconstructed sources (not a measurement): Backlog.md 5500–6500 tokens, the four main tools 3200–3600; beads-mcp roughly 3500–5000.

Taken from existing tools: computed readiness, refusal on cycles, compact answers.

## MCP and clients

- The [2026-07-28](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/changelog.mdx) revision removed the `initialize` handshake; a server must implement `server/discover`. A client that supports both eras falls back to `initialize`; a client of the new era only does not work with an old server ([versioning](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)). Roots are declared deprecated.
- [Claude Code](https://code.claude.com/docs/en/mcp) passes `CLAUDE_PROJECT_DIR` to a stdio server; the server's working directory is not described in the sections read. [`AGENTS.md`](https://code.claude.com/docs/en/memory) is read on its own only if there is no `CLAUDE.md`; the `@AGENTS.md` import is supported.
- [Codex](https://learn.chatgpt.com/docs/extend/mcp?surface=cli): there is a `cwd` setting; the default value was not found in the pages read. Only the syntax of `codex mcp add` and `remove` was checked locally (0.160.0).

### Client measurement (P-06)

Linux, 2026-12-06. Measured by the implementer with a temporary wrapper in temporary projects.

| | Claude Code 2.1.330 | codex-cli 0.160.0 |
|---|---|---|
| protocol | 2026-07-28, starts with `server/discover` | `initialize`, 2025-06-18 |
| server working directory | the launch directory, including a subfolder of the project | the launch directory; with `codex exec -C`, the one given |
| `CLAUDE_PROJECT_DIR` | equal to the launch directory, not the repository root | not set |
| `HOME` / `USERPROFILE` | set / not set | set / not set |

The architect repeated only the Claude Code run (protocol, working directory, number of tools inside and outside a project). Details and the dialogues with the model are in the README.

## The name planmap

Queries on 2026-12-06; only the name was sent out.

- PyPI: `planmap` and `plan-map` are not registered (HTTP 404). That does not guarantee that PyPI will allow the name on publication.
- GitHub: the account `planmap` is taken; there are 39 repositories with `planmap` in the name. Among the first 12 by stars there is no notable tool of the same purpose (the largest has 6 stars; there is an organization `planmap-eu` about geological maps).
- npm, domains and trademarks were not checked.
