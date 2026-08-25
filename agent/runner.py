"""
Agent runner — all agent execution logic.
Imported by the API server; no CLI prompts here.
"""

import fnmatch
import threading
import time
from pathlib import Path

from agent.code_stripper import strip_for_context
from agent.context_layers import (
    extra_read_roots, canon_sources, load_canon, select_skills, skills_catalog, skills_context,
)
from agent.symbol_index import build_symbol_index_for_file
from config.manager import ConfigSnapshot
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox
from events.bus import EventBus
from events.event_types import (
    Event, LLM_CALL_START, LLM_CALL_END, RUN_CANCELLED, REPAIR_ATTEMPT, ERROR,
    CONTEXT_LAYERS_LOADED, CONTEXT_ENV_DETECTED, REASONING_SUMMARY,
    TOOL_CALL, TOOL_RESULT, EXEC_STEP_FAILED, STEP_START, STEP_DONE,
)
from llm.client import chat, LLMError, get_model_info, ModelInfo
from llm.prompts import (
    plan_messages, final_messages, file_request_messages,
    compress_messages, classify_messages,
    plan_repair_messages, final_repair_messages,
    PLAN_JSON_SCHEMA, response_format_for,
)
from logger.logger import py_logger
from orchestrator.orchestrator import Orchestrator
from schema.parser import parse_response, ParseError
from schema.validator import validate_response, ValidationError
from sessions.manager import SessionMemoryStore, SessionStore, format_conversation
from tools.read_file import is_absent_read
from tools.registry import ToolRegistry

_SKIP_DIRS = {".venv", "__pycache__", ".git", "output", ".artemis_memory", ".idea"}
_ARTEMISIGNORE = ".artemisignore"


