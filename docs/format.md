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

## Planned for format v1 (P-03, not implemented)

Names and exact semantics are fixed by that task, not by this list.

- a format version marker for the whole `.planmap/`;
- claim: `claimed_by`, `claimed_until`, valid within one working copy;
- authorship: `updated_by`, `closed_by` (self-declared);
- origin of imported records: `source` (file and lines, or commit) and a mark for
  assumed records that keeps them out of `next` until confirmed;
- optional `rev` on every change, refused when stale.
