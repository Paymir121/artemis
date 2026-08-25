"""
Agent runner — all agent execution logic.
Imported by the API server; no CLI prompts here.
"""

import dataclasses
import fnmatch
import json
import threading
import time
from pathlib import Path

from agent.code_stripper import strip_for_context
from agent.context_layers import (
    extra_read_roots, extra_write_roots, vault_root, canon_sources, load_canon,
    load_vault_index, select_skills, skills_catalog, skills_context,
)
from agent.symbol_index import build_symbol_index_for_file
from config.manager import ConfigSnapshot
from core.context_budget import ContextBudget
from core.path_sandbox import PathSandbox
from events.bus import EventBus
from events.event_types import (
    Event, LLM_CALL_START, LLM_CALL_END, RUN_CANCELLED, REPAIR_ATTEMPT, ERROR,
    ERROR_RECOVERY_ATTEMPT,
    CONTEXT_LAYERS_LOADED, CONTEXT_ENV_DETECTED, REASONING_SUMMARY,
    MCP_TOOLS_DISCOVERED,
    TOOL_CALL, TOOL_RESULT, EXEC_STEP_FAILED, STEP_START, STEP_DONE,
    PERMISSION_REQUEST, PERMISSION_RESOLVED,
)
from llm.client import chat, LLMError, get_model_info, ModelInfo
from llm.prompts import (
    plan_messages, final_messages, file_request_messages,
    compress_messages, classify_messages,
    plan_repair_messages, final_repair_messages, error_recovery_messages,
    plan_after_research_messages, plan_change_retry_messages,
    PLAN_JSON_SCHEMA, response_format_for, format_mcp_tools,
)
from logger.logger import py_logger
from orchestrator.orchestrator import ApprovalGate, Orchestrator
from schema.parser import parse_response, ParseError
from schema.validator import validate_response, ValidationError
from sessions.manager import SessionMemoryStore, SessionStore, format_conversation
from tools.read_file import is_absent_read
from tools.registry import ToolRegistry
from core.permissions import is_permission_denied, is_sandbox_escape

_SKIP_DIRS = {".venv", "__pycache__", ".git", "output", ".artemis_memory", ".idea"}
# Install-stub vault in the repo — live KB is ~/.artemis/vault via the vault/ alias.
_SKIP_PATH_PREFIXES = (".artemis/vault/",)
_ARTEMISIGNORE = ".artemisignore"


