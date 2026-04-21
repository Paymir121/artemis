"""
Agent runner — all agent execution logic.
Imported by the API server; no CLI prompts here.
"""

import fnmatch
from pathlib import Path

from agent.code_stripper import strip_for_context
from agent.symbol_index import build_symbol_index_for_file
from config.manager import ConfigSnapshot
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox
from events.bus import EventBus
from llm.client import chat, LLMError, get_model_info
from llm.prompts import (
    plan_messages, final_messages, file_request_messages,
    compress_messages, classify_messages,
)
from logger.logger import py_logger
from memory.manager import MemoryManager
from orchestrator.orchestrator import Orchestrator
from schema.parser import parse_response, ParseError
from schema.validator import validate_response, ValidationError
from tools.registry import ToolRegistry

WRITABLE_MEMORY = ["session.md", "state.json"]

_SKIP_DIRS = {".venv", "__pycache__", ".git", "output", ".artemis_memory", ".idea"}
_ARTEMISIGNORE = ".artemisignore"


def run_agent(task: str, root: Path, cfg: ConfigSnapshot, bus: EventBus) -> bool:
    """Execute the full agent pipeline (phases 0–4). Returns True on success."""
    import dataclasses as _dc
    cfg = _dc.replace(cfg, model=_resolve_model(task, cfg))

    # ── Query model info from LM Studio native API ────────────────────────
    model_info = get_model_info(cfg.model, cfg.base_url)
    if model_info:
        loaded_ctx = model_info.loaded_context_length
        max_ctx    = model_info.max_context_length
        py_logger.info(
            f"MODEL  {cfg.model}"
            f"  |  arch={model_info.architecture}"
            f"  |  params={model_info.parameter_count}"
            f"  |  quant={model_info.quantization}"
            f"  |  format={model_info.format}"
        )
        _ctx_parts = [
            f"loaded={loaded_ctx:,}" if loaded_ctx else "loaded=unknown",
            f"max={max_ctx:,}" if max_ctx else None,
            f"plan_max={cfg.plan_max_tokens}",
            f"budget={cfg.context_max_bytes:,}b",
        ]
        py_logger.info("CONTEXT  " + "  |  ".join(p for p in _ctx_parts if p))
        if model_info.capabilities:
            py_logger.info(f"CAPS  {model_info.capabilities}")
        # Auto-cap plan_max_tokens to leave room for the prompt
        effective_ctx = model_info.effective_context
        if effective_ctx:
            _PROMPT_RESERVE = 2048  # tokens reserved for the prompt
            safe_plan_tokens = max(512, effective_ctx - _PROMPT_RESERVE)
            if cfg.plan_max_tokens > safe_plan_tokens:
                py_logger.warning(
                    f"plan_max_tokens={cfg.plan_max_tokens} > safe limit {safe_plan_tokens} "
                    f"(loaded_ctx={effective_ctx} − {_PROMPT_RESERVE} reserved). "
                    f"Capping to {safe_plan_tokens}."
                )
                cfg = _dc.replace(cfg, plan_max_tokens=safe_plan_tokens)
            if effective_ctx < 8192:
                py_logger.warning(
                    f"Context window is only {effective_ctx:,} tokens — "
                    f"increase context_length in LM Studio for better results."
                )
    else:
        py_logger.info(
            f"MODEL  {cfg.model}"
            f"  |  info=unknown (LM Studio native API unavailable)"
            f"  |  plan_max_tokens={cfg.plan_max_tokens}"
            f"  |  budget={cfg.context_max_bytes:,} bytes"
        )

    memory_dir   = root / ".artemis_memory"
    sandbox      = PathSandbox(root)
    budget       = ContextBudget(cfg.context_max_bytes)
    mcp_servers  = list(cfg.mcp_servers)
    registry     = ToolRegistry(mcp_servers=mcp_servers)
    memory       = MemoryManager(memory_dir=memory_dir, writable_files=WRITABLE_MEMORY)

    orch = Orchestrator(
        registry=registry,
        memory=memory,
        bus=bus,
        sandbox=sandbox,
        budget=budget,
        project_root=root,
    )

    # ── Phase 0: file selection (large projects) ───────────────────────────
    ignore_patterns = _load_ignore_patterns(root, cfg.ignored_patterns)
    all_files = _collect_files(root, ignore_patterns)
    py_logger.info(f"Project has {len(all_files)} files  [root={root}]")

    if len(all_files) > cfg.mega_project_threshold:
        py_logger.info("Mega project — running two-level file selection...")
        context = _phase0_mega(task, root, all_files, cfg)
        if context is None:
            return False
    elif len(all_files) > cfg.large_project_threshold:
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
    py_logger.info(f"Requesting plan from LLM (plan_max_tokens={cfg.plan_max_tokens})...")
    plan_cfg = _dc.replace(cfg, max_tokens=cfg.plan_max_tokens)
    plan_raw = _llm_with_retry(
        plan_messages(
            task, str(root), context,
            enable_thinking=cfg.enable_thinking,
            system_prefix=cfg.system_prefix,
        ),
        plan_cfg,
    )
    if plan_raw is None:
        return False
    py_logger.info(f"Plan received ({len(plan_raw)} chars)")

    # ── Phase 1 retry: tree-only context if plan is invalid ────────────────
    if not _plan_parseable(plan_raw):
        py_logger.warning(
            "Plan parse failed — context window may be too small. "
            "Retrying with tree-only context (smaller prompt)..."
        )
        tree_only = _build_file_tree(root, all_files)
        plan_raw2 = _llm_with_retry(
            plan_messages(
                task, str(root), tree_only,
                enable_thinking=cfg.enable_thinking,
                system_prefix=cfg.system_prefix,
            ),
            plan_cfg,
        )
        if plan_raw2 is not None:
            py_logger.info(f"Retry plan received ({len(plan_raw2)} chars)")
            plan_raw = plan_raw2

    # ── Phase 2: execute ───────────────────────────────────────────────────
    py_logger.info("Executing plan...")
    if not orch.run_plan(plan_raw):
        py_logger.error(f"Execution FAILED — state: {orch._state}")
        return False
    py_logger.info(f"Plan executed — files written: {orch._written}")

    # ── Phase 3: final summary ─────────────────────────────────────────────
    py_logger.info("Requesting final summary from LLM...")
    events_log = _format_events(bus.all())
    if len(events_log) > cfg.events_compress_threshold:
        events_log = _compress_events(events_log, cfg)
    # Hard cap: final prompt must not overflow context window
    events_log = _truncate_log(events_log, _FINAL_LOG_MAX_CHARS)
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

