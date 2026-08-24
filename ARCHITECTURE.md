# Artemis — Architecture

## Overview

Artemis — LLM-агент для кодогенерации. Получает задачу через веб-интерфейс или CLI, строит план через LM Studio, выполняет шаги (READ / WRITE / VALIDATE) в изолированной sandbox, возвращает итог.

---

## Process Flow

```
POST /run (task, project_root, routing_mode?)
    └─ api/server.py → asyncio.run_in_executor
           └─ agent/runner.py: run_agent(task, root, cfg, bus)

Phase 0a [mega projects > 200 files]
    LLM: file_request_messages(dir_summary) → select directories → file_request or symbol index fallback

Phase 0b [large projects > 50 files]
    LLM: file_request_messages(file_tree) → JSON {type:"file_request", data:{files:[...]}}
    → select relevant subset

Phase 1  Plan
    LLM: plan_messages(system_prefix?) → JSON {type:"plan", data:{steps:[{action,path,content?}]}}
    Routing: _resolve_model(task, cfg) — manual/easy/medium/hard/auto (classifier LLM in auto)

Phase 2  Execute
    Orchestrator.run_plan(plan_raw)
        for each step:
            STEP_START event → {index, action, path}
            EXECUTE stage → read_file / write_file / use_mcp_tool (sandboxed)
            STEP_DONE event → {index, status: ok|failed}
            EXEC_STEP_FAILED event (on failure) → {action, path, reason}
            VALIDATION stage → compile_check (.py only)

Phase 3  Final summary
    events_log = format(bus.all())
    if len > events_compress_threshold → LLM compress (max 600 tokens) → dumb fallback
    LLM: final_messages → JSON {type:"final", data:{summary, files_written}}

Phase 4  Session complete
    Orchestrator.complete(final_raw)
    MemoryManager.update(session.md)
```

---

## Module Map

| Модуль | Файл(ы) | Ответственность |
|---|---|---|
| Entry point | `main.py` | uvicorn.run |
| API | `api/server.py` | FastAPI: /config /run /status /steps /ws/logs |
| Agent runner | `agent/runner.py` | Оркестрация фаз 0–4, model routing, context compression |
| Code stripper | `agent/code_stripper.py` | Удаляет закомментированные блоки кода перед отправкой LLM |
| Symbol index | `agent/symbol_index.py` | AST-индекс классов/функций Python — компактный контекст |
| Config | `config/manager.py` | Чтение/запись config.json; ConfigSnapshot (frozen dataclass) |
| LLM client | `llm/client.py` | HTTP → LM Studio /v1/chat/completions |
| Prompts | `llm/prompts.py` | plan/final/compress/classify message builders; /nothink |
| Orchestrator | `orchestrator/orchestrator.py` | Машина состояний EXECUTING→COMPLETED/FAILED; STEP_* события |
| Tool registry | `tools/registry.py` | Dispatch инструментов с stage-based permissions |
| MCP client | `tools/mcp_client.py` | STDIO MCP-клиент: list_tools / call_tool через JSON-RPC |
| Path sandbox | `core/path_sandbox.py` | Блокирует directory traversal |
| Context budget | `core/context_budget.py` | Ограничение контекста по байтам |
| EventBus | `events/bus.py` | post(event) + on_post callback → logger |
| Logger | `logger/logger.py` | py_logger; WebLogHandler → push_log → /ws/logs |
| Memory | `memory/manager.py` | Персистентное состояние сессии (session.md) |
| Schema | `schema/` | JSON parse → validate → enforce_final |
| Static | `static/` | Bootstrap 5 SPA: run panel, steps table, log panel, settings tabs |

---

## Config Snapshot (immutable per run)

```python
@dataclass(frozen=True)
class ConfigSnapshot:
    base_url, model, temperature, max_tokens, plan_max_tokens, timeout, enable_thinking  # LLM
    use_structured_output                       # off by default — see llm/prompts.py PLAN_JSON_SCHEMA
    read_file_budget_bytes                      # context.max_bytes — feeds the read_file tool's ContextBudget
    max_file_bytes
    phase0_context_bytes                        # context.max_context_bytes — caps Phase-0 prompt assembly
    large_project_threshold, mega_project_threshold
    strip_comments, use_symbol_index, ignored_patterns, events_compress_threshold
    llm_retries, repair_retries                 # repair_retries: bounded plan/final repair-loop attempts
    api_host, api_port
    work_dir                                    # default project root
    prompts_enabled, system_prefix              # prepended to plan system prompt
    routing_mode, routing_easy, routing_medium  # model routing
    routing_hard, routing_classifier
    mcp_servers                                 # tuple of MCP server configs
    mcp_init_timeout_seconds, mcp_call_timeout_seconds
```

