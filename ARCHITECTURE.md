# Artemis — Architecture

## Overview

Artemis — LLM-агент для кодогенерации. Получает задачу через веб-интерфейс или CLI, строит план через LM Studio, выполняет шаги (READ / WRITE / VALIDATE) в изолированной sandbox, возвращает итог.

---

## Process Flow

```
POST /run (task, project_root)
    └─ api/server.py → asyncio.run_in_executor
           └─ agent/runner.py: run_agent(task, root, cfg, bus)

Phase 0  [large projects > 50 files]
    LLM: file_request_messages → JSON {type:"file_request", data:{files:[...]}}
    → select relevant subset

Phase 1  Plan
    LLM: plan_messages → JSON {type:"plan", data:{steps:[{action,path,content?}]}}

Phase 2  Execute
    Orchestrator.run_plan(plan_raw)
        for each step:
            EXECUTE stage → read_file / write_file (sandboxed)
            VALIDATION stage → compile_check (.py only)

Phase 3  Final summary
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
| API | `api/server.py` | FastAPI: /config /run /status /ws/logs |
| Agent runner | `agent/runner.py` | Оркестрация фаз 0–4 |
| Config | `config/manager.py` | Чтение/запись config.json; ConfigSnapshot (frozen dataclass) |
| LLM client | `llm/client.py` | HTTP → LM Studio /v1/chat/completions |
| Prompts | `llm/prompts.py` | System prompt builders; /nothink conditional |
| Orchestrator | `orchestrator/orchestrator.py` | Машина состояний EXECUTING→COMPLETED/FAILED |
| Tool registry | `tools/registry.py` | Dispatch инструментов с stage-based permissions |
| Path sandbox | `core/path_sandbox.py` | Блокирует directory traversal |
| Context budget | `core/context_budget.py` | Ограничение контекста по байтам |
| EventBus | `events/bus.py` | post(event) + on_post callback → logger |
| Logger | `logger/logger.py` | py_logger; WebLogHandler → push_log → /ws/logs |
| Memory | `memory/manager.py` | Персистентное состояние сессии (session.md) |
| Schema | `schema/` | JSON parse → validate → enforce_final |
| Static | `static/` | Bootstrap 5 SPA: sidebar, config editor, log panel |

---

## Config Snapshot (immutable per run)

```python
@dataclass(frozen=True)
class ConfigSnapshot:
    base_url, model, temperature, max_tokens, timeout, enable_thinking  # LLM
    context_max_bytes, max_file_bytes, max_context_bytes, large_project_threshold
    llm_retries
    api_host, api_port
```

Агент получает снимок конфига в момент запуска и **не читает config.json** в процессе работы.
Изменить конфиг во время работы агента нельзя (API возвращает 409).

---

## LLM Protocol

Все три LLM-вызова возвращают **строгий JSON**:

| Фаза | type | Ключевые поля |
|---|---|---|
| 0 | `file_request` | `data.files[]`, `data.reason` |
| 1 | `plan` | `data.steps[]`, `data.affected_files[]` |
| 3 | `final` | `data.summary`, `data.files_written[]` |

Thinking toggle:
- `enable_thinking: false` → `/nothink` в начале system-промпта, `enable_thinking: false` в payload
- `enable_thinking: true` → директива убирается, `enable_thinking: true` в payload

`_clean()` в `llm/client.py` всегда вырезает `<think>…</think>` блоки — корректно в обоих режимах.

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
    "EXECUTION":  {"read_file", "write_file", "compile_check"},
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
