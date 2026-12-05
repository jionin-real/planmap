# Исследования

Срез на 2026-12-06. Изучено по документации и частично по исходникам; сторонние инструменты не устанавливались и не запускались.

## Готовые инструменты (этап 0)

| Проект | Лицензия, звёзды | Кратко |
|---|---|---|
| [Backlog.md](https://github.com/MrLesk/Backlog.md) | MIT, ~7,6 тыс. | файл на задачу, зависимости, отказ при циклах, готовность, решения; 24 инструмента MCP; нет ROI, проверок, импорта, своих id вроде `JS-LIBS` |
| [beads](https://github.com/gastownhall/beads) | MIT, ~29 тыс. | хранение в базе Dolt, а не в файлах; 18 инструментов MCP |
| [taskmd](https://github.com/driangle/taskmd) | MIT, 79 | файл на задачу, 9 инструментов; статусы фиксированы; нет ROI и проверок |
| [beans](https://github.com/hmans/beans) | Apache-2.0, ~970 | до 1.0, MCP не найден |
| [veggiemonk/backlog](https://github.com/veggiemonk/backlog) | Apache-2.0, 8 | в архиве |
| [Task Master](https://github.com/eyaltoledano/claude-task-master) | MIT + Commons Clause | требует LLM |

Оценка описаний инструментов по восстановленным исходникам (не замер): Backlog.md — 5500–6500 токенов, четыре основных — 3200–3600; beads-mcp — примерно 3500–5000.

Взято из готовых: вычисляемая готовность, отказ при циклах, компактные ответы.

## MCP и клиенты

- Ревизия [2026-07-28](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/changelog.mdx) убрала рукопожатие `initialize`; сервер обязан реализовать `server/discover`. Клиент с поддержкой обеих эпох откатывается на `initialize`, клиент только новой эпохи со старым сервером не работает ([versioning](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)). Roots объявлены устаревшими.
- [Claude Code](https://code.claude.com/docs/en/mcp) передаёт stdio-серверу `CLAUDE_PROJECT_DIR`; рабочая папка сервера в прочитанных разделах не описана. [`AGENTS.md`](https://code.claude.com/docs/en/memory) читается сам по себе, только если нет `CLAUDE.md`; импорт `@AGENTS.md` поддерживается.
- [Codex](https://learn.chatgpt.com/docs/extend/mcp?surface=cli): есть настройка `cwd`, значение по умолчанию в прочитанных страницах не найдено. Локально проверен только синтаксис `codex mcp add` и `remove` (0.160.0).

## Имя planmap

Запросы 2026-12-06, наружу отправлялось только имя.

- PyPI: `planmap` и `plan-map` не зарегистрированы (HTTP 404). Это не гарантирует, что PyPI разрешит имя при публикации.
- GitHub: учётная запись `planmap` занята; репозиториев с `planmap` в названии 39. Среди 12 первых по звёздам заметного инструмента того же назначения нет (самый большой — 6 звёзд; есть организация `planmap-eu` про геологические карты).
- npm, домены и товарные знаки не проверялись.
