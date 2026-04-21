# research — Codebase Research Skill

Use for: трассировка потока данных через фазы агента, поиск точки входа бага, понимание ответственности модуля, изучение поведения перед изменением.

---

## Entry Points

- **Сервер:** `main.py` → `uvicorn.run("api.server:app", ...)` → `api/server.py`
- **Запуск агента:** `POST /run` → `asyncio.create_task(_run())` → `loop.run_in_executor(None, run_agent, ...)` → `agent/runner.py:run_agent()`
- **Конфиг:** `ConfigManager().load_snapshot()` → `config/manager.py`
- **LLM-вызов:** `agent/runner.py:_llm_with_retry()` → `llm/client.py:chat()`
- **Выполнение шага:** `orchestrator/orchestrator.py:run_plan()` → `tools/registry.py:dispatch()`

---

## 8-Step Research Algorithm

### 1. Find the Phase

| Симптом | Фаза | Модуль |
|---|---|---|
| Ошибка разбора JSON ответа LLM | Phase 1 / 3 | `schema/parser.py`, `llm/client.py:_clean()` |
| `ValidationError` | Phase 1 | `schema/validator.py` |
| `SandboxViolation` | Phase 2 | `core/path_sandbox.py` |
| LLM не отвечает / timeout | Phase 0/1/3 | `llm/client.py:chat()`, `config.json:timeout` |
| Оркестратор застрял в EXECUTING | Phase 2 | `orchestrator/orchestrator.py` |
| Tool не найден | Phase 2 | `tools/registry.py:STAGE_PERMISSIONS` |
| Финал не записался | Phase 4 | `memory/manager.py` |

### 2. Trace the LLM Call

```
agent/runner.py:_llm_with_retry(messages, cfg)
    └─ llm/client.py:chat(messages, model, temperature, max_tokens, timeout, enable_thinking, base_url)
           └─ HTTP POST {base_url}/chat/completions
           └─ _clean(raw)  ← вырезает <think>…</think>, markdown fences, извлекает JSON
```

Если LLM вернул невалидный JSON → `_clean()` вернёт сырой текст → `parse_response()` бросит `ParseError`.

### 3. Trace Plan Execution

```
orchestrator/orchestrator.py:run_plan(plan_raw)
    └─ schema/parser.py:parse_response(raw) → dict
    └─ schema/validator.py:validate_response(obj) → None or raises ValidationError
    └─ for step in steps:
           tools/registry.py:dispatch(action, stage, params)
               └─ EXECUTION:  read_file / write_file / compile_check
               └─ VALIDATION: compile_check
```

### 4. Trace File Operations

```
write_file(path, content, sandbox, budget)
    └─ sandbox.validate(path) → абсолютный Path
    └─ budget.consume(len(content)) → raises if over limit
    └─ tmp = path.with_suffix('.tmp') → write → os.replace(tmp, path)
```

```
read_file(path, sandbox, budget)
    └─ sandbox.validate(path)
    └─ text = path.read_text()
    └─ budget.consume(len(text))
    └─ return DispatchResult(ok=True, data=text)
```

### 5. Trace Event Flow

```
EventBus.post(event)
    └─ _events.append(event)
    └─ on_post(event)  ← lambda в api/server.py
           └─ py_logger.info(f"[{event.kind}] {event.data}")
                  └─ WebLogHandler.emit(record)
                         └─ push_log(line)
                                └─ LOG_BUFFER.append(line)
                                └─ for ws in WS_CLIENTS: loop.create_task(ws.send_text(line))
```

### 6. Trace Config Flow

```
ConfigManager().load_snapshot()
    └─ _read_file_or_empty() → dict (or {} if missing)
    └─ _deep_merge(defaults, overrides) → merged dict
    └─ ConfigSnapshot(frozen=True, **merged)

ConfigManager().write_raw(data)
    └─ validate top-level keys
    └─ write to config.json.tmp → os.replace → config.json
```

### 7. Find Prompt Construction

```
llm/prompts.py:plan_messages(task, root, context, enable_thinking)
    └─ _apply_thinking(PLAN_SYSTEM, enable_thinking)
           → если enable_thinking=True: убирает "/nothink\n" из начала строки
    └─ return [{"role":"system", "content":system}, {"role":"user", "content":user}]
```

### 8. Output the Dependency Map

Для каждого исследуемого вопроса вернуть:

```
## Question
Что нужно понять?

## Relevant Files
Список файлов со строками (путь:строка).

## Execution Path
Пошаговая трассировка от триггера до результата.

## Data Flow
Вход → преобразование → выход; что читается/пишется.

## Risks
Инварианты под угрозой, побочные эффекты.

## Conclusion
Прямой ответ: что менять и где.
```
