# File format

The import format is described in README.md.

## Layout

    .planmap/
      .gitignore          lock, temporary files and claims
      format              version of this format
      tasks/<id>.md       one task per file
      decisions/<id>.md   one decision per file
      claims/<id>         who works on a task; local, ignored by git
      journal/YYYY-MM.log change journal, one file per month (UTC), committed with the plan
      .lock               writer lock; ignored by git

## Format marker

`.planmap/format` holds `1` and a newline. `planmap init` writes it; a missing file
means 1 and reading never creates it. A higher number, anything that is not a
positive number, or a symbolic link: every CLI command and MCP tool refuses (a
higher number asks to upgrade planmap) and nothing is written. The MCP handshake
and the tool list still answer. The check is repeated under the writer lock.

## Ids

`[A-Za-z0-9_.-]`, 1 to 64 characters, starting with a letter or digit and ending
with a letter, digit or `_` (Windows drops a trailing dot), no `..`.
A name Windows reserves for a device is refused on every system: `CON`, `PRN`,
`AUX`, `NUL`, `COM0` to `COM9`, `LPT0` to `LPT9`, ignoring case, also with an
extension (`nul.txt`): the part before the first dot decides. A file with such a
name is reported and not opened.
Unique across tasks and decisions ignoring case, equal to the file name, never
changed or reused. Generated ids are `T-XXXX` / `D-XXXX` from
`0123456789ABCDEFGHJKMNPQRSTVWXYZ`, with at least one letter.

## Task

    ---
    id: T-7K3Q
    title: Lazy loading of chart libraries
    status: approved
    parent: JS-LIBS
    depends_on: [T-104, T-2M9P]
    value: 4
    effort: S
    roi_reason: Faster first screen for everyone
    created: 2026-12-06
    created_by: claude-code#7Q2F
    closed:
    commit:
    basis: assumed
    source:
      - docs/old-plan.md:12-18
      - commit:1a2b3c4d
    checks:
      - due: 2026-12-20
        do: Open the home page on a slow network
        expect: First screen under 2 s
        status: pending
        place: phone
    ---
    Free-form markdown description.

    <!-- planmap:log -->

    ## 2026-12-22T08:24:38Z claude-code#7Q2F

    A report on the work.

| Key | Required | Value |
|---|---|---|
| `id`, `title` | yes | single line |
| `status` | yes | `idea`, `approved`, `in_progress`, `done`, `deferred`, `rejected` |
| `parent` | no | task id |
| `depends_on` | no | list of task ids |
| `value` | no | 1 to 5 |
| `effort` | no | `S`, `M`, `L` |
| `roi_reason`, `commit` | no | single line |
| `waits` | no | single line: an event or a decision the task waits for; written only when not empty |
| `place` | no | one label, up to 40 characters: where the task is done; compared ignoring case |
| `origin` | no | `user` or `agent`: who proposed the task |
| `created`, `closed` | no | `YYYY-MM-DD` |
| `created_by`, `closed_by` | no | actor name, single printable line, self-declared |
| `basis` | no | `assumed` |
| `source` | no | list of `path:line`, `path:first-last` or `commit:<hash>` |
| `checks` | no | `due`, `do` required; `expect`; `status`: `pending`, `passed`, `failed`; `place`: where it is made, else the place of the task |

`created_by`, `closed_by`, `basis`, `source`, `origin` and `place` are written only when not empty, so
older files gain no keys until one of these gets a value. There is no `updated_by`:
it would turn concurrent edits of different fields into merge conflicts; git history
says who changed what.

`closed_by` appears and is cleared together with `closed`: it is set when `closed`
is set and kept while the task moves between `done` and `rejected`. `import` sets
`created_by` from `PLANMAP_ACTOR` and leaves `closed_by` empty.

