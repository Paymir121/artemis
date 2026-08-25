# Artemis — Architecture

## Overview

Artemis — LLM-агент для кодогенерации. Получает задачу через веб-интерфейс или CLI, строит план через LM Studio, выполняет шаги (READ / WRITE / DELETE / VALIDATE / MCP) в изолированной sandbox, возвращает итог.

---

## Process Flow

```
POST /run (task, project_root, routing_mode?, execution_mode?, session_id?)
    └─ api/server.py (thin route) → api/run_service.start_run
           claim under asyncio.Lock, then run_in_executor
           └─ agent/runner.py: run_agent(task, root, cfg, bus, session_id, session_store, approval_gate)
              Every run belongs to an AgentSession row in artemis.sqlite3
              (new session, or an existing one if session_id was sent).

Phase 0a [mega projects > 200 files]
    LLM: file_request_messages(dir_summary) → select directories → file_request or symbol index fallback

Phase 0b [large projects > 50 files]
    LLM: file_request_messages(file_tree) → JSON {type:"file_request", data:{files:[...]}}
    → select relevant subset

Phase 1  Plan
    LLM: plan_messages(system_prefix?) → JSON {type:"plan", data:{steps:[{action,path,content?}]}}
    Routing: _resolve_model(task, cfg) — manual/easy/medium/hard/auto (classifier LLM in auto)

Plan approval gate [execution_mode == "plan"]
    READ/VALIDATE-only plans skip the gate (research) and run immediately.
    After research, one extra LLM round (plan_after_research_messages) must
    produce a reviewable plan: data.summary (what/how) and/or WRITE/DELETE/MCP/RUN.
    Extra READ/VALIDATE in that round are stripped; one retry if nothing reviewable remains.
    The change plan is always gated (even a summary-only proposal):
    approval_gate.request("plan", {steps, affected_files, summary}, cancel_event, bus)
    blocks until POST /run/approve or /run/reject — rejection stops the run cleanly (status "rejected")
    Mutating steps execute only after approve; a summary-only plan skips execute and goes to final.

Phase 2  Execute
    Orchestrator.run_plan(plan_raw)
        for each step:
            STEP_START event → {index, action, path}            [skipped for a gated step until approved]
            Step approval gate [execution_mode == "manual", WRITE/DELETE/MCP only]
                approval_gate.request("step", {...}, cancel_event, bus) — READ/VALIDATE never gated
            EXECUTE stage → read_file / write_file / use_mcp_tool (sandboxed)
            STEP_DONE event → {index, status: ok|failed|skipped}
            EXEC_STEP_FAILED event (on failure) → {action, path, reason}
            missing READ (file not found / not a file) → skipped, run continues
            WRITE/DELETE/VALIDATE/MCP failure or sandbox violation → FAILED
            VALIDATION stage → compile_check (.py only)

Phase 2b  Error recovery [state == FAILED, bounded by error_recovery_retries]
    error_recovery_messages(task, written_so_far, failed_action/path/reason) → LLM
    → JSON {type:"plan", data:{steps:[...]}} — same schema as Phase 1, reused for the fix/workaround
    orch.resume() + orch.run_plan(recovery_raw) on the SAME Orchestrator (keeps _written/_step_index)
    empty steps[] → nothing more to try; Phase 3 explains the failure to the user instead of a hard stop

Phase 3  Final summary
    events_log = digest(bus.all()) — successful READ excerpts first; skipped guessed paths labeled not defects; real errors last
    if len > events_compress_threshold → LLM compress (max 600 tokens) → dumb fallback
    LLM: final_messages(context=phase0_context, conversation=prior turns, approved_plan=summary, memory_update_needed=…) → JSON {type:"final", data:{summary, files_written, memory_updates}}
    summary: concrete, file-grounded answer if files_written is empty; brief if files were written

Phase 4  Session complete
    Orchestrator.complete(final_raw)
    SessionMemoryStore.write_file("session.md") → agent_sessions.memory_md
    api/run_service marks the session finished (status, summary, files_written)
```

---

## Module Map

