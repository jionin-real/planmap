# Task queue

ROI = value (1–5) / size weight (S=1, M=2, L=4). Statuses: waiting, in progress, awaiting acceptance, accepted.
Only the architect chat changes this file.

## Reminders

- The authorship of all commits was rewritten to the GitHub noreply address before the first push (2026-12-06). New commits use the same one: it is set in this repository's settings. In a new clone it has to be set again.
- The GitHub repository was created on 2026-12-06 with the user's consent, private. Only the user makes it public.
- The copyright holder in `LICENSE` is "planmap contributors" (decision 38). `docs/` is written in English (P-22).
- CI runs on every push, and the repository is private (about 35 billed minutes per run). A push of documents only should carry `[skip ci]` in the message of the last commit.
- Token use is not limited by a number (decision 33): the measure is that default answers are noticeably cheaper than reading the whole plan. The data the agent needs for its work matters more than saving.

## Done before the queue was introduced

Written and checked by one chat, with no independent review.

Commit hashes in this file are after the authorship rewrite.

| ID | What | Status | Commit |
|---|---|---|---|
| E-1 | file format, storage, id, `init` | done, no review | `b26d8ca` |
| E-2 | dependencies, readiness, cycles | done, no review | `2ade6d8` |
| E-3 | MCP server, 6 tools, token estimate | done, no review | `4e21fee` |
| E-4 | import, reconciliation, `validate` | done, no review | `be9be80` |
| E-5 | README, clean install on Linux | done, no review | `16c88d1` |

## v0.1.0

| ID | Task | ROI | Depends on | Status | Commit |
|---|---|---|---|---|---|
| P-00 | project documents and chat rules | — | — | accepted | this commit |
| P-01 | clearing `effort` and `value`; ready tasks in `next` with a small `limit` | 4/S = 4 | — | accepted | `f8c1cbf`, merge `c2cf1cd` |
| P-02 | new module structure, logic outside `server` and `cli`, messages in English, a repeatable measurement | 3/M = 1.5 | P-01 | accepted | `d4f0af3`, merge `05267aa` |
| P-03 | format v1: format version, claim with expiry, author, `source` and `assumed`, `rev` | 5/M = 2.5 | P-02 | accepted | `fefb79a`, `2e1704f`, merge `532bc6f` |
| P-14 | project isolation: a server outside a project is empty, the home folder, the folders above it and the disk root are not a project | 5/S = 5 | P-03 | accepted | `1353fac`, merge `f55a19d` |
| P-04 | a CLI with the same capabilities as MCP | 4/M = 2 | P-03, P-14 | accepted | `da07a9e`, merge `ba283a9` |
| P-05 | Windows and macOS, CI on three OSes, minimum Python version | 5/M = 2.5 | P-03, repository | accepted | `57f89fd`, merge `7a28e8c` |
| P-06 | both MCP protocol versions, project detection without `PLANMAP_ROOT`, project-level connection, a check in Claude Code and Codex | 5/M = 2.5 | P-05, P-14 | accepted | `96a8761`, `b9264db`, merge `1eb685f` |
| P-07 | transferring a project: several sources, `source` checking, reconciliation and id recognition | 5/L = 1.25 | P-03 | accepted | `4187fd7`, merge `cb49fb8` |
| P-08 | `INSTALL.md`, `planmap doctor`, removal, connection hints | 4/M = 2 | P-04, P-06 | accepted | `fc81df1`, `eea3b48`, `969991d`, merge `74632f5` |
| P-09 | acceptance on the user's real plan, the data is not committed | 5/M = 2.5 | P-07, path to the plan | accepted | no code |
| P-15 | prompts for agents: architect, new project, transfer of an existing one (from the experience of P-09) | 4/M = 2 | P-07, P-09 | accepted | `230e50e`, merge `6ed2b34` |
| P-16 | input and server fixes from the P-11 review: disappearing characters, fields with a line break, MCP crashes, messages without a limit | 4/M = 2 | P-11 | accepted | `e774bd1`, merge `4e2884c` |
| P-17 | output and `doctor` fixes from the P-11 review: control sequences in the terminal, TOML parsing hang, OS errors without a traceback, the home folder | 4/M = 2 | P-11 | accepted | `b985533`, merge `96f93e3` |
| P-18 | write fixes from the P-11 review: a claim when the process is killed, a lock during git, directory `fsync`, quotes around dates; raw invisible characters in `display.py` and the tests replaced by `\u` escapes; a forbidden character in an `import` record is an error of that record with a line number | 3/M = 1.5 | P-16, P-17 | accepted | `4315782`, `cac2446`, merge `3fb51f3` |
| P-10 | a real token measurement and the `overview` limit (spends the subscription: ask) | 4/S = 4 | P-03, P-06, P-18 | accepted | `1c89aee`, merge `0fc5127` |
| P-11 | independent review: data loss and security | 4/M = 2 | P-07 | accepted | no code |
| P-19 | before v0.1.0: tolerate `EINVAL` and `ENOTSUP` from directory `fsync`; remove `v?/?` in `next`, `search`, `overview`; `overview` by default again with lists and with the new P-10 lines; the measurement and test relative to the plan text instead of the 3000 limit | 4/S = 4 | P-18, P-10 | accepted | `a966c41`, merge `1c2de64` |
| P-20 | change journal: `.planmap/journal/`, `get history`, `overview section=changes since=` | 5/M = 2.5 | P-19 | accepted | `a3a26d1`, merge `2e97c6a` |
| P-21 | progress: `overview section=progress` (by group, weighted by effort, over 4 weeks, stuck tasks, checks) | 4/M = 2 | P-20 | accepted | `6fe825f`, merge `0a63284` |
| P-12 | English README, `LICENSE` (MIT), history cleanup | 4/S = 4 | P-08, P-15, P-16, P-17, P-18, P-10, P-19, P-20, P-21 | accepted | `182c596`, merge `41035a6` |
| P-22 | translating `docs/` into English (plan, decisions, vision, research, architecture), links between documents | 3/M = 1.5 | P-12 | accepted | `6619420`, merge `c1d374b` |
| P-13 | v0.1.0: CI on three OSes, a clean install by a fresh agent following `INSTALL.md` | 5/S = 5 | everything above, P-22 | waiting | |