Note: `read_file_budget_bytes`/`phase0_context_bytes` are Python-side attribute names only — the
underlying `config.json` keys stay `context.max_bytes`/`context.max_context_bytes` for backward
compatibility with existing config files.

Агент получает снимок конфига в момент запуска и **не читает config.json** в процессе работы.
Изменить конфиг во время работы агента нельзя (API возвращает 409).
`POST /run` принимает `routing_mode` для переопределения режима на один запуск.

---

## LLM Protocol

| Фаза | type | Ключевые поля |
|---|---|---|
| 0 | `file_request` | `data.files[]`, `data.reason` |
| 1 | `plan` | `data.steps[]`, `data.affected_files[]` |
| routing | *(raw text)* | `easy` / `medium` / `hard` (classify_messages) |
| compress | *(raw text)* | Сжатый лог событий (compress_messages) |
| 3 | `final` | `data.summary`, `data.files_written[]` |

Thinking toggle:
- `enable_thinking: false` → `/nothink` в начале system-промпта, `enable_thinking: false` в payload
- `enable_thinking: true` → директива убирается, `enable_thinking: true` в payload

`_clean()` в `llm/client.py` вырезает `<think>…</think>` блоки и markdown-обёртки.

## Log Truncation

`TOOL_RESULT` и `TOOL_CALL` события логируются с обрезкой `content` до 200 символов, чтобы содержимое файлов не засоряло лог.
`EXEC_STEP_FAILED.reason` → обрезается до 300 символов → хранится в `_run_state["steps"][i].result` → отображается в колонке "Результат / Ошибка" таблицы шагов.

---

## EventBus → Logger → WebSocket

```
EventBus.post(event)
    └─ on_post callback → py_logger.info(f"[{event.kind}] {event.data}")
           └─ WebLogHandler.emit(record)
                  └─ push_log(line) → LOG_BUFFER + WS_CLIENTS
                         └─ ws.send_text(line)  [/ws/logs subscribers]
```

Лог-панель фронтенда подключается к `/ws/logs` и получает все события в реальном времени.

---

## Path Sandbox

Все операции с файлами проходят через `PathSandbox(project_root)`.
`validate(path)` делает `resolved.relative_to(root)` — бросает `SandboxViolation` при directory traversal.

`write_file` использует атомарную запись: temp-файл + `os.replace`.

---

## Tool Permissions by Stage

```python
STAGE_PERMISSIONS = {
    "EXECUTION":  {"read_file", "write_file", "compile_check", "use_mcp_tool"},
    "VALIDATION": {"compile_check"},
}
```

---

## Invariants (нельзя нарушать)

1. **Агент не пишет config.json.** ConfigSnapshot — read-only snapshot.
2. **Все файловые операции через PathSandbox.** Прямых `open()` в tools нет.
3. **write_file атомарен** — tmp + os.replace; частичных записей нет.
4. **LLM-ответ всегда проходит parse → validate → enforce.** Обход невозможен.
5. **EventBus.on_post не бросает исключений наружу** — обёрнут в try/except.
6. **run_agent запускается через run_in_executor** — не блокирует event loop.
7. **Один concurrent run** — защита через asyncio.Lock в api/server.py.
8. **Промпты без `/nothink` только при enable_thinking=True** — не наоборот.
9. **Context compression**: входной лог обрезается до 12 000 символов, max_tokens=600; при ошибке — dumb truncation до 8 000 символов.
10. **MCP-серверы запускаются через STDIO subprocess**; таймаут инициализации `mcp.init_timeout_seconds` (по умолчанию 10 сек), таймаут вызова инструмента `mcp.call_timeout_seconds` (по умолчанию 30 сек) — оба реально применяются в `tools/mcp_client.py`. Один subprocess на сервер переиспользуется в рамках прогона через `tools/mcp_pool.py`, а не создаётся заново на каждый вызов.
