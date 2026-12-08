---
id: B-READY
title: Draw the tide curve
status: approved
parent: GRP
depends_on: [A-DONE]
waits: the station sends its new datum
value: 5
effort: M
roi_reason:
created: 2026-12-08
created_by: mira
closed:
commit:
checks:
  - due: 2026-01-15
    do: Open the page of a station
    expect: The curve is there
    status: pending
  - due: 2030-01-01
    do: Open it on a phone
    expect:
    status: pending
  - due: 2026-02-02
    do: Print the curve
    expect: It fits a page
    status: failed
---
Кривая приливов за сутки.

- одна на станцию
