# planmap vision

An open tool for keeping development plans in any project. Its main value: an agent learns cheaply, in tokens, what is done and what to do next, and a person can conveniently see and edit it.

## Requirements

### Foundation (stage 0 and the refinements after it)

- A task is a markdown file with frontmatter in `.planmap/`. The files are the only source of truth; any cache can be deleted.
- Fields: a permanent, never reused `id`, `title`, description, `status` (`idea`, `approved`, `in_progress`, `done`, `deferred`, `rejected`), `parent`, `depends_on`, `value`, `effort` (S/M/L), `roi_reason`, `created`, `closed`, `commit`, `checks` (due date, action, expectation, status). Decision records are separate.
- Blocking of tasks is computed; cycles are forbidden.
- New ids are random (`T-7K3Q`); imported and hand-assigned ones are kept. The same name from two branches gives a git conflict or a `validate` error.
- MCP: exactly six tools: `next`, `search`, `get`, `add`, `update`, `overview`. One line per task, a limit and pagination, the body only through `get`. `add` warns about similar titles.
- The server does not call an LLM, does not use the network, and reads and writes only inside `.planmap/`. Task texts are data, not instructions.
- Import: the intermediate format described in the README, simple tables and lists; a preview without writing; everything unrecognized is listed; for a large plan, a reconciliation.
- CLI: `init`, `import`, `validate`.

### Project isolation (added 2026-12-06)

An agent that is not working in the tree of a project where planmap is connected must not know about it, or read or change its plan.

Guarantees of planmap itself (**[works; tests in CI on three OSes]**):

- connection only at project level: in another project the tools are not visible;
- a server started outside a project announces no tools and no instructions;
- the home folder, the folders above it and the disk root cannot be a project;
- over its lifetime a server does not switch from one project to another;
- a server with `--root` serves the plan only if it was started from inside that project's tree;
- there is no shared list of projects, no cache and no settings outside `.planmap/`;
- rules for agents are written only to project files, not to the client's shared settings.

What planmap does not guarantee: an agent with access to files or the command line under the same OS user can open another project's `.planmap/` or run the `planmap` command there. A hard barrier is given only by restrictions of the client itself (sandbox, permissions), a separate OS user or a container.

### Open version

| № | Requirement | Agreed refinement |
|---|---|---|
| 1 | Easy launch and connection to any project | the program is installed once through uv and connected with one command in each project |
| 2 | Not tied to an agent or an OS; through the CLI without MCP | only verified clients (Claude Code, Codex) are called officially supported; an OS, after CI on Linux, Windows, macOS |
| 3 | An agent can install it by itself from instructions | `INSTALL.md`: steps with verification, consent before each command that changes settings, removal. The tool itself does not edit other people's settings; `planmap doctor` only reads |
| 4 | Transfer of an existing project | a record refers to a source (a file and lines, or a commit), and the source's existence is checked; without a verifiable source a record is marked `assumed` and stays out of `next` until a person confirms it. Completeness of a transfer from running text is not guaranteed. Git history is not turned into a task per commit. Originals are not changed without consent |
| 5 | A new project: a plan from scratch | |
| 6 | An architect chat is the recommended mode, with a first prompt in the repository; a single chat is fully valid too | the tool does not impose roles |
| 7 | Groundwork for multi-agent work without orchestration | a claim on a task with expiry is guaranteed only within one working copy; across branches, worktrees and machines it is impossible without a coordinator. "Who did it" is a stated name, not a confirmation of identity; the detailed history is in git |
| 8 | A local UI is a separate stage after the core | the same logic and files; only `127.0.0.1`, a one-time token, a `Host` check, no external libraries; first a mock-up for approval |
| 9 | A document "how it works in the ideal case" with marks | the section below |
| 10 | A public repository | MIT license; README, `INSTALL.md`, `AGENTS.md`, `format.md`, prompts and CLI messages in English; no personal or real third-party data in the code, tests and history |

### Token use

The tool's aim: to spend fewer tokens than reading an ordinary `plan.md`, to track changes better and not to lose the context of what exists and what does not when new features are designed and old ones developed. There is no hard number (decision 33): saving must not deprive the agent of data it needs for its work.

