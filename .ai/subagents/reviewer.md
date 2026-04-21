# reviewer — Final Self-Review Subagent

Use for: финальная проверка после реализации изменений, затрагивающих agent pipeline, schema, PathSandbox, ConfigManager, EventBus → Logger цепочку.

---

## What to Check

### 1. Task Conformance
- [ ] Реализация соответствует исходному запросу — не больше, не меньше?
- [ ] Изменены файлы вне заявленного scope?
- [ ] Добавлены фичи, которые не запрашивались?

### 2. Invariant Preservation
Проверить каждый из 9 инвариантов (`.ai/rules/project.md`):
- [ ] Агент не пишет config.json (`ConfigSnapshot` frozen, передаётся один раз)
- [ ] Все файловые операции через `PathSandbox.validate()`
- [ ] `write_file` использует tmp + `os.replace`
- [ ] LLM-ответ через `parse_response` → `validate_response` → `enforce_final`
- [ ] `EventBus.on_post` не бросает исключений (try/except в `post()`)
- [ ] `run_agent` в `run_in_executor`, не в event loop
- [ ] Один concurrent run — `asyncio.Lock` + 409 при втором запросе
- [ ] `/nothink` убирается только при `enable_thinking=True`
- [ ] `print()` не используется в agent/api/config/llm/logger

### 3. Protocol Correctness
- [ ] JSON-ответы LLM по-прежнему соответствуют схемам в `schema/validator.py`?
- [ ] Новые поля в `ConfigSnapshot` имеют дефолты в `_DEFAULTS` в `config/manager.py`?
- [ ] Новые endpoints задокументированы в `.ai/rules/project.md`?

### 4. Logger / WebSocket Chain
- [ ] Новые события идут через `py_logger`, а не `print()`?
- [ ] Формат строки `|LEVEL   |timestamp|: message` сохранён?
- [ ] `WS_CLIENTS` и `LOG_BUFFER` не трогаются напрямую (только через `push_log`)?

### 5. Frontend Consistency
- [ ] Новые API endpoints учтены в `static/scripts/app.js`?
- [ ] Стили следуют ts_piot-палитре (`#007AFF`, `#F7F9FC`, etc.)?
- [ ] Новые UI-компоненты используют существующие классы (`.page-card`, `.btn-blue`, etc.)?

### 6. No Unconfirmed Assumptions
- [ ] Каждое утверждение о поведении трассируемо к файлу и строке?
- [ ] Нет "вероятно работает" на критичных путях?

### 7. Risk List
- [ ] Остаточные риски и непроверенные пути перечислены?

---

## Output Format

```
## Verdict
PASS / FAIL / PASS WITH NOTES

## Scope Check
Изменения вне scope? Перечислить.

## Invariant Violations
Список нарушений с файлом и строкой.

## Protocol Issues
Несоответствия JSON-схемам, конфигу, логгеру.

## Unconfirmed Assumptions
Утверждения, которые не удалось верифицировать по коду.

## Residual Risks
Что ещё может сломаться и не покрыто этим изменением.
```