def run_agent(
    task: str, root: Path, cfg: ConfigSnapshot, bus: EventBus,
    cancel_event: "threading.Event | None" = None,
    session_id: str | None = None,
    session_store: "SessionStore | None" = None,
) -> bool:
    """Execute the full agent pipeline (phases 0–4). Returns True on success.

    session_id/session_store back a session's freeform memory (see
    sessions/manager.py). Callers that don't pass them (existing tests, ad-hoc
    scripts) get a throwaway in-memory store — never touches the real
    artemis.sqlite3 unless api/server.py explicitly wires it in.
    """
    if session_store is None:
        session_store = SessionStore(db_path=":memory:")
    if session_id is None:
        session_id = session_store.create_session(project_root=str(root), task=task, model=cfg.model)
    session_store.add_user_turn(session_id, task)
    import dataclasses as _dc
    cfg = _dc.replace(cfg, model=_resolve_model(task, cfg, bus, cancel_event))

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
            f"budget={cfg.read_file_budget_bytes:,}b",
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
            f"  |  budget={cfg.read_file_budget_bytes:,} bytes"
        )

    sandbox       = PathSandbox(root, extra_read_roots=extra_read_roots(cfg))
    budget        = ContextBudget(cfg.read_file_budget_bytes)
    mcp_servers   = list(cfg.mcp_servers)
    # Filled in during Phase 0 context assembly below — lets an explicit READ
    # step for a file already loaded into context skip a second disk read.
    content_cache: dict[str, str] = {}
    registry      = ToolRegistry(
        mcp_servers=mcp_servers,
        mcp_init_timeout=cfg.mcp_init_timeout_seconds,
        mcp_call_timeout=cfg.mcp_call_timeout_seconds,
        read_cache=content_cache,
    )
    # Freeform LLM-authored memory, scoped to this session (agent_sessions.memory_md)
    # — replaces the old project-wide .artemis_memory/session.md file; see
    # sessions/manager.py's SessionMemoryStore (same read_file/write_file interface).
    memory        = SessionMemoryStore(session_store, session_id)

    layered_context   = _load_layered_context(task, root, cfg, memory, bus)
    conversation      = _conversation_prefix(session_store, session_id, task)
    full_system_prefix = "\n\n".join(
        p for p in (layered_context, conversation, cfg.system_prefix) if p
    )

    orch = Orchestrator(
        registry=registry,
        memory=memory,
        bus=bus,
        sandbox=sandbox,
        budget=budget,
        project_root=root,
        cancel_event=cancel_event,
    )

    try:
        # ── Phase 0: file selection (large projects) ────────────────────────
        ignore_patterns = _load_ignore_patterns(root, cfg.ignored_patterns)
        all_files = _collect_files(root, ignore_patterns)
        py_logger.info(f"Project has {len(all_files)} files  [root={root}]")

        if len(all_files) > cfg.mega_project_threshold:
            py_logger.info("Mega project — running two-level file selection...")
            context = _phase0_mega(task, root, all_files, cfg, bus, cancel_event, content_cache)
            if context is None:
                return False
        elif len(all_files) > cfg.large_project_threshold:
            py_logger.info("Large project — running file selection phase...")
            tree   = _build_file_tree(root, all_files)
            fr_raw = _llm_with_retry(
                file_request_messages(task, str(root), tree, enable_thinking=cfg.enable_thinking),
                cfg, bus, "file_request", cancel_event,
            )
            if fr_raw is None:
                return False
            selected = _parse_file_request(fr_raw, root, all_files)
            if selected is None:
                return False
            py_logger.info(f"Selected {len(selected)} files: {[p.as_posix() for p in selected]}")
            context = _build_selective_context(root, selected, cfg, content_cache)
        else:
            tree    = _build_file_tree(root, all_files)
            context = tree + _build_file_contents(root, all_files, cfg, content_cache)

        py_logger.info(f"Context ready: {len(context)} chars")

        # ── Phase 1: plan ─────────────────────────────────────────────────
        py_logger.info(f"Requesting plan from LLM (plan_max_tokens={cfg.plan_max_tokens})...")
        plan_cfg = _dc.replace(cfg, max_tokens=cfg.plan_max_tokens)
        plan_format = (
            response_format_for(PLAN_JSON_SCHEMA, "plan")
            if _supports_structured_output(cfg, model_info) else None
        )
        plan_raw = _llm_with_retry(
            plan_messages(
                task, str(root), context,
                enable_thinking=cfg.enable_thinking,
                system_prefix=full_system_prefix,
            ),
            plan_cfg, bus, "plan", cancel_event, plan_format,
        )
        if plan_raw is None:
            return False
        py_logger.info(f"Plan received ({len(plan_raw)} chars)")

        # ── Phase 1 retry: tree-only context if plan is invalid ─────────────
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
                    system_prefix=full_system_prefix,
                ),
                plan_cfg, bus, "plan_retry", cancel_event,
            )
            if plan_raw2 is not None:
                py_logger.info(f"Retry plan received ({len(plan_raw2)} chars)")
                plan_raw = plan_raw2

        # ── Phase 2: execute (bounded repair loop on a malformed plan) ─────
        py_logger.info("Executing plan...")
        plan_repair_attempt = 0
        while not orch.run_plan(plan_raw):
            if orch._state != Orchestrator.ABORTED:
                # WRITE/DELETE/VALIDATE/MCP failure, non-skippable READ, or cancel — not a schema repair
                py_logger.error(f"Execution FAILED — state: {orch._state}")
                return False
            if plan_repair_attempt >= cfg.repair_retries:
                py_logger.error(f"Plan repair exhausted after {plan_repair_attempt} attempt(s)")
                return False
            plan_repair_attempt += 1
            error_msg = _last_error_message(bus)
            bus.post(Event(kind=REPAIR_ATTEMPT, data={
                "response_type": "plan", "attempt": plan_repair_attempt,
                "max_attempts": cfg.repair_retries, "reason": error_msg,
            }))
            py_logger.warning(f"Plan repair attempt {plan_repair_attempt}/{cfg.repair_retries}: {error_msg}")
            repaired = _llm_with_retry(
                plan_repair_messages(
                    task, str(root), context, plan_raw, error_msg,
                    enable_thinking=cfg.enable_thinking, system_prefix=full_system_prefix,
                ),
                plan_cfg, bus, "plan_repair", cancel_event, plan_format,
            )
            if repaired is None:
                return False
            plan_raw = repaired
            # The old Orchestrator is guaranteed ABORTED before any step ran
            # (parse/validate fails before execution starts — see
            # Orchestrator._ingest_plan) — safe to replace for the retry.
            orch = Orchestrator(
                registry=registry, memory=memory, bus=bus, sandbox=sandbox,
                budget=budget, project_root=root, cancel_event=cancel_event,
            )
        py_logger.info(f"Plan executed — files written: {orch._written}")

        # ── Phase 3: final summary ───────────────────────────────────────
        py_logger.info("Requesting final summary from LLM...")
        events_log = _digest_events_for_final(bus.all())
        if len(events_log) > cfg.events_compress_threshold:
            events_log = _compress_events(events_log, cfg, bus, cancel_event)
        # Hard cap: final prompt must not overflow context window
        events_log = _truncate_log(events_log, _FINAL_LOG_MAX_CHARS)
        final_raw  = _llm_with_retry(
            final_messages(
                task, orch._written, events_log, context=context,
                memory_update_needed=orch._memory_update_needed,
                enable_thinking=cfg.enable_thinking,
            ),
            cfg, bus, "final", cancel_event,
        )
        if final_raw is None:
            return False
        py_logger.info(f"Final received ({len(final_raw)} chars)")

        # ── Phase 4: complete session (bounded repair loop on a malformed
        # final response) ───────────────────────────────────────────────
        py_logger.info("Completing session...")
        final_repair_attempt = 0
        success = orch.complete(final_raw)
        while not success and orch._state == Orchestrator.EXECUTING:
            if final_repair_attempt >= cfg.repair_retries:
                orch.abort(f"final response repair exhausted after {final_repair_attempt} attempt(s)")
                break
            final_repair_attempt += 1
            error_msg = _last_error_message(bus)
            bus.post(Event(kind=REPAIR_ATTEMPT, data={
                "response_type": "final", "attempt": final_repair_attempt,
                "max_attempts": cfg.repair_retries, "reason": error_msg,
            }))
            py_logger.warning(f"Final repair attempt {final_repair_attempt}/{cfg.repair_retries}: {error_msg}")
            repaired = _llm_with_retry(
                final_repair_messages(
                    task, orch._written, events_log, final_raw, error_msg,
                    context=context, memory_update_needed=orch._memory_update_needed,
                    enable_thinking=cfg.enable_thinking,
                ),
                cfg, bus, "final_repair", cancel_event,
            )
            if repaired is None:
                orch.abort("final repair LLM call failed or was cancelled")
                break
            final_raw = repaired
            success = orch.complete(final_raw)

        if success:
            py_logger.success(f"Agent finished — SUCCESS  files={orch._written}")
        else:
            py_logger.error(f"Agent finished — FAILED  state={orch._state}")

        return success
    finally:
        # Closes any pooled MCP subprocess connections opened during this run
        # (tools/mcp_pool.py) — must run on every exit path, including the
        # early `return False`s above.
        registry.close()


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