- The measure: the default answers (`next`, `search`, `overview`) together are noticeably smaller than the full plan text; checked on 500 invented tasks as a ratio to the text of all task files.
- By default `overview` shows everything needed for design: counters, tasks in progress, upcoming checks, the main blockers, open tasks by priority, recently done, deferred, decisions; each list is limited by `limit` and can be paged.
- The real measurement (P-10, Claude Code 2.1.330, invented data, before P-19): tool descriptions 1903 tokens, `next` 499, `search` 406, `overview` in its shortened form 754. The estimate by characters understates descriptions by a factor of 1.29. The P-19 estimate for the full `overview` on 500 tasks: 1885 ordinary, 3131 pessimistic; everything together 3.0–3.3% of the plan text. The numbers are for reference.
- The comparison with a plain plan file (2026-12-07, Claude Code 2.1.330, model `sonnet`, one run per cell, six runs): a real plan of 175 tasks, whose source is one file of 443 KB, against its planmap copy. Three design questions (what is started but unfinished; what is approved but not started; which tasks concern one area). The plain-file agent had `Read`, `Grep`, `Glob`; the planmap agent had only the four read tools. Per question, input tokens in total (cache included) were 604k, 309k, 329k for the plain file and 17k, 12k, 35k for planmap; the cost was $1.09 against $0.11 for all three, turns 50 against 19, time 169 s against 28 s. Accuracy: on the area question both found all seven core tasks and each added one more; on the two status questions the answers differ and the truth is contested (see below), so no accuracy claim is made from them. One run per cell is a small sample: the cost ratio (about ten) is large enough to trust, the accuracy comparison is not.
- What the comparison showed about the data, not the tool: the transfer of this plan took the first status of a row. Rows whose status text says first "approved" and later "done" were left `approved` (three of the eight approved tasks in the copy), so `next` and `overview` over-reported open work there, and a careful reader of the plain file was right where planmap was not. The transfer prompt must say: when a status cell has several dated statuses, take the latest one (done: P-25). Repeated on the same plan by a fresh agent with the new prompt (2026-12-07, one run, `sonnet`, 6 minutes, $1.47): all three wrong statuses came out right. Of the 110 table rows both transfers cover, 99 got the same status and 11 differ; by the architect's reading of the 11 the new one is right in seven, the old one in one, three are arguable. The new transfer made 121 tasks against 175: stages inside a row and lists outside the table did not become tasks of their own, and it said so in its report. So a transfer still needs the human comparison the prompt asks for.

## How it works in the ideal case

Marks: **[works]**, **[partly]**, **[plan: ID]**, a task from [plan.md](plan.md).

### Installation

1. The user tells the agent: "install planmap following the instructions in the repository". **[works: a fresh agent followed the instructions, P-23]**
2. The agent checks uv, asks for consent and runs `uv tool install git+…@<tag>`. From a local clone on Linux this **[works]**; installing the package through `pip` on three OSes is checked in CI; through uv from the public GitHub address on Linux **[works, tags `v0.1.0` and `v0.2.0`, the update between them too]**; the same on Windows and macOS **[not checked at real clients]**.
3. It connects in the project, not at user level: Claude Code with `claude mcp add --scope project`, Codex with the project's `.codex/config.toml`. **[partly: the `INSTALL.md` instructions exist, visibility only inside the project was checked by the server list in both clients; a fresh Claude Code agent connected and got a real answer; Codex and interactive approval of `.mcp.json` were not checked]**
4. It checks the result with the `planmap doctor` command. **[works on Linux; Windows and macOS in CI]**
5. Removal: remove the server from the client, `uv tool uninstall planmap`; `.planmap/` stays. **[works, described in `INSTALL.md`, checked by a fresh agent]**

### Transferring an existing project

1. `planmap init`. **[works]**
2. The agent reads plans, TODOs, documents and git history and rewrites them into the intermediate format with sources. **[works: the format and source checking work, and the transfer prompt `prompts/transfer.md` exists]**
3. `planmap import` shows a preview and what is unrecognized, writing nothing. **[works]**
4. Reconciliation against each source file, checking of references to lines and commits, an `assumed` mark on what is unverified and confirmation by a person. **[works on invented data; on a real plan: P-09]**
5. A person reviews the assumptions, then `--write`. Originals are not changed. **[works]**

### A new project

1. `planmap init`. **[works]**
2. The user discusses ideas; the agent checks against `overview` and `search` and adds tasks as `idea`. **[works]**
3. The user approves, the agent moves them to `approved`. **[works]**
4. A ready first prompt and a description of working from scratch. **[works: `prompts/new-project.md`]**

### Daily cycle

1. "What next?" → `next`: post-deploy checks, work already started, ready tasks by ROI. **[works]**
2. `get` → claim the task → work. Status `in_progress` and a claim with expiry **[work]**.
3. `update status=done`, commit, post-deploy checks, clearing `effort` and `value`. **[works]**
4. The same actions without MCP, from the command line. **[works]**

The tools were checked with direct protocol requests. In short non-interactive dialogues of Claude Code and Codex on Linux the model used `next`, `add`, `update`, `search`, `get` (report of P-06). Interactive mode was not checked (the P-08 acceptance left it open); real token use was measured in P-10 **[done: P-10]**.

### Two chats

The architect chat discusses, sets tasks and accepts the result; implementers do one task each in their own branch. This repository is run that way. A ready architect prompt for users of the tool **[works: `prompts/architect.md`]**. All the same can be done in a single chat. **[works]**

### Several agents

- Random ids and write locking within one working copy. **[works]**
- A claim with expiry and "who did it" within one working copy. **[works]**
- Branches and worktrees: edits converge on merge, inconsistency is found by `validate`. **[works]**
- Orchestration and claims across machines are out of scope.

### Manual work

- Files can be read and edited in an editor, then `planmap validate`. **[works]**
- A local UI: viewing, adding, changing. **[plan: U-01…U-03, after v0.1.0]**
