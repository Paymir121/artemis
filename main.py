import sys
from pathlib import Path

from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox
from events.bus import EventBus
from llm.client import chat, LLMError, DEFAULT_MODEL, list_models
from llm.prompts import plan_messages, final_messages, file_request_messages
from memory.manager import MemoryManager
from schema.parser import parse_response, ParseError
from schema.validator import validate_response, ValidationError
from orchestrator.orchestrator import Orchestrator
from tools.registry import ToolRegistry

PROJECT_ROOT      = Path(__file__).parent.resolve()
MEMORY_DIR        = PROJECT_ROOT / ".artemis_memory"
WRITABLE_MEMORY   = ["session.md", "state.json"]
CONTEXT_MAX_BYTES = 128 * 1024  # 128 KB
LLM_RETRIES       = 3

# Directories and files to skip when building project context
_SKIP_DIRS = {".venv", "__pycache__", ".git", "output", ".artemis_memory", ".idea"}
_MAX_FILE_BYTES = 1_500          # chars per file included in context
_MAX_CONTEXT_BYTES = 7_000       # total context cap (tree + contents), ~1750 tokens
_LARGE_PROJECT_THRESHOLD = 50    # files: above this use two-phase planning


def _pick_model() -> str:
    print("Fetching models from LM Studio...", end=" ", flush=True)
    models = list_models()

    if not models:
        print("(unreachable, using default)")
        print(f"Model: {DEFAULT_MODEL}")
        return DEFAULT_MODEL

    # Ensure default appears first if present, otherwise prepend it
    if DEFAULT_MODEL in models:
        models.insert(0, models.pop(models.index(DEFAULT_MODEL)))
    else:
        models.insert(0, DEFAULT_MODEL)

    print(f"{len(models)} found\n")
    for i, m in enumerate(models, 1):
        marker = " *" if m == DEFAULT_MODEL else ""
        print(f"  {i}. {m}{marker}")

    print(f"\nSelect model [1]: ", end="", flush=True)
    raw = input().strip()

    if not raw:
        return models[0]
    if raw.isdigit():
        idx = int(raw) - 1
        if 0 <= idx < len(models):
            return models[idx]
        print(f"  Invalid number, using default.")
        return models[0]
    # allow typing a model id directly
    return raw


def _pick_root() -> Path:
    print(f"Project root [{PROJECT_ROOT}]: ", end="", flush=True)
    raw = input().strip()
    if not raw:
        return PROJECT_ROOT
    p = Path(raw).expanduser().resolve()
    if not p.is_dir():
        print(f"  Path not found, using default.")
        return PROJECT_ROOT
    return p


def main() -> int:
    task = " ".join(sys.argv[1:]).strip()
    if not task:
        task = input("Task: ").strip()
    if not task:
        print("No task provided.")
        return 1

    root  = _pick_root()
    model = _pick_model()

    memory_dir = root / ".artemis_memory"

    print(f"\nArtemis")
    print(f"  Root:  {root}")
    print(f"  Task:  {task}")
    print(f"  Model: {model}\n")

    sandbox  = PathSandbox(root)
    budget   = ContextBudget(CONTEXT_MAX_BYTES)
    bus      = EventBus()
    registry = ToolRegistry()
    memory   = MemoryManager(memory_dir=memory_dir, writable_files=WRITABLE_MEMORY)

    orch = Orchestrator(
        registry=registry,
        memory=memory,
        bus=bus,
        sandbox=sandbox,
        budget=budget,
        project_root=root,
    )

    # ── Phase 0: file selection (large projects) ───────────────────────
    all_files = _collect_files(root)
    print(f"→ Project has {len(all_files)} files.")

    if len(all_files) > _LARGE_PROJECT_THRESHOLD:
        print("  Large project — running file selection phase...\n")
        tree = _build_file_tree(root, all_files)
        fr_raw = _llm_with_retry(file_request_messages(task, str(root), tree), model)
        if fr_raw is None:
            return 1
        selected = _parse_file_request(fr_raw, root, all_files)
        if selected is None:
            return 1
        print(f"  Selected {len(selected)} files: {[p.as_posix() for p in selected]}\n")
        context = _build_selective_context(root, selected)
    else:
        tree = _build_file_tree(root, all_files)
        context = tree + _build_file_contents(root, all_files)

    print(f"  Context: {len(context)} chars\n")

    # ── Phase 1: get plan from LLM ─────────────────────────────────────
    print("→ Requesting plan from LLM...")
    plan_raw = _llm_with_retry(plan_messages(task, str(root), context), model)
    if plan_raw is None:
        return 1
    print(f"  Plan received ({len(plan_raw)} chars)\n")

    # ── Phase 2: execute plan ──────────────────────────────────────────
    print("→ Executing plan...")
    if not orch.run_plan(plan_raw):
        print(f"\nExecution FAILED — state: {orch._state}")
        _print_events(bus)
        return 1
    print(f"  Plan executed — files written: {orch._written}\n")

    # ── Phase 3: get final from LLM ────────────────────────────────────
    print("→ Requesting final summary from LLM...")
    events_log = _format_events(bus.all())
    final_raw = _llm_with_retry(final_messages(task, orch._written, events_log), model)
    if final_raw is None:
        return 1
    print(f"  Final received ({len(final_raw)} chars)\n")

    # ── Phase 4: complete session ──────────────────────────────────────
    print("→ Completing session...")
    success = orch.complete(final_raw)

    _print_result(orch, bus, success)
    return 0 if success else 1


