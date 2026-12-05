# File format

The import format is described in README.md.

## Layout

    .planmap/
      .gitignore          lock and temporary files
      tasks/<id>.md       one task per file
      decisions/<id>.md   one decision per file

## Ids

`[A-Za-z0-9_.-]`, 1 to 64 characters, starting with a letter or digit, no `..`.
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
    closed:
    commit:
    checks:
      - due: 2026-12-20
        do: Open the home page on a slow network
        expect: First screen under 2 s
        status: pending
    ---
    Free-form markdown description.

| Key | Required | Value |
|---|---|---|
| `id`, `title` | yes | single line |
| `status` | yes | `idea`, `approved`, `in_progress`, `done`, `deferred`, `rejected` |
| `parent` | no | task id |
| `depends_on` | no | list of task ids |
| `value` | no | 1 to 5 |
| `effort` | no | `S`, `M`, `L` |
| `roi_reason`, `commit` | no | single line |
| `created`, `closed` | no | `YYYY-MM-DD` |
| `checks` | no | `due`, `do` required; `expect`; `status`: `pending`, `passed`, `failed` |

## Decision

Keys `id`, `title` (what was decided), `date`; the body says why.

## Reading rules

- A subset of YAML: one-line scalars, `[a, b]` or `- a` lists, the `checks` block.
- In an unquoted value `#` is part of the value.
- Unknown keys are kept. Comments are kept, but comments inside a known block move
  to the end of the frontmatter on rewrite.
- Conflict markers, duplicate keys or invalid values make the file unreadable; it
  is reported and left untouched.

## Planned: format v1 (P-03, not implemented)

### Format marker

`.planmap/format` holds `1`. A missing file means 1. A higher number: every
command refuses and asks to upgrade planmap.

### New task keys

Written only when not empty, so existing files stay unchanged.

| Key | Value |
|---|---|
| `created_by`, `closed_by` | actor name, single line, self-declared |
| `basis` | `assumed` |
| `source` | list of `path:line`, `path:first-last` or `commit:<hash>` |

An `assumed` task is left out of the ready list until `update confirm=true`
removes the mark. Checking that a source exists belongs to P-07.

There is no `updated_by`: it would turn concurrent edits of different fields
into merge conflicts. Git history says who changed what.

### Claims

`.planmap/claims/<id>`, ignored by git, valid within one working copy: holder
and expiry time. An expired claim counts as free.

- `status=in_progress` takes the claim for 4 hours;
- `claim=<minutes>` renews it, `claim=0` releases it;
- leaving `in_progress` releases it;
- taking another holder's claim or changing the status of a claimed task is
  refused without `force`; other fields may change, with a warning.

### Actor

`PLANMAP_ACTOR`, otherwise the MCP client name plus 4 random characters per
server process. Never the operating system user name. Not a tool argument.

### Revision

`rev` is accepted with any change; a stale one is refused.