`source`: the path is relative and has no `..` part; line numbers start at 1 and
`first` <= `last`; a hash is 4 to 64 hexadecimal digits. Reading a task file
checks only the form; `import` also checks that the target exists and stores only
the references that passed (rules in README.md). planmap writes `source` as a
block list; an inline list is read too. The import format uses the same notation,
plus bare line numbers when exactly one `--source` is named. On a `source:` line of
the import format, items are separated by commas; an item in double quotes is taken
whole, so a path may hold a comma: `source: "docs/a,b.md:3", other.py:4`. An unclosed
quote, or text after the closing quote that is not a comma, is an error of that record.
`commit:<hash>` is looked up in the repository whose top level is found from the
project root. If that top level is the home directory or a folder above it, the
commit is "not checked"; a missing commit is reported with the repository's path.

A task with `waits` is never ready. It is listed apart, under `waiting`, in `next` and
`overview`, `done` tasks included, `deferred` and `rejected` ones not; one that is `in_progress` is
not repeated under `in progress`. Only `waits=""`
clears it; no date and no change of status does, with one exception: `review`, in any case of
letters, is a reserved word for "handed over for review". Setting it releases the caller's own
claim (an explicit `claim` goes first), and a change to `done` or `rejected` clears it. Its children and the tasks that
depend on it are not affected by the field. A check still requires a date. The format
stays version 1: planmap 0.1.0 reads such a file and keeps the line, but ignores it
and may show the task as ready.

An `assumed` task is left out of the ready list and marked in `search`, `get` and
`overview`. `update confirm=true` removes `basis` and keeps `source`; on a task
without the mark it is refused. Dependencies and cycles treat it like any other.
No tool argument sets `basis` or `source`. `import` sets `basis: assumed` on a task
from the intermediate format unless it names at least one source and every one is
verified.

### Work log

Reports are kept apart from the description. The first line that is exactly `<!-- planmap:log -->`
(spaces after it are ignored) ends the description; entries follow, oldest first. An entry
starts with a line `## <UTC time to the second> <actor>`, the actor left out if there is none, and
an empty line. A line of the text that looks like such a heading is written with `\` in front.

- `update log=…` adds an entry of up to 4000 characters. `append` and `description` never touch
  the log, and a text with the marker line is refused in all three, and by `import`.
- Nothing is lost in a log changed by hand: text before the first heading is an entry of its own, an
  entry with a damaged heading is the end of the one above, a second marker line is passed over.
- `get` shows up to 3 entries, newest first, and up to 8000 characters of them; `log_offset` goes on.
- The log counts for `rev`. planmap 0.4.2 and older take the whole for the description: they keep
  it, their `append` adds to the last entry, and replacing the description there removes the log.

## Decision

Keys `id`, `title` (what was decided), `date`; optional `source` in the same form
as a task's, written only when not empty; the body says why. A `source` of another
form makes the file unreadable. Decisions have no `basis`.

`replaces` and `amends`, written only when not empty, are inline lists of ids of decisions that this one
takes the place of or changes in part. They are set by `add` only, and one id is not in both. The older
decision is not changed: `get` and the lists find the links from the newer one. `validate` warns
about an id that is missing, a task, or the decision itself.

## Journal

`journal/YYYY-MM.log` (month of the event in UTC) is created by the first change. One line is one JSON
object, UTF-8, at most 4096 bytes, no control or bidirectional characters:

    {"t":"2026-12-06T10:00:00.123456Z","by":"agent-a","kind":"task","id":"T-1","op":"update",
     "changes":{"status":["approved","in_progress"],"depends_on":[null,"+T-4"]},"body":true}

- `t`: time in UTC with microseconds. `by`: the actor, or `null`. `kind`: `task` or `decision`.
  `op`: `add`, `update` or `import` (one line per imported record).
- `changes`: field to `[before, after]`, values at most 80 characters, `null` for "nothing". Lists
  and checks are one short summary in `after`: `+T-4 -T-2`, `#2 pending→passed`.
  Fields: title, status, parent, value, effort, roi_reason, waits, commit, basis, closed, origin,
  place (tasks); title, date, and the lists replaces and amends (decisions). `body: true` says the
  description changed, `log: true` the work log; their text is never written.