def _phase0_mega(
    task: str, root: Path, all_files: list[Path], cfg: ConfigSnapshot, bus: EventBus,
    cancel_event: "threading.Event | None" = None,
    content_cache: dict[str, str] | None = None,
) -> str | None:
    """Two-level file selection for very large projects (> mega_project_threshold)."""
    # Step 0a: compact dir tree → LLM selects directories
    dir_tree = _build_dir_summary(root, all_files)
    fr_raw = _llm_with_retry(
        file_request_messages(task, str(root), dir_tree, enable_thinking=cfg.enable_thinking),
        cfg, bus, "file_request", cancel_event,
    )
    if fr_raw is None:
        return None

    # Try to parse as file_request (LLM may have given dirs or files)
    selected = _parse_file_request(fr_raw, root, all_files)
    if selected:
        py_logger.info(f"Mega Phase 0a: selected {len(selected)} files")
        return _build_selective_context(root, selected, cfg, content_cache)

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
        if total + len(block) > cfg.phase0_context_bytes:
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


def _build_file_contents(
    root: Path, files: list[Path], cfg: ConfigSnapshot,
    content_cache: dict[str, str] | None = None,
) -> str:
    blocks: list[str] = ["## File contents\n"]
    total = sum(len(b) for b in blocks)
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if content_cache is not None:
            content_cache[str(path.resolve())] = text

        # Use symbol index for large Python files when enabled
        if cfg.use_symbol_index and path.suffix == ".py" and len(text) > cfg.max_file_bytes:
            block = build_symbol_index_for_file(path, root)
        else:
            if cfg.strip_comments and path.suffix == ".py":
                text = strip_for_context(text, path.suffix)
            if len(text) > cfg.max_file_bytes:
                text = text[:cfg.max_file_bytes] + "\n... (truncated)"
            block = f"### {rel}\n```{path.suffix.lstrip('.')}\n{text}\n```\n"

        if total + len(block) > cfg.phase0_context_bytes:
            break
        blocks.append(block)
        total += len(block)
    return "\n".join(blocks)


def _build_selective_context(
    root: Path, files: list[Path], cfg: ConfigSnapshot,
    content_cache: dict[str, str] | None = None,
) -> str:
    blocks: list[str] = [f"## File contents ({len(files)} files selected)\n"]
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            blocks.append(f"### {rel}\n(unreadable)\n")
            continue
        if content_cache is not None:
            content_cache[str(path.resolve())] = text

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


def _rejected_response_format(error_msg: str) -> bool:
    """Best-effort detection of 'this model/server doesn't support
    response_format' from an LLMError message (see llm/client.py's HTTPError
    handling, which preserves the response body for this)."""
    lowered = error_msg.lower()
    return "response_format" in lowered or "json_schema" in lowered