| Модуль | Файл(ы) | Ответственность |
|---|---|---|
| Entry point | `main.py` | uvicorn.run |
| API | `api/server.py`, `api/run_service.py`, `api/battle.py`, `api/state.py` | Thin FastAPI routes; run claim/executor; CurrentRun; battle fixtures |
| Agent runner | `agent/runner.py` | Оркестрация фаз 0–4, model routing, context compression, error recovery |
| Code stripper | `agent/code_stripper.py` | Удаляет закомментированные блоки кода перед отправкой LLM |
| Symbol index | `agent/symbol_index.py` | AST-индекс классов/функций Python — компактный контекст |
| Config | `config/manager.py` | Чтение/запись config.json; ConfigSnapshot (frozen dataclass) |
| LLM client | `llm/client.py` | HTTP → LM Studio /v1/chat/completions |
| Prompts | `llm/prompts.py` | plan/final/compress/classify message builders; /nothink |
| Orchestrator | `orchestrator/orchestrator.py` | Машина состояний EXECUTING→COMPLETED/FAILED/CANCELLED/REJECTED; STEP_* события; ApprovalGate |
| Tool registry | `tools/registry.py` | Dispatch инструментов с stage-based permissions |
| MCP client | `tools/mcp_client.py` | STDIO MCP-клиент: list_tools / call_tool через JSON-RPC |
| Path sandbox | `core/path_sandbox.py` | Блокирует directory traversal |
| Context budget | `core/context_budget.py` | Ограничение контекста по байтам |
| EventBus | `events/bus.py` | post(event) + on_post callback → logger |
| Logger | `logger/logger.py` | py_logger; WebLogHandler → push_log → /ws/logs |
| Sessions | `sessions/` | SQLAlchemy: AgentSession + Step в `artemis.sqlite3`; SessionMemoryStore (MemoryStore protocol) |
| Schema | `schema/` | JSON parse → validate → enforce_final |
| Static | `static/` | Bootstrap 5 SPA: run panel, steps table, log panel, settings tabs |

---

## Config Snapshot (immutable per run)

```python
@dataclass(frozen=True)
class ConfigSnapshot:
    base_url, model, temperature, max_tokens, plan_max_tokens, timeout, enable_thinking  # LLM
    use_structured_output                       # off by default — see llm/prompts.py PLAN_JSON_SCHEMA
    max_bytes                                   # context.max_bytes — feeds the read_file tool's ContextBudget
    max_file_bytes
    max_context_bytes                           # context.max_context_bytes — caps Phase-0 prompt assembly
    large_project_threshold, mega_project_threshold
    strip_comments, use_symbol_index, ignored_patterns, events_compress_threshold
    llm_retries, repair_retries                 # repair_retries: bounded plan/final repair-loop attempts
    error_recovery_retries                      # bounded loop when a step FAILS at runtime (not a schema error)
    execution_mode                              # "auto" | "plan" | "manual" — see Execution Modes below
    api_host, api_port
    work_dir                                    # default project root
    prompts_enabled, system_prefix              # prepended to plan system prompt
    routing_mode, routing_easy, routing_medium  # model routing
    routing_hard, routing_classifier
    mcp_servers                                 # tuple of MCP server configs
    mcp_init_timeout_seconds, mcp_call_timeout_seconds
    context_layers_*                            # canon/skills/vault; import lists default empty
```

JSON keys and ConfigSnapshot field names match (`context.max_bytes` → `max_bytes`).

### Profile and knowledge base

Artemis does **not** import Cursor or Claude Code. Layers:

- Install templates: `{repo}/.artemis/` (`ARTEMIS.md`, `rules/`, `skills/`, `vault/INDEX.md` stub)
- Live user profile: `~/.artemis/` — first API start copies **missing** files only
- Project overlay: `{work_dir}/.artemis/` (skills, optional `ARTEMIS.md`)
- Target-project canon fallback: `ARTEMIS.md` / `AGENTS.md` / `CLAUDE.md` in `work_dir`

Plan prefix stays small: truncated canon, skill catalog (names), at most 3 matching skill bodies, truncated `vault/INDEX.md` (`max_index_bytes`, default 2000). Articles are READ via the `vault/` alias (`vault/INDEX.md`, `vault/sessions/...`). WRITE to the vault is allowed through extra write roots; the project sandbox is unchanged.

