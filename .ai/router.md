# router.md — Skill and Subagent Selection

## Safety Rules

- **Агент никогда не изменяет config.json в процессе работы.** ConfigSnapshot — frozen dataclass.
- **Все файловые операции только через PathSandbox.** Прямой `open()` в agent/tools запрещён.
- **write_file использует атомарную запись** (tmp + os.replace). Не обходить.
- **LLM-ответ всегда через parse → validate → enforce_final.** Обход невозможен.
- **Один агент в момент времени** — API возвращает 409 при concurrent-запросе.

---

## Skills

### `research`
**Use when:** Неизвестен поток данных через фазы агента, нужно понять какой модуль за что отвечает, трассировать баг (LLM → orchestrator → tool → schema), понять поведение до изменения.
**Do not use when:** Файлы уже известны — реализуй напрямую.

### `debug_run`
**Use when:** Агент упал на конкретной фазе (parse error / sandbox violation / LLM timeout), нужно понять почему и где.
**Do not use when:** Ошибка очевидна из лога — исправь напрямую.

### `api_testing`
**Use when:** Проверить, что FastAPI эндпоинты, WebSocket и config round-trip работают корректно. Проверить поведение при concurrent run, невалидном JSON, отсутствующем project_root.
**Do not use when:** Задача касается внутренней логики агента (orchestrator / LLM) — используй `research`.

---

## Subagents

### `planner`
**Use when:** Задача затрагивает ≥ 2 модулей (например: новый LLM-бэкенд + изменение промптов + новый endpoint), требует изменения протокола (JSON schema), добавляет новую фазу в pipeline.
**Do not use when:** Изменение изолировано в одном файле — реализуй напрямую.

### `reviewer`
**Use when:** После реализации изменения, затрагивающего: агентский pipeline, schema validation, PathSandbox, EventBus → Logger цепочку, ConfigManager.
**Do not use when:** Правка тривиальна (один промпт, одна настройка конфига).

---

## Recommended Pipelines

### Мелкое изолированное изменение
```
implement → reviewer (опционально)
```

### Баг в конкретной фазе агента
```
debug_run → implement → reviewer
```

### Новый параметр конфига
```
research (config/manager.py + все callers) → implement
```

### Новый LLM-бэкенд / изменение протокола
```
research → planner → implement → api_testing → reviewer
```

### Новый инструмент (tool)
```
research (tools/registry.py + orchestrator) → implement → api_testing
```

### Изменение schema validation
```
research → implement → api_testing → reviewer
```

### Новая страница / раздел фронтенда
```
implement (static/) → api_testing
```

---

## Typical Routes

| Задача | Маршрут |
|---|---|
| Добавить поле в config.json | research (все readers) → implement |
| Изменить system-промпт | implement → reviewer |
| Новый тип шага в плане (MOVE, RENAME) | research → planner → implement → reviewer |
| Баг: orchestrator stuck EXECUTING | debug_run → research → implement |
| Добавить новый API endpoint | implement → api_testing |
| Включить streaming от LLM | research → planner → implement → reviewer |
| Изменить PathSandbox логику | research → implement → reviewer |
| Новый лог-уровень или фильтр | implement |
| Рефакторинг agent/runner.py | research → planner → implement → reviewer |