## After v0.1.0

| ID | Task | ROI | Depends on | Status | Commit |
|---|---|---|---|---|---|
| U-01 | a mock-up of the local UI for approval | 3/S = 3 | P-13 | waiting | |
| U-02 | a local server and viewing | 3/M = 1.5 | U-01 | waiting | |
| U-03 | adding and editing | 4/M = 2 | U-02 | waiting | |

## Remarks waiting for their task

| Remark | From | To |
|---|---|---|
| hints in CLI answers are written for MCP (`force=true`, `next section=…`); the mapping to keys is only in the README | P-04 report | after v0.1.0 |
| on Windows, reparse points inside `.planmap/` are rejected: a plan in a cloud-synced folder may not be readable | P-05 report | P-08 |
| installation through uv on Windows and macOS and the PowerShell commands from the README have not been checked | P-05 report | P-13 |
| after `init` or the appearance of a nested `.planmap`, the client may need a restart: describe it | P-14 report | P-08 (`INSTALL.md`) |
| in a live client, interactive mode, approval of `.mcp.json` and the dialogue with a connection through `.mcp.json` or `.codex/config.toml` have not been checked | P-06 report | P-08 |
| on transfer, references to files outside the project are not preserved: describe that sources are copied into the project | P-07 report | P-08 |
| the translator wrote titles "CODE: …" and `next` repeated the id; hashes of other repositories must not be put in `source`; a decision without a date goes by `git blame`; conditional checks ("after deploy") do not fit in `check`, the due date is set when the task is closed; references by a shared word do not go in `source`; a large plan is translated by a script, not by hand | P-09 report | P-15 |
| checks are tied to an event ("after deploy"), but `check` requires a date: a possible extension of the format | P-09 report | after v0.1.0 |
| id, title, reconciliation: titles starting with `(mine)`, `@…`, `assumed` are indistinguishable from the marks in `next` and `search` (R-22) | P-11 review | after v0.1.0 |
| `update` without `rev` overwrites someone else's edit of the same field without a warning; say so in the description or warn (R-6) | P-11 review | after v0.1.0 |
| a process killed after a claim is replaced leaves the new claim on the old task; `model._REFUSED_LINE` is used from `importer.py` | P-18 acceptance | after v0.1.0 |
| journal events do not contain `created`, `created_by`, `closed_by` (the actor is in `by`); journal warnings are printed in `get history` and `overview section=changes` | P-20 report | as is |
| the task body is not checked on reading (by design); the field name in a refusal message is given only for `call_tool` | P-16 acceptance | after v0.1.0 |
| `commit:` is checked against the nearest enclosing repository, including someone else's (of dotfiles); the message is misleading (R-8) | P-11 review | after v0.1.0 |
| `validate` is quadratic on a chain of 5000 dependent tasks (15 s), `overview` at nesting 5000 takes 17 s; unnoticeable on hundreds of tasks (R-19) | P-11 review | after v0.1.0 |
| `--id-pattern` with a catastrophic expression hangs `import` (R-20); the expression is set by the user | P-11 review | after v0.1.0 |
| Windows and macOS, network file systems, power loss and a real client were not checked by the independent review | P-11 review | P-13 |
| a path with a comma cannot be written in `source` of the intermediate format; `sources.py` uses the private `store._same` | P-07 and P-11 reports | after v0.1.0 |
| the author name in all 74 commits matches the OS user name (a nickname like `jionin`), the address is noreply; whether to publish such a name is the user's decision | P-12 acceptance | before publication (user) |
| merging branches with ids that differ only in case has not been checked on macOS and Windows | P-05 report, P-11 review | P-13 |

