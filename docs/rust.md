# Port to Rust (later)

Decided by the user on 2026-12-07 (decision 43): when planmap has a finished, checked
form, it is ported to Rust, piece by piece, with the Python version as the reference.
Nothing is ported now.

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

Of that, about 50 ms is the start of the program (`planmap --version`), which a running
MCP server does not pay again.

Stability does not come with the language. The serious findings so far (lost characters,
forged lines in answers, claims after a crash, stale statuses after a transfer) are
mistakes of behaviour, and a rewrite can bring them back. The tests are what protects.

## When to start

Proposed by the architect, the user may change it. All of:

- planmap has been used on a real project for some weeks without a change of format
  or of the six tools;
- no open remark about wrong or lost data;
- it is decided whether the UI (U-01..U-03) is built before the port or after it.

## How

1. First a reference set that does not depend on the language: command-line calls and
   MCP requests with the expected answers and the expected files in `.planmap/`. It must
   pass on the Python version.
2. A separate Rust program grows beside the Python one, a part at a time, each part
   checked by the reference set. No mixed program (Rust called from Python): it needs
   third-party libraries and a build for every OS.
3. Users stay on Python until the Rust program passes the whole set, then switch at once.
4. While both can run on one project, their locks and claims must work together; this is
   tested, not assumed.
5. The Rust standard library has no JSON, which MCP needs: a third-party library or our
   own parser is the user's decision at that time (rule on dependencies).

## What development keeps in mind now

- Behaviour is written down in `format.md` and `architecture.md`, not left to "as Python
  does it". Known traps: what counts as a space or a digit, letter case, sort order,
  line ends, very large numbers.
- New behaviour has at least one test through the command line or MCP, so it can later
  be run against another program.
- No Rust code, layers or abstractions are added in advance.
