# User Instructions - Artemis AI Orchestration System

## Overview

Artemis is an AI orchestration system that integrates LLM capabilities with structured event-driven architecture, context management, and tool execution. It provides a sandboxed environment for safe code generation and file operations.

## Quick Start

### Prerequisites
- Python 3.9+
- pip package manager

### Installation

1. Navigate to the project root:
```bash
cd C:\dev\artemis
```

2. Install dependencies:
```bash
pip install -r requirements.txt
```

## Project Structure

```
artemis/
├── core/              # Core utilities and safety mechanisms
│   ├── context_budget.py    # Token/byte limit management
│   ├── path_sandbox.py      # Security-first path validation
│   └── dispatch_result.py   # Result handling
├── events/            # Event-driven communication
│   ├── bus.py         # Simple event bus implementation
│   └── event_types.py # Event type definitions
├── llm/               # LLM integration
│   ├── client.py      # Chat interface
│   └── prompts.py     # Prompt templates
├── memory/            # Memory management
│   └── manager.py     # Session state tracking
├── orchestrator/      # Main orchestration logic
│   └── orchestrator.py
├── schema/            # Schema validation and enforcement
│   ├── final_enforcer.py
│   ├── parser.py
│   └── validator.py
├── tools/             # Tool registry and execution
│   ├── compile_check.py    # Python code validation
│   ├── read_file.py        # File reading utilities
│   └── write_file.py       # Safe file writing
├── utils/             # Utility functions
│   └── path_utils.py
├── main.py            # Entry point
└── README.md          # Project documentation
```

## Core Features

### 1. Context Management
The system manages token and byte limits to prevent context overflow:
- Tracks used bytes against maximum allowed
- Automatically truncates content at line boundaries when exceeding limits
- Returns truncated content with markers for debugging

```python
from core.context_budget import ContextBudget

budget = ContextBudget(max_bytes=8192)
content, was_truncated = budget.consume("Your content here", "user_input")
```

### 2. Path Sandboxing
Security-first path validation prevents directory traversal attacks:
- All paths are resolved to absolute form
- Validates against project root boundary
- Raises `PathSandboxError` for escape attempts

```python
from core.path_sandbox import PathSandbox, PathSandboxError

sandbox = PathSandbox(project_root="C:\dev\artemis")
safe_path = sandbox.validate("./output/file.txt")  # Valid
# sandbox.validate("../../etc/passwd")  # Raises PathSandboxError
```

### 3. Event System
Event-driven communication pattern using a simple event bus:
- `REASONING_SUMMARY` - LLM reasoning output
- `TOOL_CALL` - Tool invocation request
- `TOOL_RESULT` - Tool execution result
- `CONTEXT_TRUNCATED` - Context was truncated
- `COMPILE_CHECK_DONE` - Code validation complete

```python
from events.bus import EventBus
from events.event_types import TOOL_CALL, TOOL_RESULT

event_bus = EventBus()

event_bus.post(TOOL_CALL(data={"tool": "read_file", "path": "file.txt"}))
```

### 4. Schema Validation
Structured data validation and enforcement:
- `parser.py` - Parse input into structured format
- `validator.py` - Validate against schema rules
- `final_enforcer.py` - Enforce final constraints before execution

## Tool Usage

### Reading Files
```python
from tools.read_file import read_file

content = read_file("path/to/file.txt")
```

### Writing Files (Sandboxed)
```python
from tools.write_file import write_file

write_file("output/newfile.txt", "Content here")  # Automatically sandboxed
```

### Compile Check
```python
from tools.compile_check import compile_check

is_valid, error = compile_check("code.py")
```

## Memory Management

The memory manager tracks session state:
- Stores conversation history
- Manages context windows
- Provides retrieval for relevant information

```python
from memory.manager import MemoryManager

memory = MemoryManager()
memory.add_message(role="user", content="Hello")
history = memory.get_history(limit=10)
```

## Error Handling

### Common Errors

| Error | Description |
|-------|-------------|
| `PathSandboxError` | Path escapes project root boundary |
| `ContextBudgetError` | Context limit exceeded |
| `LLMError` | LLM service communication failure |
| `SchemaValidationError` | Input doesn't match expected schema |

### Best Practices
1. Always validate user input paths through the sandbox
2. Monitor context budget usage in long-running sessions
3. Handle event bus errors gracefully
4. Use schema validation before processing untrusted data

## Configuration

Edit `requirements.txt` to add dependencies:
```txt
# Example additions
tokenizers>=0.15.0
pydantic>=2.0.0
```

## Development

### Running the System
```bash
python main.py
```

### Debugging
Enable verbose logging by setting environment variable:
```bash
set ARTEMIS_DEBUG=1
```

## Security Considerations

1. **Path Traversal Prevention**: All file operations go through `PathSandbox`
2. **Context Limits**: Prevents memory exhaustion via token limits
3. **Schema Enforcement**: Validates all structured inputs before processing
4. **Event Isolation**: Events are processed sequentially with proper state management

## Support

For issues or questions:
1. Check the error messages in event logs
2. Review context budget usage
3. Verify path sandbox configuration
4. Consult `ARCHITECTURE.md` for deeper technical details

---
*Generated by Artemis AI Orchestration System*