## Acceptances

- P-01, 2026-12-06: the diff is in the allowed files; 83 tests; the new tests give 8 failures on the old code; an independent enumeration of 640 combinations of `next` with no violations; 1088 answers with default `limit`, `section` and `offset` matched the earlier ones; the worst case of the measurement was 2914. Not checked: a real client, Windows, macOS.

- P-02, 2026-12-06: 84 tests; in the old tests only imports and translated strings changed; a session of 2548 lines of MCP answers and 195 written files matched the earlier one; `initialize` and `tools/list` over stdio matched byte for byte; 21 CLI runs gave the same exit codes and files; two measurements are identical; installation into temporary directories and connection to Claude Code passed. Not checked: a real dialogue with a model, Windows, macOS.

- P-03, 2026-12-06: the first submission (`fefb79a`) was returned: the measurement did not show the maximum (2905 instead of 2970), and when writing a claim failed the task was changed anyway. After `2e1704f`: 128 tests on Python 3.14, 3.13, 3.12, 3.10 (on the last three one is skipped without PyYAML); measurement 2589, worst case 2970, two runs identical; independently checked: a project of the earlier version, an unknown `format`, two server processes (60 simultaneous claims), expiry and corruption of claims, symbolic links, write failures, client names; installation into temporary directories, a claim by the installed server, connection to Claude Code. Not checked: a dialogue with a model, a real tokenizer, Windows, macOS.

- P-14, 2026-12-06: the diff is in the allowed files; 147 tests on Python 3.14, 3.13, 3.12, 3.10 (on the last three one is skipped); the measurement output matched `master` (2589 and 2970); independently checked: refusal of `init` in the home folder and above it, including through links, ignoring someone else's `.planmap`, an empty server outside a project, byte-for-byte matching of answers inside a project, neighbouring and nested projects, `--root` from outside, links between projects, `init` without a restart; installation into temporary directories, Claude Code sees the server only in its own project. Not checked: approval of `.mcp.json`, a launch from Codex, a dialogue with a model, Windows, macOS.

- P-04, 2026-12-06: the diff is in the allowed files; 167 tests on Python 3.14, 3.13, 3.12, 3.10 (on the last three one is skipped); the measurement matched `master`; independently: 160 calls through the CLI and MCP matched in text, exit codes and files, MCP answers matched the earlier `master`, refusals do not change files, someone else's claim, similar titles, stdin under cp1252, outside a project and in the home folder, a task folder without write permission. Not checked: Windows, macOS, the agent working from the rules block.