- Claims are not journaled. An update that changes nothing writes nothing.
- The journal is not a source of truth. A line that cannot be used (broken text, a git conflict
  marker, another shape) is skipped and `validate` warns with the file name and the count. A
  file over 1 MB is read from its end. A journal that is a link, or in a link, is not
  read and not written. A failure to write it never undoes the change: the answer ends with
  `warning: journal not written: <reason>`.
- Read with `get history` (the last 3 events of a record) and `overview section=changes since=…`.
  `since` is a date (events from 00:00 UTC of that day) or a time stamp from the journal (events
  strictly after it); with any other section it is an error.

## Reading rules

- Every file of `.planmap/` is read with LF or CRLF line endings, with or without a
  UTF-8 byte order mark. planmap writes LF without the mark; the one line it adds to
  an existing `.gitignore` leaves the endings of the other lines as they are.
- Symbolic links are never followed, and on Windows neither are junctions or any
  other reparse points; this holds wherever this document says "symbolic link".
- A subset of YAML: one-line scalars, `[a, b]` or `- a` lists, the `checks` block.
- In an unquoted value `#` is part of the value.
- A control character that counts as a space (`U+000B`, `U+000C`, `U+001C`–`U+001F`, `U+0085`) at the
  edge of a value is dropped on reading and `validate` warns; any other control character in a
  one-line value makes the file unreadable. The same characters at the end of a description are
  dropped too, the next write of the file removes them, and `validate` warns.
- A value that a YAML reader would take for a date, a number or a special word (`2026-01-02`, `1_000`, `0x10`, `0o7`, `0b1`, `1:30`, `.inf`, `.nan`, `yes`, `null`) is written in quotes, so any YAML reader gets the same text back; planmap reads such values with or without quotes.
- `origin`, `place`, `replaces` and `amends` came after the first versions, so a value of the wrong kind
  does not make the file unreadable: it is kept as written, like an unknown key, and `validate` warns.
- Unknown keys are kept. Comments are kept, but comments inside a known block move
  to the end of the frontmatter on rewrite.
- Conflict markers, duplicate keys or invalid values make the file unreadable; it
  is reported and left untouched.

## Actor

Who acts: the environment variable `PLANMAP_ACTOR`. Without it the MCP server uses
the client name (`mcp` if there is none), `#` and 4 random characters; the name
comes from `initialize`, or in protocol 2026-07-28 from each request. The random
part is chosen once per process (in 2026-07-28, once per client name per process).
The CLI then has no actor. A name keeps
letters, digits and `._-@#+`; runs of whitespace become `-`; everything else is
dropped; at most 40 characters (the client part at most 35). The operating system
user name is never used, and no tool takes a name as an argument.

## Claims

`.planmap/claims/<id>`, named exactly like the task, two lines:

    holder: claude-code#7Q2F
    expires: 2026-12-06T16:00:00Z

`holder` is an actor name as above, `expires` is UTC to the second. A claim is in
force until that moment, and only while its task is `in_progress`; afterwards, or on a task in another status, the task counts as free. A file of any other
shape, or a symbolic link, also counts as free; `planmap validate` warns about it,
about a claim of a task that does not exist, and about an unexpired claim of a task that is not `in_progress` (what a process killed between the claim and the task file leaves). Claims are written atomically under
the writer lock, are not part of the task file and do not change its `rev`. Before
writing one, planmap adds the line `claims/` to `.planmap/.gitignore` if it is
missing, keeping the rest. If a claim cannot be written, `add` or `update` is
refused and no task file is written; if the task cannot be written, the claim stays
as it was. These files are seen by their own working copy only; what the working
copies of a clone share is below. `import` takes none.

- `add` or `update` with `status=in_progress` takes the claim for 240 minutes;
  repeating it extends the holder's own claim, never shortening it. No other change extends
  it. The reply names the expiry and how to release it (`claim=0`).
