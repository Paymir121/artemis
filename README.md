# Artemis

LLM-driven code-generation agent with a FastAPI web interface, strict JSON protocol, and sandboxed file operations.

## Quick Start

```bash
pip install -r requirements.txt
py -3 main.py
# → http://127.0.0.1:8000
```

## Structure

```
agent/         — run_agent() и вспомогательные функции (pipeline агента)
api/           — FastAPI эндпоинты (/config, /run, /status, /ws/logs)
config/        — ConfigManager, ConfigSnapshot, config.json
core/          — ContextBudget, PathSandbox, DispatchResult
events/        — EventBus (with on_post hook)
llm/           — HTTP-клиент LM Studio, prompt builders
logger/        — py_logger (цвет + файл + WebSocket broadcast)
memory/        — MemoryManager (session.md, state.json)
orchestrator/  — execution loop (READ / WRITE / VALIDATE steps)
schema/        — parser, validator, final_enforcer
static/        — фронтенд (Bootstrap 5, sidebar, log panel)
tools/         — ToolRegistry, read_file, write_file, compile_check
utils/         — path_utils
main.py        — точка входа (uvicorn.run)
config.json    — настройки (LLM, context, API, thinking toggle)
```

## Config

Все параметры в `config.json` (рядом с `main.py`). Пример:

```json
{
  "llm": {
    "base_url": "http://localhost:1234/v1",
    "model": "lmstudio-community/Qwen3.5-9B-GGUF/Qwen3.5-9B-Q6_K.gguf",
    "temperature": 0.1,
    "max_tokens": 2048,
    "timeout": 300,
    "enable_thinking": false
  },
  "context": { "max_bytes": 131072, "max_file_bytes": 1500, "max_context_bytes": 7000, "large_project_threshold": 50 },
  "agent":   { "llm_retries": 3 },
  "api":     { "host": "127.0.0.1", "port": 8000 }
}
```

`enable_thinking: true` — убирает `/nothink` из промптов и включает Qwen3 extended reasoning.

## Requirements

Python 3.11+, LM Studio запущен на `localhost:1234`.

```
fastapi, uvicorn[standard], aiofiles
```