- P-05, 2026-12-06: the diff is in the allowed files; CI run 47575765953 is green in six combinations, by the log 186 tests in each and measurement 2589/2970, the tests of the lock, reading during a write, junctions, the home folder in a different case and device names passed where applicable; on Linux 186 tests on Python 3.14, 3.13, 3.12, 3.10; the earlier independent checks (CLI against MCP, MCP answers against the earlier `master`, isolation, claims, write failures) were repeated on the branch. Not checked: real clients on Windows and macOS, installation there through uv, cloud and network folders.

- P-06, 2026-12-06: the diff is in the allowed files; 197 tests on Python 3.14, 3.13, 3.12, 3.10; the measurement matched `master`; CI run 47578199697 is green in six combinations; the implementation was checked against the requirements of the 2026-07-28 revision for stdio; independently: the branch's `initialize` answers matched the earlier `master`, our own set of requests of the new revision, isolation in it, someone else's claim between client names; Claude Code 2.1.330 (`claude mcp list`, temporary settings) from a subfolder of the project got the instructions and six tools, from a repository without `.planmap/` none. The architect did not repeat the dialogues with the model from the report. Not checked: interactive mode, approval of `.mcp.json`, clients on Windows and macOS.

- P-07, 2026-12-06: the diff is in the allowed files; 225 tests on Python 3.14, 3.13, 3.12, 3.10; the measurement matched `master`; CI run 47580561171 is green in six combinations; independently on invented data: a transfer from two files with a commit, `assumed` and confirmation, reading of the files by a project of the earlier version, by the log of opened files: a path mentioned in the text is not opened and only `git rev-parse` is run, other people's `GIT_*`, repository settings and programs have no effect, an incomplete clone does not reach out to the source (ordinary git does), input errors write nothing, 500 tasks with 500 commits. Not checked: a real plan, translation by a model, Windows and macOS outside CI.