# ── Helpers ────────────────────────────────────────────────────────────────

def _collect_files(root: Path) -> list[Path]:
    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        files.append(path)
    return files


def _build_file_tree(root: Path, files: list[Path]) -> str:
    lines = ["## Project file tree\n"]
    for path in files:
        lines.append(f"  {path.relative_to(root).as_posix()}")
    lines.append("\n")
    return "\n".join(lines)


def _build_file_contents(root: Path, files: list[Path]) -> str:
    """Build file contents section capped at _MAX_CONTEXT_BYTES total."""
    blocks: list[str] = ["## File contents\n"]
    total = sum(len(b) for b in blocks)
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if len(text) > _MAX_FILE_BYTES:
            text = text[:_MAX_FILE_BYTES] + "\n... (truncated)"
        block = f"### {rel}\n```{path.suffix.lstrip('.')}\n{text}\n```\n"
        if total + len(block) > _MAX_CONTEXT_BYTES:
            break
        blocks.append(block)
        total += len(block)
    return "\n".join(blocks)


def _build_selective_context(root: Path, files: list[Path]) -> str:
    """Load specific files without size cap (LLM asked for exactly these)."""
    blocks: list[str] = [f"## File contents ({len(files)} files selected)\n"]
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            blocks.append(f"### {rel}\n(unreadable)\n")
            continue
        if len(text) > _MAX_FILE_BYTES:
            text = text[:_MAX_FILE_BYTES] + "\n... (truncated)"
        blocks.append(f"### {rel}\n```{path.suffix.lstrip('.')}\n{text}\n```\n")
    return "\n".join(blocks)


def _parse_file_request(raw: str, root: Path, all_files: list[Path]) -> list[Path] | None:
    """Parse file_request response; return resolved Path list or None on error."""
    try:
        obj = parse_response(raw)
        validate_response(obj)
    except (ParseError, ValidationError) as e:
        print(f"  File request parse error: {e}")
        return None
    if obj["type"] != "file_request":
        print(f"  Expected file_request, got: {obj['type']}")
        return None

    known = {p.relative_to(root).as_posix(): p for p in all_files}
    result: list[Path] = []
    for rel in obj["data"]["files"]:
        rel = rel.replace("\\", "/").lstrip("/")
        if rel in known:
            result.append(known[rel])
        else:
            print(f"  Warning: requested file not found, skipping: {rel}")

    if not result:
        print("  File request returned no valid files — falling back to tree+contents.")
        return None
    return result


def _llm_with_retry(messages: list[dict], model: str = DEFAULT_MODEL) -> str | None:
    for attempt in range(1, LLM_RETRIES + 1):
        try:
            return chat(messages, model=model)
        except LLMError as e:
            print(f"  LLM error (attempt {attempt}/{LLM_RETRIES}): {e}")
    return None


def _format_events(events: list) -> str:
    return "\n".join(f"[{e.kind}] {e.data}" for e in events)


def _print_events(bus: EventBus) -> None:
    events = bus.all()
    print(f"\nEvents ({len(events)} total):")
    for e in events:
        print(f"  [{e.kind}] {e.data}")


def _print_result(orch: Orchestrator, bus: EventBus, success: bool) -> None:
    print(f"\n{'='*48}")
    print(f"Result: {'SUCCESS' if success else 'FAILED'}")
    print(f"State:  {orch._state}")
    print(f"{'='*48}")
    _print_events(bus)


if __name__ == "__main__":
    sys.exit(main())