- `update claim=<minutes>` (1 to 10080) sets the expiry that far from now; refused
  unless the task is `in_progress` after the call. `claim=0` releases.
- Any change of status to something other than `in_progress` releases the claim.
- While another holder's claim is in force, `claim`, `status=in_progress` and a change of
  status to `idea`, `approved` or `deferred` are refused without `force=true`; the reply then
  names whom the claim was taken from. A change to `done` or `rejected` passes without `force`
  and releases the claim, with a warning that names its holder; so does a claim in force in
  another working copy. Other changes pass with a warning.
- A refusal or a warning about another holder's claim says when that holder last changed the
  task, by the journal of this working copy (`last change by <holder> at 13:49Z, 1 h 40 min ago`,
  or `no change by <holder> in the journal`). The months are read newest first and the search
  stops at the first that has such an event; a journal that cannot be read gives the second form.
- Without an actor nothing is claimed.
- An `approved` task claimed by someone else is not ready.
- A title that begins like a mark (`(mine)`, `@`, `assumed`, `(elsewhere)`) is
  shown in double quotes.
- Lists show `(mine)` or `@holder`, a long name cut to 8 characters, `…` and the
  last 5; `get` shows the full name and the expiry. Marks take their room from the
  title, so a marked line is no longer than a plain one.

## Records shared by working copies

In a git repository the working copies of one clone also read and write
`<git common dir>/planmap/<key>/claims/<id>`, outside every working copy and never
committed. `<key>` is the first 16 hex digits of the SHA-256 of the project folder's
path inside the working tree (`/` separators, `.` for the root). Writers take
`<key>/.lock`, always after the lock of their own project. No link is followed
below the common directory.

The common directory is found by reading files only: the nearest `.git` at or above
the project root. A real folder is the common directory itself. A file is accepted
only for a linked worktree: its `gitdir:` folder lies in `<common>/worktrees/`,
points back at that file and names the common directory in `commondir`. Anything
else (a submodule's main checkout, `--separate-git-dir`, links, damage, a working
tree at the home directory or above) has no shared records.

A record is six lines:

    tree: worktrees/shop-fix
    copy: /home/dev/shop-fix
    state: in_progress
    holder: agent-a
    expires: 2026-12-07T17:44:01Z
    updated: 2026-12-07T13:44:01Z

`tree` says which working copy wrote it: `main` or `worktrees/<name>`; renaming or
moving a folder does not change it. `copy` is the path at that time, only shown.
`state` is `in_progress`, `done`, `rejected` or `deferred`; `holder` and `expires`
may be empty; `expires` is set only for a claim of a task in progress.

- Written by an `update` that takes or releases a claim or changes a status; a
  return to `idea` or `approved` removes the record. `add` and `import` write none.
- A copy reads the records of other copies. One counts if the task exists here, it
  was updated at most 14 days ago, and either its claim is in force, or the task is
  not `done` or `rejected` here and the record is not `deferred` on a task that is
  `deferred` here.
- A task with a counting record is not ready; `next` lists it under `elsewhere` and
  `get` names the copy. A claim in force, or a state `done`, `rejected` or
  `deferred`, refuses a change of status and `claim` without `force`; `in_progress`
  without a claim in force only warns. `search` and `overview`
  mark the line of such a task `(elsewhere)`.
- If the records cannot be read, locked or written, the change of the plan is made
  anyway with a warning. `doctor` and `validate` do not read them.

## Revision

`rev` (shown by `get`) is derived from the file's content. `update` accepts it with
any change and refuses a stale one without changing anything. Replacing the
description requires it. An `update` without `rev` still passes, but when it
replaces a non-empty `title`, `parent`, `value`, `effort`, `roi_reason`, `waits`, `commit`,
`origin` or `place`,
or removes dependencies, the answer carries one warning per field with the old
value (60 characters at most), for example `no rev given, replaced title "Old"`.
There is none for a cleared `waits`, nor for a value that the same actor left there, by the journal;
if the journal does not show it (no actor, no event, a value changed by hand), the warning stays.
