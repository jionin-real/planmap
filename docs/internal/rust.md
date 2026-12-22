# Port to Rust (later)

Decided by the user on 2026-12-07 (decision 43): when planmap has a finished, checked
form, it is ported to Rust, piece by piece, with the Python version as the reference.
Nothing is ported now.

## What the user requires of it

- A standalone program, as simple as possible to install and use, in any project, by anyone.
- Several agents working in parallel do not get in each other's way.
- Plans of 10 000 tasks and more.

## What it is for

- Installation: one program per OS, with no Python and no uv.
- Compile-time checks and faster start.

Speed of daily work is not a reason by itself. Measured on 2026-12-07 on Linux,
Python 3.14, invented plans, median of 7 command-line runs:

| Tasks | `next`, `search`, `overview`, `validate` |
|---|---|
| 200 | about 65 ms |
| 500 | about 85 ms |
| 2000 | 170–190 ms |
| 10 000 | 650–740 ms; `update` 1.2 s (one run) |

Of each time, about 50 ms is the start of the program (`planmap --version`), which a running
MCP server does not pay again.

At 10 000 tasks, reading the files takes about 30 ms (warm cache); nearly all the rest is
parsing them. Not measured: a cold disk, Windows with an antivirus.

Stability does not come with the language, and Rust's ownership rules protect threads of one
process, not separate agent processes that share files. The serious findings so far (lost characters,
forged lines in answers, claims after a crash, stale statuses after a transfer) are
mistakes of behaviour, and a rewrite can bring them back. The tests are what protects.

## When to start

Proposed by the architect, the user may change it. All of:

- planmap has been used on a real project for some weeks without a change of format
  or of the six tools;
- no open remark about wrong or lost data.

The UI (U-01..U-03) comes after the port (decision 44).

## How

1. First a reference set that does not depend on the language: command-line calls and
   MCP requests with the expected answers and the expected files in `.planmap/`. It must
   pass on the Python version.
2. A separate Rust program grows beside the Python one, a part at a time, each part
   checked by the reference set. No mixed program (Rust called from Python): it needs
   third-party libraries and a build for every OS.
3. Users stay on Python until the Rust program passes the whole set, then switch at once.
4. While both can run on one project, their locks, claims and the shared records of the
   git directory must work together; this is tested, not assumed.
5. The Rust standard library has no JSON, which MCP needs: a third-party library or our
   own parser is the user's decision at that time (rule on dependencies).

## What development keeps in mind now

- Behaviour is written down in `format.md` and `architecture.md`, not left to "as Python
  does it". Known traps: what counts as a space or a digit, letter case, sort order,
  line ends, very large numbers.
- Known to rest on Python today: which characters are trimmed (`model.SPACE_CHARS` for the
  intermediate import format; `str.strip()` for plain lists and tables, frontmatter and blank
  lines); the order of equal tasks and which example cycle is shown follow file order and edge
  order (`depends_on` as written, then the parent); the top of a ring of parents is the one
  before the task in the ring. `str.strip()` also takes `U+000B`, `U+000C`, `U+001C`–`U+001F` and
  `U+0085` for spaces, and both warnings of `validate` about dropped characters rest on that; the
  end of a description is cut with `str.rstrip()`. In `setup`: a repeated JSON key
  keeps the last value, `NaN` is refused, very long numbers are refused only from Python 3.11, programs
  are found with `shutil.which`, "mentions planmap" compares case-folded text, and an `@AGENTS.md`
  import is found among the words of a line outside code and comments.
  The limits of a place, a log entry and `get` count Unicode characters, not bytes; places are
  compared with `str.casefold()`; the command line quotes its hints as a POSIX shell does (`shlex.quote`).
- New behaviour has at least one test through the command line or MCP, so it can later
  be run against another program.
- No Rust code, layers or abstractions are added in advance.
