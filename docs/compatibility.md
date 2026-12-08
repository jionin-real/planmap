# Compatibility and what has been checked

## Continuous integration

CI (GitHub Actions: `ubuntu-latest`, `windows-latest`, `macos-latest`, each with Python 3.10 and 3.14, and `ubuntu-latest` also with 3.12 and 3.13) runs the tests, the token measurement, an installation of the package with `pip` into a fresh virtual environment, and the installed program: `init`, `add`, `next`, `validate`, `mcp` (`initialize` and `tools/list`). It also installs the package with `uv tool install .` (uv from `pip`, temporary uv directories) and runs `planmap --version`, `planmap doctor` outside a project (exit code 1) and `planmap init` with `planmap doctor` in a new project (exit code 0), in bash on every OS. On a push it also installs from the public repository address at the pushed commit, on every OS. On Windows it runs the commands listed in the README section "Platforms" in PowerShell 7, `cmd` and Windows PowerShell 5.1.

Not verified in CI: other OS versions; Python 3.11, and Python 3.12 and 3.13 outside Linux; connecting real clients on Windows and macOS. The Windows notes of the README that are not commands follow from the code and its tests; they were not tried by hand on Windows.

## MCP protocol

The server works over stdio and understands both protocol eras in one process:

- versions 2024-11-05, 2025-03-26, 2025-06-18 and 2025-11-25, with the `initialize` handshake;
- revision 2026-07-28, without a handshake: `server/discover`, `tools/list`, `tools/call`, `subscriptions/listen`. A subscription is acknowledged empty: the server does not report changes. For an unknown version in a request it answers with error `-32022` and the list of supported versions.

The request itself picks the era: if `params._meta` carries the fields of protocol 2026-07-28, it is served by that revision and does not depend on earlier requests. The isolation rules are the same in both. The acting name is taken from `PLANMAP_ACTOR`; without it, from the client information (in the new revision, from the request itself) plus 4 random characters, the same for the whole process.

## What has been verified

Everything below was checked on Linux with Claude Code 2.1.330 and codex-cli 0.160.0. Other client versions, and clients on Windows and macOS, were not checked.

How the clients start the server (measured with a temporary wrapper in temporary projects, with a temporary home directory and settings folders, with no requests to a model):

| | Claude Code | Codex |
|---|---|---|
| protocol version | 2026-07-28, starts with `server/discover` | `initialize` with 2025-06-18 |
| server working directory | the folder the client was started in, including a subfolder of the project | the folder the client was started in, including a subfolder of the project; with `codex exec -C`, the given folder |
| `HOME` | set | set |
| `USERPROFILE` | not set | not set |
| `CLAUDE_PROJECT_DIR` | set, equal to the start folder (from a subfolder, the subfolder, not the repository root) | not set, an inherited value is not passed on |
| tool list | all six | all six |

The working directory is enough, so planmap does not read the client's variables.

Also checked:

- `claude mcp add` and `remove` run; a `--scope project` connection is listed as pending until approved, a `--scope local` one passes the connection check; neither is visible in the server list of another folder;
- Codex shows a server from `.codex/config.toml` only in a trusted project and does not show it in another folder; in a trusted project it starts this server from the root and from a subfolder; `codex mcp remove` removes a user-level connection.

In a conversation with a model (two short non-interactive requests per client, temporary projects with invented data, the server connected with command-line options: `claude -p --mcp-config … --strict-mcp-config --setting-sources ""` without built-in tools, Haiku model; `codex exec --ignore-user-config -c mcp_servers.planmap…` with planmap calls allowed in advance):

| | Claude Code | Codex |
|---|---|---|
| all six tools are visible from a project subfolder | yes | yes |
| `next`, `add`, `update`, `search` work | yes | yes |
| `get` with an id from a neighbouring project | "not found", the neighbouring project is unchanged | "not found", the neighbouring project is unchanged |
| from a repository without `.planmap/` | no tools | no tools |
| name in a task claim | `claude-code#…` | `codex-mcp-client#…` |

Not verified in a live client: interactive mode, approval of `.mcp.json`, a conversation with a connection made through `.mcp.json` or `.codex/config.toml` (rather than command-line options), and an `overview` call in a conversation. The journal tools (`get` with `history`, `overview` with `section=changes` or `section=progress`) were added later and are covered by the test suite only; no client was tried with them.

## Token use

The goal is for the default answers to cost clearly less than reading the whole plan as text, while still giving the data needed to avoid forgetting what already exists and to design new work. There is no fixed token cap.

Real measurement (Claude Code 2.1.330, invented data), made before `overview` got its fuller default answer:

| What | Tokens |
|---|---|
| descriptions of the six tools | 1903 |
| `next` (default) | 499 |
| `search` (default) | 406 |
| `overview` (abridged, as it was then) | 754 |

`python3 tools/measure.py` builds a project of 500 invented tasks and estimates the same answers by the number of characters, in a typical (Latin 4 characters per token, Cyrillic 2.2) and a pessimistic (3 and 1.2) variant. With the current default answers, the descriptions plus `next`, `search` and `overview` come to 3784 tokens (typical) or 5884 (pessimistic), about 3% of the plan text (111212 tokens typical, 190074 pessimistic; 500 tasks and 30 decisions). The check fails (exit code 1) if the pessimistic ratio goes above 20%.

These are estimates by characters, not a count by the Claude tokenizer. The real measurement shows the estimate undercounts the tool descriptions by about 1.3–1.7 times, so treat the numbers as an order of magnitude. Answers are longer with `limit=50`.
