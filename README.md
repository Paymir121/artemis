# Artemis

LLM-driven code-generation agent with a FastAPI web interface, strict JSON protocol, and sandboxed file operations.
Supports large codebases (170k+ lines), configurable system prompts, model routing by task complexity, context compression, and MCP tool integration.

## Quick Start

```bash
pip install -r requirements.txt
py -3 main.py
# → http://127.0.0.1:8000
```

## Structure

```
agent/             — run_agent(), code_stripper, symbol_index (pipeline)
api/               — FastAPI endpoints (/config, /run, /status, /steps, /sessions, /ws/logs)
config/            — ConfigManager, ConfigSnapshot
core/              — ContextBudget, PathSandbox, DispatchResult
events/            — EventBus (with on_post hook), STEP_START/STEP_DONE events
llm/               — HTTP client, prompt builders (plan, final, compress, classify)
logger/            — py_logger (color + file + WebSocket broadcast)
memory/            — MemoryManager (legacy .artemis_memory/; replaced by sessions)
orchestrator/      — execution loop (READ / WRITE / VALIDATE / MCP steps)
schema/            — parser, validator, final_enforcer
sessions/          — SQLAlchemy AgentSession + Step in artemis.sqlite3
static/            — Bootstrap 5 SPA (run panel, session history, steps card, settings tabs)
tools/             — ToolRegistry, read_file, write_file, compile_check, mcp_client
utils/             — path_utils
main.py            — entry point (uvicorn.run)
config.json        — all settings
artemis.sqlite3    — sessions/steps/memory (agent_sessions, agent_steps)
```

## Config Reference

```json
{
  "llm": {
    "base_url": "http://localhost:1234/v1",
    "model": "...",
    "temperature": 0.1,
    "max_tokens": 2048,
    "plan_max_tokens": 8192,
    "timeout": 300,
    "enable_thinking": false
  },
  "context": {
    "max_bytes": 131072,
    "max_file_bytes": 1500,
    "max_context_bytes": 7000,
    "large_project_threshold": 50,
    "mega_project_threshold": 200,
    "strip_comments": true,
    "use_symbol_index": true,
    "ignored_patterns": [],
    "events_compress_threshold": 8000
  },
  "agent":   { "llm_retries": 3 },
  "api":     { "host": "127.0.0.1", "port": 8000 },
  "work_dir": "C:\\path\\to\\your\\project",
  "prompts": {
    "enabled": true,
    "active_preset": "default",
    "presets": {
      "default": "",
      "python_complex": "You are working on a large Python project..."
    }
  },
  "routing": {
    "mode": "manual",
    "models": { "easy": "", "medium": "", "hard": "" },
    "classifier_model": ""
  },
  "mcp": {
    "servers": [
      { "name": "my-server", "command": ["npx", "-y", "@mcp/server"], "env": {}, "enabled": true }
    ]
  }
}
```

## Key Features

### work_dir
Set `work_dir` in config.json to specify the default project directory. The agent uses this when no `project_root` is provided in the `/run` request.

### Step Tracking
The main page shows a real-time table of execution steps (READ/WRITE/VALIDATE/MCP) with status icons and a "Результат / Ошибка" column. When a step fails, the error message from the tool (e.g. SandboxViolation, write error, compile error) is displayed inline. Endpoint `GET /steps` returns the current step list (pass `session_id` to read a past run).

### Sessions
Each run is persisted as a row in `artemis.sqlite3` (`agent_sessions` / `agent_steps` / `agent_messages`) with its own isolated memory (`memory_md`). The run panel is a conversation: every prompt and answer stays in the thread; execution steps (many READ/WRITE actions) stay in the DB and the log, not on the page. Pick an existing session to continue it, or "Новая сессия" to start fresh.

The `/run` endpoint always attaches a session (creates one, or reuses `session_id` from the body) and returns `session_id` in the 202 response.

### System Prompts
Configure custom instructions prepended to the planning system prompt. Choose from presets (default, python_complex) or write your own. Managed in Settings → Промпты.

### Model Routing
Route tasks to different models based on complexity. The routing mode selector on the main page is pre-filled from `routing.mode` in settings and can be overridden per-run:
- **Manual**: fixed model from `llm.model`
- **Easy/Medium/Hard**: always use the configured model for that tier
- **Auto**: a lightweight classifier model first classifies the task as easy/medium/hard, then the appropriate model executes it

The `/run` endpoint accepts `routing_mode` to override the setting for a single run.

### Context Compression
If the execution events log exceeds `events_compress_threshold` characters, the agent calls the LLM to summarize it before the final phase. Prevents context overflow on long runs.

### Large Project Support (170k+ lines)
- `large_project_threshold` (default 50): triggers Phase 0 file selection
- `mega_project_threshold` (default 200): triggers two-level Phase 0 (directory summary → file selection)
- `strip_comments: true`: removes commented-out legacy code blocks before sending to LLM
- `use_symbol_index: true`: replaces large Python files with class/function signature index
- `.artemisignore`: glob patterns to exclude files (like `.gitignore`)
- `ignored_patterns`: additional patterns in config.json

### MCP Tools
The agent can call external MCP servers (databases, APIs, services) using STDIO transport.
Configure servers in `mcp.servers`. The LLM can use `{"action": "MCP", "server": "name", "tool": "tool_name", "args": {}}` steps in its plan.

## Requirements

Python 3.11+, LM Studio (or any OpenAI-compatible server) running on configured `base_url`.

```
fastapi, uvicorn[standard], aiofiles, sqlalchemy>=2.0
```
