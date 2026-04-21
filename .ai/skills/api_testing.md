# api_testing — API & Frontend Testing Skill

Use for: проверка FastAPI эндпоинтов, WebSocket log-стрима, config round-trip, concurrent run protection, frontend behaviour.

---

## Server Start

```bash
py -3 main.py
# или
py -3 -m uvicorn api.server:app --host 127.0.0.1 --port 8000 --reload
```

---

## Endpoint Checklist

### GET /
- [ ] Возвращает `static/index.html` (status 200, Content-Type: text/html)
- [ ] Sidebar, run panel, config panel отображаются
- [ ] Log panel открывается кнопкой "Лог"

### GET /config
- [ ] Возвращает полный JSON (все 4 секции: llm, context, agent, api)
- [ ] Значения соответствуют `config.json` на диске
- [ ] При отсутствии `config.json` — возвращает defaults

### PUT /config
- [ ] Валидный JSON → 200 `{"ok": true}` + файл обновлён на диске
- [ ] Невалидная структура (лишние ключи) → 422
- [ ] Невалидный JSON body → 422
- [ ] Во время активного run → 409

### POST /run
- [ ] `{"task": "...", "project_root": "C:/..."}` → 202 `{"status":"running"}`
- [ ] Пустой `task` → 400
- [ ] Несуществующий `project_root` → 400
- [ ] Второй запрос пока первый работает → 409

### GET /status
- [ ] При idle: `{"status": "idle", "task": null, ...}`
- [ ] При running: `{"status": "running", "task": "...", "started_at": "..."}`
- [ ] После завершения: `{"status": "succeeded"/"failed", "finished_at": "..."}`

### POST /clear_logs
- [ ] `{"ok": true}` + `LOG_BUFFER` очищен + `logBox` в браузере пустой

### WS /ws/logs
- [ ] При подключении клиент получает buffer (уже накопленные строки)
- [ ] Новые `py_logger.info()` появляются в реальном времени
- [ ] После disconnect клиент убирается из `WS_CLIENTS`
- [ ] При reconnect — снова получает buffer

---

## Frontend Checklist

- [ ] Config textarea заполнена при загрузке страницы
- [ ] Save config → `alert-success "Сохранено"`, файл обновлён
- [ ] Save невалидный JSON → `alert-danger "Невалидный JSON"`
- [ ] Run agent → status badge меняется на "Выполняется" (синий, пульс)
- [ ] После завершения → "Готово" (зелёный) или "Ошибка" (красный)
- [ ] WS-индикатор в log panel: зелёная точка при подключении, красная при разрыве
- [ ] Log-фильтры работают (unchecked level — строки скрываются)
- [ ] Ресайз log panel drag за `#logResizer`

---

## Quick curl Tests

```bash
# Get config
curl http://localhost:8000/config

# Update thinking toggle
curl -X PUT http://localhost:8000/config \
  -H "Content-Type: application/json" \
  -d '{"llm":{"enable_thinking":true},"context":{},"agent":{},"api":{}}'

# Run agent
curl -X POST http://localhost:8000/run \
  -H "Content-Type: application/json" \
  -d '{"task":"write hello world to output/test.py"}'

# Status
curl http://localhost:8000/status
```

---

## Output Format

```
## Tested Endpoints
Список с результатами (pass / fail + детали).

## Frontend Issues
Визуальные или функциональные проблемы.

## Failures
Что не работает, HTTP-статус, тело ответа.

## Verdict
PASS / FAIL / PASS WITH NOTES
```