`POST /context_layers/rescan` reseeds missing `~/.artemis` files and does not pull toolkit/`~/.claude`/`~/.cursor`.

Агент получает снимок конфига в момент запуска и **не читает config.json** в процессе работы.
Изменить конфиг во время работы агента нельзя (API возвращает 409).
`POST /run` принимает `routing_mode` и `execution_mode` для переопределения режима на один запуск.

---

## LLM Protocol

| Фаза | type | Ключевые поля |
|---|---|---|
| 0 | `file_request` | `data.files[]`, `data.reason` |
| 1 | `plan` | `data.steps[]`, `data.affected_files[]` |
| routing | *(raw text)* | `easy` / `medium` / `hard` (classify_messages) |
| 2b | `plan` | error_recovery_messages — тот же тип `plan`, новые/пустые `steps[]` |
| compress | *(raw text)* | Сжатый лог событий (compress_messages) |
| 3 | `final` | `data.summary`, `data.files_written[]` |

Thinking toggle:
- `enable_thinking: false` → `/nothink` в начале system-промпта, `enable_thinking: false` в payload
- `enable_thinking: true` → директива убирается, `enable_thinking: true` в payload

`_clean()` в `llm/client.py` вырезает `<think>…</think>` блоки и markdown-обёртки.

## Log Truncation

`TOOL_RESULT` и `TOOL_CALL` события логируются с обрезкой `content` до 200 символов, чтобы содержимое файлов не засоряло лог.
`EXEC_STEP_FAILED.reason` → обрезается до 300 символов → пишется в `agent_steps.result` → отображается в колонке "Результат / Ошибка" таблицы шагов.

---

## Sessions (SQLite)

Каждый `POST /run` принадлежит строке `agent_sessions` в `artemis.sqlite3` (новые таблицы `agent_sessions` / `agent_steps` / `agent_messages`; старые `sessions` / `projects` / `pending_approvals` не трогаем). Одна сессия = одна переписка: реплики `user`/`assistant` в `agent_messages` (это то, что видит пользователь), изолированная `memory_md`, внутренние шаги в `agent_steps` (не показываются в UI). Повторный запуск с тем же `session_id` продолжает разговор.

`SessionMemoryStore` реализует `MemoryStore` (`read_file` / `write_file`) поверх колонки `memory_md` сессии.

`CurrentRun` в `api/state.py` держит `status` / `session_id` / `project_root` / `cancel_event` / `approval_gate` / `pending_permission`. Источник истины по шагам и итогам — БД.

Эндпоинты: `GET /projects` (известные `project_root` из чатов + `work_dir`), `GET /sessions?project_root=`, `GET /sessions/{id}`, `PATCH /sessions/{id}` (title), `DELETE /sessions/{id}` (409, если это текущий running run). `GET /status` и `GET /steps` принимают опциональный `session_id` (без него — последняя активная/завершённая). Чаты фильтруются по проекту; в сайдбаре можно переключаться между уже использованными репозиториями.

---

## Execution Modes & Approval

`cfg.execution_mode` (`config.agent.execution_mode`, default `"auto"`) — независимо от `routing_mode` (тот выбирает модель по сложности). `POST /run` принимает `execution_mode` для переопределения на один запуск.

- **`auto`** — сегодняшнее поведение, без пауз.
- **`plan`** — research (READ/VALIDATE) runs without a pause. The change plan is always shown for approval: `data.summary` (what/how) plus any WRITE/DELETE/MCP/RUN. Extra READ in the change plan is stripped (one retry if that left nothing reviewable). Mutating steps run only after `POST /run/approve`. Follow-up turns keep prior Q&A in the plan prompt and the final summary.
- **`manual`** — каждый **изменяющий** шаг (`WRITE`/`DELETE`/`MCP`) гейтится перед диспетчем; `READ`/`VALIDATE` не гейтятся (не разрушительны).

