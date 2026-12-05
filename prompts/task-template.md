# Implementer prompt template

The architect fills this in and gives it to the user as one block. One task per
prompt, self-contained, without repeating AGENTS.md.

```
Task <ID>: <title>

Goal: <what must become true and why>

Read first: AGENTS.md, <documents and files>

Do:
1. <step or required behaviour>

You may change: <files>

Do not: <exclusions>

Done when (each must be checkable):
- <criterion>

Rules:
- Start with a short plan in your reply, then continue.
- If the task contradicts the documents or the code, stop and ask.
- No new dependencies without the user's yes.
- Branch task/<ID> as described in AGENTS.md. Run all tests, commit, push that
  branch only if origin exists. Never touch master.

Report, as one block:
- done: <what>
- branch and commit: <name, hash>
- checks: <commands and their actual results>
- not verified: <what and why>
- deviations from the task: <or "none">
```
