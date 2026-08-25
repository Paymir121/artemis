# Project Rules — Artemis

## Структура проекта (после рефакторинга 2026-04)

```
agent/         — run_agent() + helpers (_collect_files, _llm_with_retry, ...)
api/           — FastAPI routes + run_service / battle / CurrentRun
config/        — ConfigManager + ConfigSnapshot (frozen dataclass)
core/          — PathSandbox, ContextBudget, DispatchResult
events/        — EventBus(on_post=callback)
llm/           — chat(), list_models(), prompt builders
logger/        — py_logger, push_log, WS_CLIENTS, LOG_BUFFER
orchestrator/  — machine state: EXECUTING → COMPLETED / FAILED
schema/        — parse_response → validate_response → enforce_final
sessions/      — SessionStore + SessionMemoryStore (MemoryStore protocol)
static/        — SPA: index.html, css/style.css, scripts/{log,app}.js
tools/         — ToolRegistry + read_file + write_file + compile_check
main.py        — uvicorn.run("api.server:app", ...)
config.json    — all settings on disk
```

---

## Инварианты (нельзя нарушать)

1. **Агент не пишет config.json.** `ConfigSnapshot` — frozen, передаётся один раз при старте run.
2. **Все файловые операции через `PathSandbox`.** `validate(path)` вызывается в `read_file.py` и `write_file.py`.
3. **`write_file` атомарен** — tmp-файл + `os.replace`. Прямой `open(..., 'w')` запрещён.
4. **LLM-ответ через pipeline**: `parse_response` → `validate_response` → (по завершении) `enforce_final`. Не скипать этапы.
5. **`EventBus.on_post` не бросает исключений** — обёрнут в `try/except` внутри `post()`; ошибка колбэка пишется в лог.
6. **`run_agent` запускается через `loop.run_in_executor`** — не блокирует asyncio event loop.
7. **Один concurrent run** — `asyncio.Lock` в `api/server.py`; PUT /config возвращает 409 если run активен.
8. **`/nothink` в промптах только при `enable_thinking=False`** — убирается через `_apply_thinking()` в `llm/prompts.py`.
9. **Все события агента идут через `py_logger`** — не через прямой `print`.
10. **Artemis не импортирует Cursor/Claude.** Канон и skills — `{repo}/.artemis` (шаблоны) и `~/.artemis` (живой профиль). `context_layers.import` по умолчанию пустой. Не читать `toolkit.json`, `~/.claude`, `~/.cursor`.

---

## LLM Protocol

Три фазы LLM-вызовов, каждый возвращает **строгий JSON**:

| Фаза | `type` | Обязательные поля |
|---|---|---|
| 0 (file selection) | `file_request` | `data.files[]`, `data.reason` |
| 1 (plan) | `plan` | `data.steps[]`, `data.affected_files[]` |
| 3 (final) | `final` | `data.summary`, `data.files_written[]` |

Шаги плана: `{action: "READ"|"WRITE"|"DELETE"|"VALIDATE"|"MCP"|"RUN", path?: str, content?: str, server?: str, tool?: str, args?: object, command?: str}`.
WRITE шаги **обязаны** содержать `content`. MCP шаги **обязаны** содержать `server` и `tool` из списка `Available MCP tools` — `path` для MCP не требуется, валидатор вход не мутирует. READ, DELETE, VALIDATE, MCP, RUN — без `content`.

---

## Config Schema

```json
{
  "llm":     { "base_url", "model", "temperature", "max_tokens", "timeout", "enable_thinking" },
  "context": { "max_bytes", "max_file_bytes", "max_context_bytes", "large_project_threshold" },
  "agent":   { "llm_retries" },
  "api":     { "host", "port" }
}
```

`ConfigManager.write_raw()` отклоняет неизвестные top-level ключи (raises `ValueError`).
`ConfigManager.load_snapshot()` fallback на defaults при отсутствии файла.

---

## Logger Pattern

```python
from logger.logger import py_logger

py_logger.info("...")
py_logger.warning("...")
py_logger.error("...")
py_logger.success("...")   # уровень 25
py_logger.complete("...")  # уровень 11
```

Формат строки: `|LEVEL   |YYYY-MM-DD HH:MM:SS,mmm|: message`
Этот формат парсится в `log.js` регуляркой `\|\s*(\w+)\s*\|` для цветовой разметки.

**Никогда не использовать `print()` в `agent/`, `api/`, `config/`, `llm/`, `logger/`.**

---

## Frontend Conventions (ts_piot style)

- Bootstrap 5.3.2 + Font Awesome 6.5.0 (CDN)
- Палитра: `#007AFF` accent, `#F7F9FC` sidebar bg, `#242731` text, `#8B949E` muted, `#C8CED9` border
- Sidebar: `.app-sidebar` 260px fixed left; main: `.app-main` margin-left 260px
- Log panel: `#logContainer` fixed bottom, ресайз через `#logResizer`, WS → `/ws/logs`
- Кнопки: `.btn-blue` (заливка), `.btn-primary` (outline), `.btn-secondary` (grey), `.btn-warning`
- Карточки: `.page-card` → `.page-card-header` + `.page-card-body`
- Сообщения: `.alert-sm.alert-success/danger/muted`

---

## API Endpoints

| Method | Path | Behavior |
|---|---|---|
| GET | `/` | `static/index.html` |
| GET | `/static/*` | Static files mount |
| GET | `/config` | Read config.json (merged with defaults) |
| PUT | `/config` | Write config.json; 409 if run active |
| POST | `/run` | Start agent; 409 if busy; 202 on accept |
| POST | `/browse-dir` | PySide6 `QFileDialog` (same Qt window on Windows/Linux/macOS; tkinter fallback) → `{path, cancelled}` |
| POST | `/resolve-dir` | `{hint, files?}` → absolute `project_root` for a bare folder name |
| GET | `/projects` | Известные корни проектов (из сессий + `work_dir`) |
| GET | `/sessions` | Чаты выбранного `project_root` |
| GET | `/status` | `{status, task, project_root, started_at, finished_at}` |
| POST | `/clear_logs` | Clear LOG_BUFFER |
| WS | `/ws/logs` | Stream log lines; replay buffer on connect |

---

## Типичные ошибки

| Ошибка | Причина | Где смотреть |
|---|---|---|
| `ParseError` на Phase 1 | LLM вернул не-JSON или think-блок не вырезан | `llm/client.py:_clean()` |
| `ValidationError` на Phase 1 | Отсутствует `affected_files` или неверный `action` | `schema/validator.py` |
| `SandboxViolation` | LLM попытался записать за пределы project_root | `core/path_sandbox.py` |
| `EXEC_STEP_FAILED` на READ missing file | LLM угадал несуществующий путь (например `config/config.json`) | Шаг `skipped`, run продолжается; валит run только WRITE/sandbox |
| 409 на PUT /config | Агент работает, изменения заблокированы | Дождаться завершения run |
| LM Studio unreachable | `base_url` в конфиге или LM Studio не запущен | `llm/client.py:LLMError` |
| WebSocket не подключается | Сервер не запущен или неверный порт | `config.json → api.port` |
