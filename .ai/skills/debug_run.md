# debug_run — Agent Run Debug Skill

Use for: агент упал на конкретной фазе, нужно понять причину по логу и коду.

---

## Step 1 — Identify Failed Phase

Смотри лог (`/ws/logs` или `logs/YYYY-MM-DD.log`):

| Сообщение в логе | Фаза | Причина |
|---|---|---|
| `File request parse error` | Phase 0 | LLM вернул невалидный JSON для file_request |
| `Plan received` отсутствует | Phase 1 | LLM не ответил или вернул не-JSON |
| `Execution FAILED — state: FAILED` | Phase 2 | tool вернул ошибку или validation упал |
| `Final received` отсутствует | Phase 3 | LLM упал на финальном вызове |
| `Agent finished — FAILED` | Phase 4 | `orch.complete(final_raw)` вернул False |

---

## Step 2 — Check LLM Response

Проблемы с `_clean()` → `parse_response()`:

1. **Think-блок не вырезан** — проверь `llm/client.py:_clean()`, регулярка `r"<think>.*?</think>"` с `re.DOTALL`
2. **Markdown fence** — `_clean()` ищет ` ```json {...} ``` ` — если модель использует нестандартный формат, JSON не извлечётся
3. **Пустой ответ** — модель вернула `choices[0].message.content = ""`
4. **LLM timeout** — `timeout` в config.json слишком мал для большого контекста

**Проверить:** Добавить `py_logger.debug(f"LLM raw: {raw[:500]}")` в `chat()` временно.

---

## Step 3 — Check Schema Validation

`schema/validator.py:validate_response(obj)` проверяет:

- `type` ∈ `{"file_request", "plan", "final"}`
- Для `plan`: `steps` — непустой список; каждый шаг имеет `action` ∈ `{"READ","WRITE","VALIDATE"}`
- Для `plan`: WRITE-шаги содержат `content`; READ/VALIDATE — нет
- `affected_files` присутствует если есть WRITE-шаги

`schema/final_enforcer.py:enforce_final(obj, written)` проверяет:
- `files_written` совпадает с фактически записанными файлами

---

## Step 4 — Check Tool Execution

`orchestrator.py` меняет состояние на `FAILED` если `dispatch()` вернул `result.ok = False` — **кроме READ отсутствующего файла** (status=`skipped`, run продолжается).

Возможные причины фатального сбоя:
- **SandboxViolation** — LLM написал path с `..` или абсолютный путь вне project_root → `core/path_sandbox.py`
- **OSError при write** — нет прав, диск полон
- **compile_check fails** — синтаксическая ошибка в сгенерированном Python-файле
- **Tool not registered** — неизвестный `action` в плане; проверь `STAGE_PERMISSIONS` в `tools/registry.py`
- **READ missing file** — больше не валит run. В логе: `EXEC_STEP_FAILED` + `STEP_DONE status=skipped`. Если весь run всё равно FAILED — смотри следующий шаг после skipped.

---

## Step 5 — Check Context Budget

`ContextBudget(cfg.context_max_bytes)` отслеживает потребление байт.
Если контекст превышен — `read_file` возвращает `ok=False` с `"context budget exceeded"`.

Уменьши `config.json → context.max_context_bytes` или увеличь `context.max_bytes`.

---

## Step 6 — Reproduce Locally

```python
# Быстрый тест конкретного компонента
from schema.parser import parse_response
from schema.validator import validate_response

raw = '{"type":"plan","data":{"steps":[...],"affected_files":[...]}}'
obj = parse_response(raw)
validate_response(obj)   # должен не падать
```

```python
# Тест PathSandbox
from pathlib import Path
from core.path_sandbox import PathSandbox
sb = PathSandbox(Path("C:/my/project"))
sb.validate("../etc/passwd")  # должен бросить SandboxViolation
```

---

## Output Format

```
## Failed Phase
Фаза 0 / 1 / 2 / 3 / 4 + симптом из лога.

## Root Cause
Конкретный файл, строка, условие.

## Fix
Что изменить.

## Verification
Как убедиться что исправлено.
```
