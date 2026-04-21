"""
Agent runner — all agent execution logic.
Imported by the API server; no CLI prompts here.
"""

from pathlib import Path

from config.manager import ConfigSnapshot
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox
from events.bus import EventBus
from llm.client import chat, LLMError
from llm.prompts import plan_messages, final_messages, file_request_messages
from logger.logger import py_logger
from memory.manager import MemoryManager
from orchestrator.orchestrator import Orchestrator
from schema.parser import parse_response, ParseError
from schema.validator import validate_response, ValidationError
from tools.registry import ToolRegistry

WRITABLE_MEMORY = ["session.md", "state.json"]

_SKIP_DIRS = {".venv", "__pycache__", ".git", "output", ".artemis_memory", ".idea"}


def run_agent(task: str, root: Path, cfg: ConfigSnapshot, bus: EventBus) -> bool:
    """Execute the full agent pipeline (phases 0–4). Returns True on success."""
    memory_dir = root / ".artemis_memory"
    sandbox    = PathSandbox(root)
    budget     = ContextBudget(cfg.context_max_bytes)
    registry   = ToolRegistry()
    memory     = MemoryManager(memory_dir=memory_dir, writable_files=WRITABLE_MEMORY)

    orch = Orchestrator(
        registry=registry,
        memory=memory,
        bus=bus,
        sandbox=sandbox,
        budget=budget,
        project_root=root,
    )

    # ── Phase 0: file selection (large projects) ───────────────────────────
    all_files = _collect_files(root)
    py_logger.info(f"Project has {len(all_files)} files  [root={root}]")

    if len(all_files) > cfg.large_project_threshold:
        py_logger.info("Large project — running file selection phase...")
        tree   = _build_file_tree(root, all_files)
        fr_raw = _llm_with_retry(
            file_request_messages(task, str(root), tree, enable_thinking=cfg.enable_thinking),
            cfg,
        )
        if fr_raw is None:
            return False
        selected = _parse_file_request(fr_raw, root, all_files)
        if selected is None:
            return False
        py_logger.info(f"Selected {len(selected)} files: {[p.as_posix() for p in selected]}")
        context = _build_selective_context(root, selected, cfg)
    else:
        tree    = _build_file_tree(root, all_files)
        context = tree + _build_file_contents(root, all_files, cfg)

    py_logger.info(f"Context ready: {len(context)} chars")

    # ── Phase 1: plan ──────────────────────────────────────────────────────
    py_logger.info("Requesting plan from LLM...")
    plan_raw = _llm_with_retry(
        plan_messages(task, str(root), context, enable_thinking=cfg.enable_thinking),
        cfg,
    )
    if plan_raw is None:
        return False
    py_logger.info(f"Plan received ({len(plan_raw)} chars)")

    # ── Phase 2: execute ───────────────────────────────────────────────────
    py_logger.info("Executing plan...")
    if not orch.run_plan(plan_raw):
        py_logger.error(f"Execution FAILED — state: {orch._state}")
        return False
    py_logger.info(f"Plan executed — files written: {orch._written}")

    # ── Phase 3: final summary ─────────────────────────────────────────────
    py_logger.info("Requesting final summary from LLM...")
    events_log = _format_events(bus.all())
    final_raw  = _llm_with_retry(
        final_messages(task, orch._written, events_log, enable_thinking=cfg.enable_thinking),
        cfg,
    )
    if final_raw is None:
        return False
    py_logger.info(f"Final received ({len(final_raw)} chars)")

    # ── Phase 4: complete session ──────────────────────────────────────────
    py_logger.info("Completing session...")
    success = orch.complete(final_raw)

    if success:
        py_logger.success(f"Agent finished — SUCCESS  files={orch._written}")
    else:
        py_logger.error(f"Agent finished — FAILED  state={orch._state}")

    return success


# ── Helpers ────────────────────────────────────────────────────────────────

def _collect_files(root: Path) -> list[Path]:
    files: list[Path] = []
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


def _build_file_contents(root: Path, files: list[Path], cfg: ConfigSnapshot) -> str:
    blocks: list[str] = ["## File contents\n"]
    total = sum(len(b) for b in blocks)
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if len(text) > cfg.max_file_bytes:
            text = text[:cfg.max_file_bytes] + "\n... (truncated)"
        block = f"### {rel}\n```{path.suffix.lstrip('.')}\n{text}\n```\n"
        if total + len(block) > cfg.max_context_bytes:
            break
        blocks.append(block)
        total += len(block)
    return "\n".join(blocks)


def _build_selective_context(root: Path, files: list[Path], cfg: ConfigSnapshot) -> str:
    blocks: list[str] = [f"## File contents ({len(files)} files selected)\n"]
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            blocks.append(f"### {rel}\n(unreadable)\n")
            continue
        if len(text) > cfg.max_file_bytes:
            text = text[:cfg.max_file_bytes] + "\n... (truncated)"
        blocks.append(f"### {rel}\n```{path.suffix.lstrip('.')}\n{text}\n```\n")
    return "\n".join(blocks)


def _parse_file_request(raw: str, root: Path, all_files: list[Path]) -> list[Path] | None:
    try:
        obj = parse_response(raw)
        validate_response(obj)
    except (ParseError, ValidationError) as e:
        py_logger.error(f"File request parse error: {e}")
        return None
    if obj["type"] != "file_request":
        py_logger.error(f"Expected file_request, got: {obj['type']}")
        return None

    known  = {p.relative_to(root).as_posix(): p for p in all_files}
    result: list[Path] = []
    for rel in obj["data"]["files"]:
        rel = rel.replace("\\", "/").lstrip("/")
        if rel in known:
            result.append(known[rel])
        else:
            py_logger.warning(f"Requested file not found, skipping: {rel}")

    if not result:
        py_logger.warning("File request returned no valid files — falling back to tree+contents")
        return None
    return result


def _llm_with_retry(messages: list[dict], cfg: ConfigSnapshot) -> str | None:
    for attempt in range(1, cfg.llm_retries + 1):
        try:
            return chat(
                messages,
                model=cfg.model,
                temperature=cfg.temperature,
                max_tokens=cfg.max_tokens,
                timeout=cfg.timeout,
                enable_thinking=cfg.enable_thinking,
                base_url=cfg.base_url,
            )
        except LLMError as e:
            py_logger.warning(f"LLM error (attempt {attempt}/{cfg.llm_retries}): {e}")
    py_logger.error(f"LLM failed after {cfg.llm_retries} attempts")
    return None


def _format_events(events: list) -> str:
    return "\n".join(f"[{e.kind}] {e.data}" for e in events)