- P-09, 2026-12-06: a working copy of the real project outside both repositories (the originals were not changed: the plan files match the copy, the planmap repository is clean). Transfer: about 175 tasks and 12 decisions from two files, `validate` with no errors and no warnings, no `assumed`, the reconciliation explained by category. Independently checked by numbers only: `validate` on the copy, the number of tasks and decisions, each of the 121 saved commits appears in the quoted lines of its task, no ranges past the end of the file, the token measurement on the copy 2076 and 1909 with three `search` requests (the implementer's report: maximum 2336), `overview` about 1600 (the 1500 limit waits for P-10). There was no line-by-line comparison of the translation with the originals; checking 10 tasks by eye remains with the user; `source` confirms that a line exists, not that the retelling is faithful. Found and fixed in the translation: hashes of a neighbouring line, bindings by a shared word, titles repeating the code. Not checked: a real client, Windows, macOS.

- P-15, 2026-12-06: only `prompts/`, three files of 57, 75 and 104 lines; every command-line key from the texts exists (checked against `--help` on the P-08 branch), CI run 47614330103 is green; there is no real data and no unconfirmed statements; the example of the intermediate format was run through `import` on invented data by the implementer. No model was run on these prompts. The implementer switched the main checkout to the task branch by mistake and immediately returned to `master`: by the reflog nothing was changed.
- P-08, 2026-12-06: the first submission was returned: the `doctor` test on the log of opened files failed on Python 3.13 and 3.10 from uv (allowed paths without resolving links, `/dev/urandom`), green in CI. After `969991d`: 241 tests on Python 3.14, 3.13, 3.12, 3.10, CI run 47615532980 is green in six combinations, measurement 2970. Independently: about 50 `doctor` scenarios (outside a project and in the home folder without other people's names, connection files of all kinds in JSON and TOML, corrupted data, links, FIFO, someone else's `--root`; a program from a file is not run), `initialize` and `tools/list` matched `master` byte for byte. Not checked: installation by repository address and tag (placeholders for P-13), interactive mode of the clients, Windows and macOS outside CI.

- P-11, 2026-12-06: an independent review by an implementer who did not write the code: no critical findings, 6 important (R-1, R-9, R-10, R-11, R-12, R-14), 17 minor. The architect reproduced R-1, R-9, R-10, R-11, R-12, R-14, R-15 and R-16 on `master`, all confirmed (silent loss of the characters `U+2003`, `U+200B`, `U+3000`, `U+200C`, `U+00AD`; a forged task line in `search` from a title with a line break while `validate` reports no errors; `ESC` in `import` reports; two MCP crashes; TOML parsing in `doctor` taking seven seconds on three thousand spaces). Checked and holding: 30 parallel writes, 40 killed processes, unusual files, isolation, git run only with a verified hash. The fixes are split among P-16, P-17, P-18.
- P-16, 2026-12-06: the diff is in the allowed files; CI run 47618775972 is green; reproduced on `master` before and after: loss of `U+2003`, `U+200B`, `U+3000` in titles (now a space or a refusal with the character number), a title with a line break (refused on write, reading a file with such a line is marked a `validate` error), two MCP crashes (nesting that is too deep and a request string over 16 MiB, both now give an answer with a code, the process stays alive), a wrong `cursor` and tool name (`-32602`), a request identifier that is a dictionary or a list (`-32600`), an OS error on write with a message instead of a traceback; `extra` fields are printed in the data frame. The task body is by design not normalized, except `U+2028/9`. Checked: the merge with P-17 has no conflicts.
- P-17, 2026-12-06: the diff is in the allowed files; CI runs 47618775972 and 47618792306 are green; `ESC`, CSI, OSC and bidirectional characters in the reports of `import`, `get`, `search` and in error messages do not reach the terminal (`display.Stream` on stdout and stderr); TOML parsing in `doctor` is linear (3000 spaces take a fraction of a second against seven); `RecursionError` in `.mcp.json` is caught; an OS failure when writing in `import` gives the summary "written / not written" and exit code 1; the home folder is also taken from the account database on POSIX. Findings of the acceptance (in P-18): in `display.py` and the tests invisible characters are written raw rather than as `\u`; a forbidden character in the title of a list item or a table cell aborts the whole `import` with a message without a line number.
- P-16 and P-17 together, 2026-12-06: the branches were merged one after the other, `README.md` merged without a conflict; 279 tests on Python 3.14, 3.13, 3.12, 3.10 (five skips), measurement 2970, `validate` on the copy of the real plan (175 tasks, 12 decisions) with no errors and no warnings. Not checked: Windows and macOS outside CI (the CI matrix has no 3.12 and 3.13), a real client.
- P-18, 2026-12-06: the first submission (`4315782`) was called green in the report by the tail of the output, while run 47620918612 was red on both Windows jobs (the `fsync` test opened a directory with `WINDOWS` patched); after `cac2446` run 47621277799 is green in six combinations (checked by jobs, not by the report). 300 tests on Python 3.14, 3.13, 3.12, 3.10, measurement 2970. Independently: a process killed at each of the seven calls to `replace`, `link`, `fsync` while updating a claim — there is always either the old or the new claim (never none), `get` and `validate` work, the `.tmp` files remain and `validate` warns; 26 values (dates, `1_000`, `0x10`, `0o7`, `0b1`, `1:30`, `.inf`, `.nan`, `2026-1-2` and others) are read by PyYAML and by our parser as the original strings; `import` with three forbidden characters in a list and a table gives three errors with line numbers, without `--skip-invalid` writes nothing, with it writes the rest. Not checked: Windows and macOS outside CI, power failures.
- P-10, 2026-12-06: the diff is only in `query.py`, `tools/measure.py` and the tests; CI 47622920149 is green in six jobs (checked by jobs); 302 tests on Python 3.14, 3.13, 3.12, 3.10; measurement 2589, worst case 2970, `overview` 870 on the sample and 1075 in the worst case against a limit of 1500. The real measurement was done by the implementer through `claude -p` over 15 runs (report: descriptions 1903, `next` 499, `search` 406, `overview` 754 tokens; spread 0–5; baseline subtracted; the architect did not repeat the runs, only read the list and checked that the numbers agree with the estimates). Independently on the copy of the real plan: `overview` 882 characters, the sections `open`, `done`, `decisions` 700–1000 each. Found: the "in progress" block in `next` still prints `v?/?`, and the description of the `overview` tool is out of date (both in P-19). Not checked: a real dialogue with a model on the new `overview`, Windows and macOS outside CI.
- P-19, 2026-12-06: CI 47624760576 is green in six jobs; 308 tests on Python 3.14, 3.13, 3.12, 3.10; measurement: descriptions 1492, `next` 605, `search` 513, `overview` 3131 (pessimistic), together 3.0% of the plan text on 500 tasks (threshold 20%, lower is fine). Independently on the copy of the real plan: `overview` 3603 characters, six lists, no duplicates, `v?` nowhere, `search status=in_progress` works, `validate` with no errors. Rejected tasks go as a list (the implementer's decision, accepted). Not checked: a real dialogue on the new `overview`, Windows and macOS outside CI.
- P-20, 2026-12-06: CI 47626658693 is green in six jobs; 337 tests on Python 3.14, 3.13, 3.12, 3.10; measurement: descriptions grew by 222 characters (+56 tokens typical, +74 pessimistic), ratio to the plan text 3.1%. Independently: a scenario of 20 calls (`init`, `add`, `update`, `next`, `search`, `get`, `overview`, `validate`, refusals) matched on master and on the branch, except for temporary paths and the claim expiry; the journal has the expected events (including `closed`, `checks`, `body`), `get --history` shows the last three, `overview --section changes --since` is correct and gives `next:`; a broken half line: the next record starts on a new line, `validate` warns; conflict markers are skipped; a journal that is a link and a folder that is a link are neither read nor written, a task change is saved with a warning. Not checked: Windows and macOS outside CI, a real client.
- P-21, 2026-12-06: CI 47636316116 is green in six jobs; 356 tests on Python 3.14, 3.13, 3.12, 3.10; descriptions grew by 21 characters, ratio to the plan text 3.1%; the `progress` answer on 500 tasks is 27 lines, 1956 characters. Independently: a project of nine invented tasks with three groups, one rejected and one deferred, closed 10 and 27 days ago — all numbers matched a manual calculation (2/7 by count, 3/14 by weight, three without `effort`, group order by remaining weight, windows 7–13 and 21–27 days, averages 0.5 and 0.75 per week). Byte-for-byte match of the earlier answers on 30 calls is by the implementer's report and the tests. Parent tasks enter the common denominator but not their own group (as specified). In the data of `tools/measure.py` all closed tasks have no date, so the speed there is zero. Not checked: Windows and macOS outside CI, a real client.
- P-12, 2026-12-06: CI 47638354073 is green in six jobs; 360 tests on Python 3.14, 3.13, 3.12, 3.10; `uv build`: `LICENSE` in the sdist and in the wheel, `License-Expression: MIT`. The README is in English, the only Cyrillic is the line with the table column names accepted by import (`tests/test_docs.py`); independently: all commands and keys from the README examples exist in `--help` (exceptions: `--scope` of `claude mcp add`, `git pull`); the rules block in the README and INSTALL.md match (a test); the history check by the implementer and by me (counters without values): the mail address and the home directory of this machine, the host name, tokens and keys — 0 matches in all commits of all branches and in the tree; the only match is the author name (a nickname), see the remark. Not checked: Windows and macOS outside CI, a real client, the quality of the English beyond meaning.
- P-22, 2026-12-06: CI 47641130399 green in all six jobs; 361 tests on Python 3.14, 3.13, 3.12, 3.10. Independently against master: the number of table rows and the pipes per row are the same in all four translated files (60/41/12/14 rows), the sets of `P-/U-/E-/R-` ids, hashes and six-digit numbers are the same, headings and line counts are the same; the only difference is `P-15` and the number 15 in `vision.md`, where the done marks were replaced. Read by the architect: the replaced marks in `vision.md`, decisions 13 and 39, the "CODE: …" remark. `architecture.md` and `format.md` already had no Cyrillic. Not checked: the quality of the English beyond meaning.

## Parallelism

- P-01 → P-02 → P-03 → P-14 went one after another: shared files.
- In parallel after P-14: P-04 with P-05; P-07 with P-04, P-05, P-06. After that everything is sequential up to P-22. Next: P-13 (release preparation), then the fresh-agent installation check, then the tag.

## Out of scope for v0.1.0

UI, orchestration of agents, claims across branches and machines, publishing to PyPI, guarantees for unverified clients.