def _load_ignore_patterns(root: Path, extra: tuple) -> list[str]:
    patterns = list(extra)
    ignore_file = root / _ARTEMISIGNORE
    if ignore_file.is_file():
        for line in ignore_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                patterns.append(line)
    return patterns


def _is_ignored(rel_posix: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(rel_posix, pat):
            return True
        # also match basename
        if fnmatch.fnmatch(rel_posix.split("/")[-1], pat):
            return True
    return False


def _collect_files(root: Path, ignore_patterns: list[str] | None = None) -> list[Path]:
    patterns = ignore_patterns or []
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        if patterns and _is_ignored(rel.as_posix(), patterns):
            continue
        files.append(path)
    return files


def _phase0_mega(task: str, root: Path, all_files: list[Path], cfg: ConfigSnapshot) -> str | None:
    """Two-level file selection for very large projects (> mega_project_threshold)."""
    # Step 0a: compact dir tree → LLM selects directories
    dir_tree = _build_dir_summary(root, all_files)
    fr_raw = _llm_with_retry(
        file_request_messages(task, str(root), dir_tree, enable_thinking=cfg.enable_thinking),
        cfg,
    )
    if fr_raw is None:
        return None

    # Try to parse as file_request (LLM may have given dirs or files)
    selected = _parse_file_request(fr_raw, root, all_files)
    if selected:
        py_logger.info(f"Mega Phase 0a: selected {len(selected)} files")
        return _build_selective_context(root, selected, cfg)

    # If parse failed, fall back to symbol index of all files (truncated)
    py_logger.warning("Mega Phase 0a: parse failed — using symbol index fallback")
    return _build_symbol_context(root, all_files, cfg)


def _build_dir_summary(root: Path, files: list[Path]) -> str:
    from collections import defaultdict
    dirs: dict[str, list[str]] = defaultdict(list)
    for f in files:
        rel  = f.relative_to(root)
        parts = rel.parts
        top  = parts[0] if len(parts) > 1 else "."
        dirs[top].append(rel.as_posix())

    lines = ["## Project directory summary\n"]
    for d, fs in sorted(dirs.items()):
        lines.append(f"  {d}/ ({len(fs)} files)")
        for fp in fs[:5]:
            lines.append(f"    {fp}")
        if len(fs) > 5:
            lines.append(f"    ... and {len(fs) - 5} more")
    lines.append("\n")
    return "\n".join(lines)


def _build_symbol_context(root: Path, files: list[Path], cfg: ConfigSnapshot) -> str:
    blocks: list[str] = ["## Symbol index\n"]
    total = 0
    for path in files:
        if path.suffix != ".py":
            continue
        block = build_symbol_index_for_file(path, root)
        if total + len(block) > cfg.max_context_bytes:
            break
        blocks.append(block)
        total += len(block)
    return "\n".join(blocks)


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

        # Use symbol index for large Python files when enabled
        if cfg.use_symbol_index and path.suffix == ".py" and len(text) > cfg.max_file_bytes:
            block = build_symbol_index_for_file(path, root)
        else:
            if cfg.strip_comments and path.suffix == ".py":
                text = strip_for_context(text, path.suffix)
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

        if cfg.use_symbol_index and path.suffix == ".py" and len(text) > cfg.max_file_bytes:
            blocks.append(build_symbol_index_for_file(path, root))
        else:
            if cfg.strip_comments and path.suffix == ".py":
                text = strip_for_context(text, path.suffix)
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


def _plan_parseable(raw: str) -> bool:
    """Quick check: is the plan string valid JSON with the expected shape?"""
    try:
        obj = __import__("json").loads(raw)
        return isinstance(obj, dict) and obj.get("type") == "plan"
    except Exception:
        return False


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
            msg = str(e)
            if "finish_reason=length" in msg:
                py_logger.warning(f"LLM truncated (context window too small): {msg}")
                return None  # retrying won't help — context is the constraint
            py_logger.warning(f"LLM error (attempt {attempt}/{cfg.llm_retries}): {e}")
    py_logger.error(f"LLM failed after {cfg.llm_retries} attempts")
    return None


def _format_events(events: list) -> str:
    return "\n".join(f"[{e.kind}] {e.data}" for e in events)


# ── Context-safe log handling ──────────────────────────────────────────────
# At ~4 chars/token: reserve ~150 tokens for system, ~600 for response → ~3346 for input
# Use conservative 12 000 chars for compress input, 8 000 for final events section.
_COMPRESS_MAX_INPUT_CHARS = 12_000
_FINAL_LOG_MAX_CHARS      =  8_000
# max_tokens for compression response (short summary, not full output)
_COMPRESS_MAX_TOKENS      =    600


def _truncate_log(log: str, max_chars: int) -> str:
    """Keep head + tail of log, insert marker for dropped middle."""
    if len(log) <= max_chars:
        return log
    head = max_chars * 2 // 3
    tail = max_chars - head
    dropped = len(log) - max_chars
    return log[:head] + f"\n... [{dropped} chars truncated] ...\n" + log[-tail:]


def _compress_events(events_log: str, cfg: ConfigSnapshot) -> str:
    """Try LLM compression; fall back to dumb truncation if it fails."""
    py_logger.info(f"Events log too long ({len(events_log)} chars) — compressing...")

    # Truncate input so it fits the model's context window
    input_log = _truncate_log(events_log, _COMPRESS_MAX_INPUT_CHARS)

    import dataclasses as _dc
    compress_cfg = _dc.replace(cfg, max_tokens=_COMPRESS_MAX_TOKENS)
    compressed = _llm_with_retry(compress_messages(input_log), compress_cfg)

    if compressed:
        py_logger.info(f"Events log compressed to {len(compressed)} chars via LLM")
        return compressed

    # LLM compression failed — use dumb truncation
    py_logger.warning("LLM compression failed — applying dumb truncation")
    return _truncate_log(events_log, _FINAL_LOG_MAX_CHARS)


def _resolve_model(task: str, cfg: ConfigSnapshot) -> str:
    """Return the model to use based on routing config."""
    mode = cfg.routing_mode
    model_map = {
        "easy":   cfg.routing_easy   or cfg.model,
        "medium": cfg.routing_medium or cfg.model,
        "hard":   cfg.routing_hard   or cfg.model,
    }

    if mode in model_map:
        chosen = model_map[mode]
        py_logger.info(f"Routing: mode={mode} → model={chosen}")
        return chosen

    if mode == "auto":
        classifier = cfg.routing_classifier or cfg.routing_easy or cfg.model
        import dataclasses as _dc
        clf_cfg = _dc.replace(cfg, model=classifier, max_tokens=256)
        raw = _llm_with_retry(classify_messages(task), clf_cfg)
        if raw:
            level = raw.strip().lower().split()[0] if raw.strip() else ""
            if level in model_map:
                chosen = model_map[level]
                py_logger.info(f"Routing: auto classified={level} → model={chosen}")
                return chosen
        py_logger.warning("Routing: classification failed, using default model")

    return cfg.model