Механизм — `orchestrator.orchestrator.ApprovalGate`: кооперативная пауза на `threading.Event`, тот же паттерн, что и `cancel_event`. `gate.request(kind, payload, cancel_event, bus)` постит `APPROVAL_REQUESTED` и блокирует поток `run_agent` (исполняется в `run_in_executor`, так что event loop не блокируется) до `gate.decide("approved"|"rejected")`, вызываемого из `POST /run/approve` / `POST /run/reject`. Отклонение в любом режиме = чистая остановка прогона (`Orchestrator.REJECTED`, статус сессии `"rejected"`) — как cancel, без автоматической попытки исправиться через error recovery (осознанное упрощение; «отклонить → попросить у модели альтернативу» — не реализовано).

`GET /status` отдаёт `execution_mode`, `awaiting_approval`, `pending_approval` (`{kind: "plan"|"step", ...}`) для текущего `_current_run` — фронтенд восстанавливает карточку подтверждения после обновления страницы.

## Error Recovery

Реальная ошибка выполнения (`WRITE`/`DELETE`/`VALIDATE`/`MCP` вернул `ok=False`, либо `READ` не по причине отсутствия файла) переводит `Orchestrator._state` в `FAILED`. В отличие от repair-loop (испорченный JSON — `ABORTED`, ничего ещё не выполнялось, `Orchestrator` пересоздаётся), здесь часть шагов могла уже выполниться, поэтому `agent/runner.py` вызывает `orch.resume()` (возврат в `EXECUTING` без потери `_written`/`_step_index`) на **том же** экземпляре `Orchestrator` и передаёт модели `error_recovery_messages(task, written_so_far, failed_action, failed_path, error_reason)` — тот же JSON-schema `"plan"`, что и Phase 1. Модель либо предлагает скорректированные/дополнительные шаги, либо возвращает пустой `steps: []`, если это неисправимо — тогда Phase 3 (`final`) объясняет пользователю, что произошло, вместо немедленного отказа. Bounded `cfg.error_recovery_retries` (default 2) — отдельно от `repair_retries`, чтобы бюджеты на «испорченный JSON» и «реальная ошибка» не конкурировали.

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

Все операции с файлами проходят через `PathSandbox(project_root, extra_read_roots, extra_write_roots, vault_root)`.
`validate(path)` делает `resolved.relative_to(root)` — бросает `PathSandboxError` при directory traversal.
Пути `vault/...` резолвятся в `~/.artemis/vault` (или `context_layers.vault_path`).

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
9. **Final events digest**: сырой дамп TOOL_RESULT не идёт в final; `_digest_events_for_final` ставит сначала выдержки успешных READ (бюджет 6000), затем skipped READ как «guessed paths, not defects», затем настоящие ошибки. LLM-compress только если дайджест всё ещё длиннее `events_compress_threshold`. Skipped READ не должен становиться ответом на вопрос пользователя.
10. **MCP-серверы запускаются через STDIO subprocess**; таймаут инициализации `mcp.init_timeout_seconds` (по умолчанию 10 сек), таймаут вызова инструмента `mcp.call_timeout_seconds` (по умолчанию 30 сек) — оба реально применяются в `tools/mcp_client.py`. Один subprocess на сервер переиспользуется в рамках прогона через `tools/mcp_pool.py`, а не создаётся заново на каждый вызов.
11. **Missing READ is skippable.** Отсутствующий файл или не-файл на READ → `STEP_DONE status=skipped`, run продолжается. WRITE/DELETE/VALIDATE/MCP и sandbox-нарушение по-прежнему валят run (но теперь через error recovery — см. ниже — а не сразу отказом).
12. **FAILED (реальная ошибка выполнения) ≠ ABORTED (испорченный JSON).** Только `ABORTED` пересоздаёт `Orchestrator` с нуля; `FAILED` восстанавливается через `orch.resume()` на том же экземпляре, чтобы не потерять `_written`/`_step_index`.
13. **Отклонение (reject) в approval-режимах — не восстанавливаемая ошибка.** Останавливает run как cancel; не заходит в error-recovery loop.
14. **Нет автоимпорта Cursor/Claude.** `context_layers.import` пустой по умолчанию; профиль — `~/.artemis` из шаблонов `{repo}/.artemis`.
