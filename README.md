# Artemis

LLM-driven code agent with strict JSON response protocol, deterministic execution loop, and tool-based file operations.

## Structure

```
core/         — DispatchResult, ContextBudget, PathSandbox
tools/        — ToolRegistry, read_file, write_file, compile_check
memory/       — MemoryManager
orchestrator/ — execution loop
events/       — EventBus, event types
schema/       — parser, validator
utils/        — shared utilities
main.py       — CLI entry point
```

## Usage

```
python main.py
```

## Requirements

Python 3.11+. Standard library only.
