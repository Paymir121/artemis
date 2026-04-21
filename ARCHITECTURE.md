# Architecture Documentation

## Overview

This project is an AI orchestration system that integrates LLM capabilities with structured event-driven architecture, context management, and tool execution. It provides a sandboxed environment for safe code generation and file operations.

## Core Components

### 1. Context Management (`core/context_budget.py`)

The `ContextBudget` class manages token/byte limits to prevent context overflow:
- Tracks used bytes against maximum allowed
- Truncates content at line boundaries when exceeding limits
- Returns truncated content with markers for debugging

```python
class ContextBudget:
    - max_bytes: Maximum byte limit
    - remaining: Available bytes
    - consume(content, label): Consumes and truncates if needed
```

### 2. Path Sandboxing (`core/path_sandbox.py`)

Security-first path validation that prevents directory traversal attacks:
- Resolves all paths to absolute form
- Validates against project root boundary
- Raises `PathSandboxError` for escape attempts

```python
class PathSandbox:
    - validate(path): Ensures path stays within project root
```

### 3. Event System (`events/`)

Event-driven communication pattern using a simple event bus:

#### Event Types
| Type | Description |
|------|-------------|
| `REASONING_SUMMARY` | LLM reasoning output |
| `TOOL_CALL` | Tool invocation request |
| `TOOL_RESULT` | Tool execution result |
| `CONTEXT_TRUNCATED` | Context was truncated |
| `COMPILE_CHECK_DONE` | Code validation complete |
| `EXEC_STEP_FAILED` | Execution error occurred |
| `ERROR` | General error event |
| `SESSION_END` | Session termination |

#### Event Bus API
```python
class EventBus:
    - post(event): Add event to queue
    - all(): Get all events
    - by_kind(kind): Filter by event type
```

### 4. LLM Integration (`llm/`)

Direct HTTP client for LM Studio integration:
- Configurable model selection
- JSON-based message format
- Error handling with `LLMError` exception
- Thinking disabled to prevent infinite loops

```python
def chat(messages, model=DEFAULT_MODEL):
    - Sends structured messages to LM Studio
    - Returns cleaned response text
```

### 5. Schema Validation (`schema/`)

Structured data validation pipeline:
- `parser.py`: Parse and normalize input schemas
- `validator.py`: Validate against defined rules
- `final_enforcer.py`: Enforce final constraints before execution

### 6. Tool System (`tools/`)

Tool registry pattern for extensible functionality:
- `registry.py`: Central tool registration
- `read_file.py`, `write_file.py`: File operations with sandboxing
- `compile_check.py`: Python code validation

```python
class ToolRegistry:
    - register(name, func): Add new tools
    - get(name): Retrieve registered tool
```

### 7. Memory Management (`memory/`)

Session state persistence and retrieval:
- Manages conversation history
- Tracks context across turns
- Supports memory limits and cleanup

## Architecture Patterns

### Event-Driven Design
All components communicate through events, enabling:
- Loose coupling between modules
- Easy observability and debugging
- Flexible extension points

### Sandboxed Execution
File operations are strictly validated against project root to prevent:
- Directory traversal attacks
- Unauthorized file access/modification
- System-level path escapes

### Context-Aware Processing
Content is automatically truncated when exceeding limits, with clear markers indicating truncation occurred.

## Data Flow

```
User Input → Schema Validation → Event Posting → Orchestrator → Tool Execution → Result → Memory Update
```

1. **Input**: User provides request/context
2. **Validation**: Schema rules enforced via `schema/` module
3. **Event**: Request posted to event bus as `REASONING_SUMMARY` or `TOOL_CALL`
4. **Orchestration**: Main orchestrator processes events and coordinates tools
5. **Execution**: Tools run with sandboxed file access
6. **Output**: Results returned via `DispatchResult` objects
7. **Memory**: Session state updated for future context

## Security Considerations

1. **Path Validation**: All file paths validated against project root
2. **Context Limits**: Byte-based truncation prevents memory exhaustion
3. **Error Handling**: Specific exceptions (`LLMError`, `PathSandboxError`) enable precise error handling
4. **Thinking Disabled**: LLM extended thinking disabled to prevent infinite loops

## File Structure Summary

```
├── core/           # Core utilities (budget, sandbox, dispatch)
├── events/         # Event bus and event types
├── llm/            # LLM client integration
├── memory/         # Session state management
├── orchestrator/   # Main orchestration logic
├── schema/         # Schema validation pipeline
├── tools/          # Tool registry and implementations
└── utils/          # Utility functions
```

## Configuration

### Environment Variables
- `LM_STUDIO_BASE`: Base URL for LM Studio (default: http://localhost:1234/v1)
- `DEFAULT_MODEL`: Default LLM model identifier

### Runtime Parameters
- Context budget in bytes
- Timeout values for network requests
- Temperature and max_tokens for LLM responses