def _llm_with_retry(
    messages: list[dict], cfg: ConfigSnapshot, bus: EventBus, phase: str,
    cancel_event: "threading.Event | None" = None,
    response_format: dict | None = None,
) -> str | None:
    use_response_format = response_format
    for attempt in range(1, cfg.llm_retries + 1):
        if cancel_event is not None and cancel_event.is_set():
            py_logger.warning(f"Run cancelled before LLM call (phase={phase})")
            bus.post(Event(kind=RUN_CANCELLED, data={"phase": phase}))
            return None
        bus.post(Event(kind=LLM_CALL_START, data={
            "phase": phase, "model": cfg.model, "attempt": attempt, "max_attempts": cfg.llm_retries,
        }))
        started = time.monotonic()
        try:
            result = chat(
                messages,
                model=cfg.model,
                temperature=cfg.temperature,
                max_tokens=cfg.max_tokens,
                timeout=cfg.timeout,
                enable_thinking=cfg.enable_thinking,
                base_url=cfg.base_url,
                response_format=use_response_format,
            )
            bus.post(Event(kind=LLM_CALL_END, data={
                "phase": phase, "attempt": attempt, "ok": True,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }))
            return result
        except LLMError as e:
            msg = str(e)
            duration_ms = int((time.monotonic() - started) * 1000)
            bus.post(Event(kind=LLM_CALL_END, data={
                "phase": phase, "attempt": attempt, "ok": False,
                "duration_ms": duration_ms, "error": msg,
            }))
            if "finish_reason=length" in msg:
                py_logger.warning(f"LLM truncated (context window too small): {msg}")
                return None  # retrying won't help — context is the constraint
            if use_response_format is not None and _rejected_response_format(msg):
                py_logger.warning(
                    f"Model rejected response_format (phase={phase}) — "
                    "falling back to prompt-only JSON for the rest of this call."
                )
                use_response_format = None
                continue
            py_logger.warning(f"LLM error (attempt {attempt}/{cfg.llm_retries}): {e}")
    py_logger.error(f"LLM failed after {cfg.llm_retries} attempts")
    return None


def _last_error_message(bus: EventBus) -> str:
    """Most recent ERROR event's message — fed back into a repair prompt."""
    errors = bus.by_kind(ERROR)
    return str(errors[-1].data.get("message", "")) if errors else "unknown error"


# Calibrate these against real LM Studio `capabilities` output (logged as
# "CAPS ..." near the top of run_agent) before relying on them — unverified,
# which is exactly why use_structured_output defaults to False regardless.
_STRUCTURED_OUTPUT_MARKERS = {"structured_output", "json_schema", "response_format"}


def _supports_structured_output(cfg: ConfigSnapshot, model_info: "ModelInfo | None") -> bool:
    if not cfg.use_structured_output:
        return False
    if model_info is None or not model_info.capabilities:
        return False
    caps = {str(c).lower() for c in model_info.capabilities}
    return bool(caps & _STRUCTURED_OUTPUT_MARKERS)


def _conversation_prefix(store: SessionStore, session_id: str, task: str) -> str:
    """Prior Q&A in this session, excluding the in-flight user turn."""
    msgs = store.list_messages(session_id)
    if msgs and msgs[-1]["role"] == "user" and msgs[-1]["content"] == task:
        msgs = msgs[:-1]
    return format_conversation(msgs)


def _load_layered_context(
    task: str, root: Path, cfg: ConfigSnapshot, memory, bus: EventBus,
) -> str:
    """Global + project canon + imported sources + prior-session memory +
    matching skills — see agent/context_layers.py. Empty string (no event)
    if context_layers is disabled or nothing was found; never fabricates
    content and never raises on a missing/unreadable source."""
    canon_text  = load_canon(root, cfg, memory)
    catalog     = skills_catalog(root, cfg)
    skills      = select_skills(task, root, cfg)
    skills_text = skills_context(skills, cfg)
    combined    = "\n\n".join(part for part in (canon_text, catalog, skills_text) if part)

    if canon_text or catalog or skills:
        bus.post(Event(kind=CONTEXT_LAYERS_LOADED, data={
            "canon_sources":   canon_sources(root, cfg),
            "skills_selected": [s.name for s in skills],
            "total_bytes":     len(combined.encode("utf-8")),
        }))
    return combined


def _format_events(events: list) -> str:
    return "\n".join(f"[{e.kind}] {e.data}" for e in events)