def run_agent(
    task: str, root: Path, cfg: ConfigSnapshot, bus: EventBus,
    cancel_event: "threading.Event | None" = None,
    session_id: str | None = None,
    session_store: "SessionStore | None" = None,
    approval_gate: "ApprovalGate | None" = None,
    permission_asker=None,
) -> bool:
    """Execute the full agent pipeline (phases 0–4). Returns True on success.

    session_id/session_store back a session's freeform memory (see
    sessions/manager.py). Callers that don't pass them (existing tests, ad-hoc
    scripts) get a throwaway in-memory store — never touches the real
    artemis.sqlite3 unless api/server.py explicitly wires it in.

    approval_gate (orchestrator/orchestrator.py) gates the plan and/or each
    mutating step on user approval, per cfg.execution_mode — see api/server.py's
    /run, /run/approve, /run/reject. None (existing tests, ad-hoc scripts)
    means no gating at all, identical to today's behavior.

    permission_asker(request_id, action, target, reason, detail) -> decision
    blocks the run thread until the human allows/denies a sandbox-escape
    READ/WRITE/DELETE, or any RUN/MCP call. None (tests, CLI) denies and
    skips the step rather than failing the run.
    """
    if session_store is None:
        session_store = SessionStore(db_path=":memory:")
    if session_id is None:
        session_id = session_store.create_session(project_root=str(root), task=task, model=cfg.model)
    session_store.add_user_turn(session_id, task)
    cfg = dataclasses.replace(cfg, model=_resolve_model(task, cfg, bus, cancel_event))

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
            f"budget={cfg.max_bytes:,}b",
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
                cfg = dataclasses.replace(cfg, plan_max_tokens=safe_plan_tokens)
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
            f"  |  budget={cfg.max_bytes:,} bytes"
        )

    sandbox       = PathSandbox(
        root,
        extra_read_roots=extra_read_roots(cfg),
        extra_write_roots=extra_write_roots(cfg),
        vault_root=vault_root(cfg) if cfg.context_layers_enabled else None,
    )
    budget        = ContextBudget(cfg.max_bytes)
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

    layered_context, skills_selected = _load_layered_context(task, root, cfg, memory, bus)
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
        approval_gate=approval_gate,
        permission_asker=permission_asker,
        permission_rules=cfg.permissions_always_allow,
        run_timeout=cfg.run_command_timeout_seconds,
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
            if selected:
                py_logger.info(f"Selected {len(selected)} files: {[p.as_posix() for p in selected]}")
                context = _build_selective_context(root, selected, cfg, content_cache)
            else:
                py_logger.info("File request: no project files needed — tree only")
                context = _build_file_tree(root, all_files)
        else:
            tree    = _build_file_tree(root, all_files)
            context = tree + _build_file_contents(root, all_files, cfg, content_cache)

        py_logger.info(f"Context ready: {len(context)} chars")

        mcp_tools_text = _describe_mcp_tools(registry, bus)

        # ── Phase 1: plan ─────────────────────────────────────────────────
        py_logger.info(f"Requesting plan from LLM (plan_max_tokens={cfg.plan_max_tokens})...")
        plan_cfg = dataclasses.replace(cfg, max_tokens=cfg.plan_max_tokens)
        plan_format = (
            response_format_for(PLAN_JSON_SCHEMA, "plan")
            if _supports_structured_output(cfg, model_info) else None
        )
        plan_raw = _llm_with_retry(
            plan_messages(
                task, str(root), context,
                enable_thinking=cfg.enable_thinking,
                system_prefix=full_system_prefix,
                mcp_tools=mcp_tools_text,
                execution_mode=_execution_mode(approval_gate, cfg),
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
                    mcp_tools=mcp_tools_text,
                    execution_mode=_execution_mode(approval_gate, cfg),
                ),
                plan_cfg, bus, "plan_retry", cancel_event,
            )
            if plan_raw2 is not None:
                py_logger.info(f"Retry plan received ({len(plan_raw2)} chars)")
                plan_raw = plan_raw2

        exec_mode = _execution_mode(approval_gate, cfg)
        first_mutating = _plan_is_mutating(plan_raw)
        approved_plan = ""

        # ── Plan-level approval gate (execution_mode == "plan") ─────────
        # READ/VALIDATE-only plans are research: run them without a pause,
        # then ask for a reviewable change plan (WRITE and/or data.summary)
        # and always gate THAT. Gating a list of READs is not useful.
        if approval_gate is not None and first_mutating:
            if not approval_gate.request("plan", _plan_preview(plan_raw), cancel_event, bus):
                py_logger.warning("Plan rejected by user")
                return False
            approved_plan = _plan_summary(plan_raw)

        def _make_orch() -> Orchestrator:
            return Orchestrator(
                registry=registry, memory=memory, bus=bus, sandbox=sandbox,
                budget=budget, project_root=root, cancel_event=cancel_event,
                approval_gate=approval_gate,
                permission_asker=permission_asker,
                permission_rules=cfg.permissions_always_allow,
                run_timeout=cfg.run_command_timeout_seconds,
            )

        # ── Phase 2: execute (bounded repair loop on a malformed plan) ─────
        py_logger.info("Executing plan...")
        orch, plan_raw, abort = _execute_plan_with_repair(
            orch=orch, plan_raw=plan_raw, task=task, root=root, context=context,
            cfg=cfg, plan_cfg=plan_cfg, bus=bus, cancel_event=cancel_event,
            plan_format=plan_format, full_system_prefix=full_system_prefix,
            mcp_tools_text=mcp_tools_text, exec_mode=exec_mode,
            make_orch=_make_orch,
        )
        if abort:
            return False

        # Plan mode: after research (or an empty first plan), get a reviewable
        # proposal, always show the approval card, execute only mutating steps.
        if (
            exec_mode == "plan"
            and not first_mutating
            and orch.state == Orchestrator.EXECUTING
        ):
            py_logger.info("Research plan done — requesting change plan for approval...")
            research_log = _truncate_log(
                _digest_events_for_final(bus.all()), _FINAL_LOG_MAX_CHARS,
            )
            change_raw = _request_change_plan(
                task=task, root=root, context=context, research_log=research_log,
                cfg=cfg, plan_cfg=plan_cfg, bus=bus, cancel_event=cancel_event,
                plan_format=plan_format, full_system_prefix=full_system_prefix,
                mcp_tools_text=mcp_tools_text, exec_mode=exec_mode,
            )
            if change_raw is None:
                return False
            plan_raw = change_raw
            py_logger.info(f"Change plan received ({len(plan_raw)} chars)")
            if approval_gate is not None:
                if not approval_gate.request("plan", _plan_preview(plan_raw), cancel_event, bus):
                    py_logger.warning("Plan rejected by user")
                    return False
            approved_plan = _plan_summary(plan_raw)
            if _plan_is_mutating(plan_raw):
                py_logger.info("Executing change plan...")
                orch, plan_raw, abort = _execute_plan_with_repair(
                    orch=orch, plan_raw=plan_raw, task=task, root=root,
                    context=context, cfg=cfg, plan_cfg=plan_cfg, bus=bus,
                    cancel_event=cancel_event, plan_format=plan_format,
                    full_system_prefix=full_system_prefix,
                    mcp_tools_text=mcp_tools_text, exec_mode=exec_mode,
                    make_orch=_make_orch,
                )
                if abort:
                    return False
            else:
                py_logger.info("Proposal approved — no mutating steps, going to final")

        # ── Phase 2b: error recovery (bounded loop on a real execution failure)
        # Distinct from the schema-repair loop above: some steps may already
        # have run, so the SAME Orchestrator is reused (orch.resume()) instead
        # of replaced — replacing it would lose _written/_step_index.
        error_recovery_attempt = 0
        while orch.state == Orchestrator.FAILED:
            if error_recovery_attempt >= cfg.error_recovery_retries:
                py_logger.error(f"Error recovery exhausted after {error_recovery_attempt} attempt(s)")
                return False
            error_recovery_attempt += 1
            action, path, reason = _last_exec_failure(bus)
            bus.post(Event(kind=ERROR_RECOVERY_ATTEMPT, data={
                "attempt": error_recovery_attempt, "max_attempts": cfg.error_recovery_retries,
                "action": action, "path": path, "reason": reason,
            }))
            py_logger.warning(
                f"Error recovery attempt {error_recovery_attempt}/{cfg.error_recovery_retries}: "
                f"{action} {path}: {reason}"
            )
            recovery_raw = _llm_with_retry(
                error_recovery_messages(
                    task, str(root), context, orch.written, action, path, reason,
                    enable_thinking=cfg.enable_thinking, system_prefix=full_system_prefix,
                    mcp_tools=mcp_tools_text,
                    execution_mode=_execution_mode(approval_gate, cfg),
                ),
                plan_cfg, bus, "error_recovery", cancel_event, plan_format,
            )
            if recovery_raw is None:
                return False
            orch.resume()
            orch.run_plan(recovery_raw)
            # Loop re-checks orch.state: EXECUTING → success (exits), FAILED →
            # retry, ABORTED (malformed recovery JSON) → exits and is handled
            # below (not retried — keeps this loop's budget for real failures).

        if orch.state != Orchestrator.EXECUTING:
            py_logger.error(f"Execution FAILED — state: {orch.state}")
            return False
        py_logger.info(f"Plan executed — files written: {orch.written}")

        # ── Phase 3: final summary ───────────────────────────────────────
        py_logger.info("Requesting final summary from LLM...")
        events_log = _digest_events_for_final(bus.all())
        if len(events_log) > cfg.events_compress_threshold:
            events_log = _compress_events(events_log, cfg, bus, cancel_event)
        # Hard cap: final prompt must not overflow context window
        events_log = _truncate_log(events_log, _FINAL_LOG_MAX_CHARS)
        final_raw  = _llm_with_retry(
            final_messages(
                task, orch.written, events_log, context=context,
                conversation=conversation,
                approved_plan=approved_plan,
                memory_update_needed=orch.memory_update_needed,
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
        while not success and orch.state == Orchestrator.EXECUTING:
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
                    task, orch.written, events_log, final_raw, error_msg,
                    context=context, conversation=conversation,
                    approved_plan=approved_plan,
                    memory_update_needed=orch.memory_update_needed,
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
            from agent.vault_writeback import ensure_vault_writeback
            summary = getattr(orch, "_final_summary", None) or _session_end_summary(bus)
            extra = ensure_vault_writeback(
                task=task,
                summary=summary,
                written=list(orch.written),
                skills_selected=skills_selected,
                sandbox=sandbox,
                cfg=cfg,
            )
            if extra:
                for path in extra:
                    if path not in orch._written:
                        orch._written.append(path)
            py_logger.success(f"Agent finished — SUCCESS  files={orch.written}")
        else:
            py_logger.error(f"Agent finished — FAILED  state={orch.state}")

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
        rel_posix = rel.as_posix()
        if any(rel_posix == p.rstrip("/") or rel_posix.startswith(p) for p in _SKIP_PATH_PREFIXES):
            continue
        if patterns and _is_ignored(rel_posix, patterns):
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


def _file_block(
    path: Path, root: Path, cfg: ConfigSnapshot,
    content_cache: dict[str, str] | None,
) -> str | None:
    """Formatted file block for Phase-0 context, or None if unreadable."""
    rel = path.relative_to(root).as_posix()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if content_cache is not None:
        content_cache[str(path.resolve())] = text
    if cfg.use_symbol_index and path.suffix == ".py" and len(text) > cfg.max_file_bytes:
        return build_symbol_index_for_file(path, root)
    if cfg.strip_comments and path.suffix == ".py":
        text = strip_for_context(text, path.suffix)
    if len(text) > cfg.max_file_bytes:
        text = text[:cfg.max_file_bytes] + "\n... (truncated)"
    return f"### {rel}\n```{path.suffix.lstrip('.')}\n{text}\n```\n"


def _build_file_contents(
    root: Path, files: list[Path], cfg: ConfigSnapshot,
    content_cache: dict[str, str] | None = None,
) -> str:
    blocks: list[str] = ["## File contents\n"]
    total = sum(len(b) for b in blocks)
    for path in files:
        block = _file_block(path, root, cfg, content_cache)
        if block is None:
            continue
        if total + len(block) > cfg.max_context_bytes:
            break
        blocks.append(block)
        total += len(block)
    return "\n".join(blocks)


def _build_selective_context(
    root: Path, files: list[Path], cfg: ConfigSnapshot,
    content_cache: dict[str, str] | None = None,
) -> str:
    """Same per-file truncation as _file_block, plus max_context_bytes.

    Mega/large selection used to dump every chosen file with no total cap,
    so the plan prompt could exceed LM Studio's loaded n_ctx (n_keep error).
    """
    header = f"## File contents ({len(files)} files selected)\n"
    blocks: list[str] = [header]
    total = len(header)
    for path in files:
        block = _file_block(path, root, cfg, content_cache)
        if block is None:
            rel = path.relative_to(root).as_posix()
            block = f"### {rel}\n(unreadable)\n"
        if total + len(block) > cfg.max_context_bytes:
            break
        blocks.append(block)
        total += len(block)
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
    requested = obj["data"]["files"]
    if not requested:
        py_logger.info("File request listed no files (task is not about this repo)")
        return []

    result: list[Path] = []
    for rel in requested:
        rel = rel.replace("\\", "/").lstrip("/")
        if rel in known:
            result.append(known[rel])
        else:
            py_logger.warning(f"Requested file not found, skipping: {rel}")

    if not result:
        py_logger.warning("File request listed files but none exist — using tree only")
        return []
    return result


def _plan_parseable(raw: str) -> bool:
    """Quick check: is the plan string valid JSON with the expected shape?"""
    try:
        obj = json.loads(raw)
        return isinstance(obj, dict) and obj.get("type") == "plan"
    except Exception:
        return False


_MUTATING_ACTIONS = frozenset({"WRITE", "DELETE", "MCP", "RUN"})


def _execution_mode(approval_gate, cfg) -> str:
    if approval_gate is not None:
        return approval_gate.mode or "auto"
    return getattr(cfg, "execution_mode", None) or "auto"


def _plan_preview(raw: str) -> dict:
    """Best-effort human-readable summary of a plan for the approval UI. Falls
    back to the raw text if it doesn't even parse — approval still needs
    something to show; the schema-repair loop deals with fixing it later."""
    try:
        obj = parse_response(raw)
        validate_response(obj)
        data = obj.get("data", {})
        preview = {
            "steps": data.get("steps", []),
            "affected_files": data.get("affected_files", []),
        }
        summary = data.get("summary")
        if isinstance(summary, str) and summary.strip():
            preview["summary"] = summary.strip()
        return preview
    except (ParseError, ValidationError):
        return {"raw": raw[:2000]}


def _plan_is_mutating(raw: str) -> bool:
    preview = _plan_preview(raw)
    if preview.get("raw") is not None:
        return True
    for step in preview.get("steps") or []:
        if str(step.get("action") or "").upper() in _MUTATING_ACTIONS:
            return True
    return False


def _plan_has_steps(raw: str) -> bool:
    preview = _plan_preview(raw)
    if preview.get("raw") is not None:
        return True
    return bool(preview.get("steps"))


def _plan_is_research_only(raw: str) -> bool:
    """True when the plan is a non-empty READ/VALIDATE-only research pass."""
    preview = _plan_preview(raw)
    if preview.get("raw") is not None:
        return False
    steps = preview.get("steps") or []
    if not steps:
        return False
    return not _plan_is_mutating(raw)


def _plan_summary(raw: str) -> str:
    preview = _plan_preview(raw)
    if preview.get("raw") is not None:
        return ""
    return str(preview.get("summary") or "").strip()


def _is_reviewable_proposal(raw: str) -> bool:
    return _plan_is_mutating(raw) or bool(_plan_summary(raw))


def _drop_research_steps(raw: str) -> str:
    """Strip READ/VALIDATE from a change plan so it can be shown for approval."""
    try:
        obj = parse_response(raw)
        validate_response(obj)
    except (ParseError, ValidationError):
        return raw
    data = obj.get("data") or {}
    steps = [
        s for s in (data.get("steps") or [])
        if str((s or {}).get("action") or "").upper() not in {"READ", "VALIDATE"}
    ]
    data["steps"] = steps
    obj["data"] = data
    return json.dumps(obj, ensure_ascii=False)


def _request_change_plan(
    *,
    task: str,
    root: Path,
    context: str,
    research_log: str,
    cfg: ConfigSnapshot,
    plan_cfg: ConfigSnapshot,
    bus: EventBus,
    cancel_event,
    plan_format,
    full_system_prefix: str,
    mcp_tools_text: str,
    exec_mode: str,
) -> str | None:
    change_raw = _llm_with_retry(
        plan_after_research_messages(
            task, str(root), context, research_log,
            enable_thinking=cfg.enable_thinking,
            system_prefix=full_system_prefix,
            mcp_tools=mcp_tools_text,
            execution_mode=exec_mode,
        ),
        plan_cfg, bus, "change_plan", cancel_event, plan_format,
    )
    if change_raw is None:
        return None
    original = change_raw
    change_raw = _drop_research_steps(change_raw)
    if _is_reviewable_proposal(change_raw):
        return change_raw
    py_logger.warning("Change plan was research-only — retrying without READ steps")
    retried = _llm_with_retry(
        plan_change_retry_messages(
            task, str(root), context, research_log, original,
            enable_thinking=cfg.enable_thinking,
            system_prefix=full_system_prefix,
            mcp_tools=mcp_tools_text,
            execution_mode=exec_mode,
        ),
        plan_cfg, bus, "change_plan_retry", cancel_event, plan_format,
    )
    if retried is None:
        return change_raw
    return _drop_research_steps(retried)


def _execute_plan_with_repair(
    *,
    orch: Orchestrator,
    plan_raw: str,
    task: str,
    root: Path,
    context: str,
    cfg: ConfigSnapshot,
    plan_cfg: ConfigSnapshot,
    bus: EventBus,
    cancel_event,
    plan_format,
    full_system_prefix: str,
    mcp_tools_text: str,
    exec_mode: str,
    make_orch,
) -> tuple[Orchestrator, str, bool]:
    """Run orch.run_plan with schema-repair retries.

    Returns (orch, plan_raw, abort). abort=True means run_agent should return
    False. FAILED is not abort — the caller runs error recovery.
    """
    plan_repair_attempt = 0
    while not orch.run_plan(plan_raw):
        if orch.state == Orchestrator.FAILED:
            break
        if orch.state != Orchestrator.ABORTED:
            py_logger.error(f"Execution FAILED — state: {orch.state}")
            return orch, plan_raw, True
        if plan_repair_attempt >= cfg.repair_retries:
            py_logger.error(f"Plan repair exhausted after {plan_repair_attempt} attempt(s)")
            return orch, plan_raw, True
        plan_repair_attempt += 1
        error_msg = _last_error_message(bus)
        bus.post(Event(kind=REPAIR_ATTEMPT, data={
            "response_type": "plan", "attempt": plan_repair_attempt,
            "max_attempts": cfg.repair_retries, "reason": error_msg,
        }))
        py_logger.warning(
            f"Plan repair attempt {plan_repair_attempt}/{cfg.repair_retries}: {error_msg}"
        )
        repaired = _llm_with_retry(
            plan_repair_messages(
                task, str(root), context, plan_raw, error_msg,
                enable_thinking=cfg.enable_thinking, system_prefix=full_system_prefix,
                mcp_tools=mcp_tools_text, execution_mode=exec_mode,
            ),
            plan_cfg, bus, "plan_repair", cancel_event, plan_format,
        )
        if repaired is None:
            return orch, plan_raw, True
        plan_raw = repaired
        # Schema errors abort before any step of THIS plan_raw ran. A prior
        # research plan on the same instance may already have executed; replacing
        # is still safe because research does not write files.
        orch = make_orch()
    return orch, plan_raw, False


def _rejected_response_format(error_msg: str) -> bool:
    """Best-effort detection of 'this model/server doesn't support
    response_format' from an LLMError message (see llm/client.py's HTTPError
    handling, which preserves the response body for this)."""
    lowered = error_msg.lower()
    return "response_format" in lowered or "json_schema" in lowered


def _is_context_overflow_error(error_msg: str) -> bool:
    """Prompt already larger than the loaded context — retries send the same payload."""
    lowered = error_msg.lower()
    if "finish_reason=length" in lowered:
        return True
    if "n_keep" in lowered and "n_ctx" in lowered:
        return True
    return "greater than the context length" in lowered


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
            if _is_context_overflow_error(msg):
                py_logger.warning(f"LLM context overflow (retrying won't help): {msg}")
                return None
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


def _last_exec_failure(bus: EventBus) -> tuple[str, str, str]:
    """Most recent EXEC_STEP_FAILED event's (action, path, reason) — fed into
    error_recovery_messages(). Distinct from _last_error_message(), which only
    sees schema/parse ERROR events and is blind to real execution failures."""
    failures = bus.by_kind(EXEC_STEP_FAILED)
    if not failures:
        return "", "", "unknown error"
    data = failures[-1].data
    return str(data.get("action", "")), str(data.get("path", "")), str(data.get("reason", ""))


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
) -> tuple[str, list[str]]:
    """Global + project canon + imported sources + prior-session memory +
    matching skills — see agent/context_layers.py. Returns (prefix, skill names).
    Empty prefix if context_layers is disabled or nothing was found."""
    canon_text  = load_canon(root, cfg, memory)
    catalog     = skills_catalog(root, cfg)
    skills      = select_skills(task, root, cfg)
    skills_text = skills_context(skills, cfg)
    index_text  = load_vault_index(cfg)
    skill_names = [s.name for s in skills]
    combined    = "\n\n".join(
        part for part in (canon_text, catalog, skills_text, index_text) if part
    )

    if canon_text or catalog or skills or index_text:
        bus.post(Event(kind=CONTEXT_LAYERS_LOADED, data={
            "canon_sources":   canon_sources(root, cfg),
            "skills_selected": skill_names,
            "total_bytes":     len(combined.encode("utf-8")),
        }))
    return combined, skill_names


def _session_end_summary(bus: EventBus) -> str:
    from events.event_types import SESSION_END
    for e in reversed(bus.all()):
        if e.kind == SESSION_END:
            return str((e.data or {}).get("summary") or "")
    return ""


def _describe_mcp_tools(registry: ToolRegistry, bus: EventBus) -> str:
    """Discover this run's configured MCP tools once (empty string, zero I/O,
    if cfg.mcp_servers is empty — see ToolRegistry.discover_mcp_tools) and
    render them for the plan prompt. Reuses the registry's own _mcp_pool, so
    a server actually called during execution doesn't pay a second
    subprocess-spawn cost."""
    discovered = registry.discover_mcp_tools()
    if not discovered:
        return ""
    bus.post(Event(kind=MCP_TOOLS_DISCOVERED, data={
        "servers": {name: [t.get("name") for t in tools] for name, tools in discovered.items()},
    }))
    return format_mcp_tools(discovered)


_SKIP_EVENT_KINDS = frozenset({
    LLM_CALL_START, LLM_CALL_END, REASONING_SUMMARY,
    CONTEXT_LAYERS_LOADED, CONTEXT_ENV_DETECTED, TOOL_CALL,
    STEP_START, MCP_TOOLS_DISCOVERED,
    PERMISSION_REQUEST, PERMISSION_RESOLVED,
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
                if is_absent_read(content) or is_sandbox_escape(content) or is_permission_denied(content):
                    skipped.append(path)
                else:
                    excerpts.append((path, content))
            else:
                if is_permission_denied(content):
                    skipped.append(path)
                    continue
                snippet = content if len(content) <= 400 else content[:400] + "…"
                lines.append(f"[{e.kind}] {tool} {path}: {snippet}")
            continue
        if e.kind == EXEC_STEP_FAILED:
            data = e.data or {}
            reason = str(data.get("reason") or "")
            if (
                is_permission_denied(reason)
                or (
                    data.get("action") == "READ"
                    and (is_absent_read(reason) or is_sandbox_escape(reason))
                )
            ):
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
            "## Skipped (guessed paths or not permitted, not defects)\n" + listed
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

    compress_cfg = dataclasses.replace(cfg, max_tokens=_COMPRESS_MAX_TOKENS)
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
        clf_cfg = dataclasses.replace(cfg, model=classifier, max_tokens=256)
        raw = _llm_with_retry(classify_messages(task), clf_cfg, bus, "classify", cancel_event)
        if raw:
            level = raw.strip().lower().split()[0] if raw.strip() else ""
            if level in model_map:
                chosen = model_map[level]
                py_logger.info(f"Routing: auto classified={level} → model={chosen}")
                return chosen
        py_logger.warning("Routing: classification failed, using default model")

    return cfg.model