_SKIP_EVENT_KINDS = frozenset({
    LLM_CALL_START, LLM_CALL_END, REASONING_SUMMARY,
    CONTEXT_LAYERS_LOADED, CONTEXT_ENV_DETECTED, TOOL_CALL,
    STEP_START,
})
_READ_EXCERPT_BUDGET = 6_000
_READ_EXCERPT_MIN = 400


def _digest_events_for_final(events: list) -> str:
    """Compact log for the final LLM: successful READ excerpts first,
    then guessed-path skips (not defects), then real errors.

    Raw TOOL_RESULT dumps used to trigger a second LLM compress that
    erased what was actually read.
    """
    last_call: dict = {}
    lines: list[str] = []
    excerpts: list[tuple[str, str]] = []
    skipped: list[str] = []
    seen_reads: set[str] = set()

    for e in events:
        if e.kind == TOOL_CALL:
            last_call = e.data or {}
            continue
        if e.kind in _SKIP_EVENT_KINDS:
            continue
        if e.kind == TOOL_RESULT:
            tool = last_call.get("tool") or ""
            path = last_call.get("path") or last_call.get("server") or tool or "?"
            content = str((e.data or {}).get("content") or "")
            if tool == "read_file":
                if path in seen_reads:
                    continue
                seen_reads.add(path)
                if is_absent_read(content):
                    skipped.append(path)
                else:
                    excerpts.append((path, content))
            else:
                snippet = content if len(content) <= 400 else content[:400] + "…"
                lines.append(f"[{e.kind}] {tool} {path}: {snippet}")
            continue
        if e.kind == EXEC_STEP_FAILED:
            data = e.data or {}
            reason = str(data.get("reason") or "")
            if data.get("action") == "READ" and is_absent_read(reason):
                path = str(data.get("path") or "")
                if path and path not in skipped:
                    skipped.append(path)
                continue
            lines.append(f"[{e.kind}] {data}")
            continue
        if e.kind == STEP_DONE:
            status = (e.data or {}).get("status")
            if status in ("ok", "skipped"):
                continue
            lines.append(f"[{e.kind}] {e.data}")
            continue
        lines.append(f"[{e.kind}] {e.data}")

    parts: list[str] = []
    if excerpts:
        per = max(_READ_EXCERPT_MIN, _READ_EXCERPT_BUDGET // len(excerpts))
        blocks = []
        for path, text in excerpts:
            body = text if len(text) <= per else text[:per] + "\n… [truncated]"
            blocks.append(f"### {path}\n{body}")
        parts.append("## Files read\n" + "\n\n".join(blocks))
    if skipped:
        listed = "\n".join(f"- {p}" for p in skipped)
        parts.append(
            "## Skipped reads (guessed paths, not defects)\n" + listed
        )
    if lines:
        parts.append("## Steps and errors\n" + "\n".join(lines))
    digest = "\n\n".join(parts) if parts else "(no execution events)"
    return _truncate_log(digest, _FINAL_LOG_MAX_CHARS)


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


def _compress_events(
    events_log: str, cfg: ConfigSnapshot, bus: EventBus,
    cancel_event: "threading.Event | None" = None,
) -> str:
    """Try LLM compression; fall back to dumb truncation if it fails."""
    py_logger.info(f"Events log too long ({len(events_log)} chars) — compressing...")

    # Truncate input so it fits the model's context window
    input_log = _truncate_log(events_log, _COMPRESS_MAX_INPUT_CHARS)

    import dataclasses as _dc
    compress_cfg = _dc.replace(cfg, max_tokens=_COMPRESS_MAX_TOKENS)
    compressed = _llm_with_retry(compress_messages(input_log), compress_cfg, bus, "compress", cancel_event)

    if compressed:
        py_logger.info(f"Events log compressed to {len(compressed)} chars via LLM")
        return compressed

    # LLM compression failed — use dumb truncation
    py_logger.warning("LLM compression failed — applying dumb truncation")
    return _truncate_log(events_log, _FINAL_LOG_MAX_CHARS)


def _resolve_model(
    task: str, cfg: ConfigSnapshot, bus: EventBus,
    cancel_event: "threading.Event | None" = None,
) -> str:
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
        raw = _llm_with_retry(classify_messages(task), clf_cfg, bus, "classify", cancel_event)
        if raw:
            level = raw.strip().lower().split()[0] if raw.strip() else ""
            if level in model_map:
                chosen = model_map[level]
                py_logger.info(f"Routing: auto classified={level} → model={chosen}")
                return chosen
        py_logger.warning("Routing: classification failed, using default model")

    return cfg.model
