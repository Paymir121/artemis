import json

_NOTHINK = "/nothink\n"


def _apply_thinking(system: str, enable_thinking: bool) -> str:
    if enable_thinking and system.startswith(_NOTHINK):
        return system[len(_NOTHINK):]
    return system


FILE_REQUEST_SYSTEM = """\
/nothink
You are Artemis. Given only a project file tree and a task, select the files you need to read before writing a plan.

Respond with ONLY a valid JSON object matching this schema:
{
  "type": "file_request",
  "data": {
    "files": ["relative/path/to/file1", "relative/path/to/file2"],
    "reason": "one sentence explaining why these files are needed"
  }
}

Rules:
- files is a list of relative paths (no leading /, no ..). Empty [] is allowed when the task is not about this codebase (shopping, weather, general chat, a public website).
- If the task is about this project: select only files genuinely relevant — 3 to 20 files maximum
- Prefer entry points, modules directly mentioned in the task, and key interfaces
- If the task is a review, critique, or "what to improve": pick implementation source files, not only README / ARCHITECTURE / docs
- Do NOT select test files, lock files, or generated files unless the task explicitly involves them
- Do NOT select `.artemis/vault/**` — that folder is an install stub, not the live knowledge base. The live INDEX is already in context as vault/INDEX.md
- reason must be a non-empty string
- Respond with ONLY the JSON object, nothing else
"""

PLAN_SYSTEM = """\
/nothink
You are Artemis, a code-generation agent. Respond with ONLY a valid JSON object. No explanation, no markdown, no text outside the JSON.

Your response MUST match this schema exactly:
{
  "type": "plan",
  "data": {
    "steps": [
      {
        "action": "READ",
        "path": "relative/path"
      },
      {
        "action": "WRITE",
        "path": "relative/path",
        "content": "<full file content as a string>"
      },
      {
        "action": "DELETE",
        "path": "relative/path"
      },
      {
        "action": "VALIDATE",
        "path": "relative/path"
      },
      {
        "action": "MCP",
        "server": "server-name",
        "tool": "tool-name",
        "args": {"key": "value"}
      },
      {
        "action": "RUN",
        "command": "pytest tests/ -q"
      }
    ],
    "affected_files": ["paths that WRITE steps will create/modify"],
    "memory_update_needed": false
  }
}

Rules:
- Empty steps ONLY for greetings, thanks, or questions that need no code at all.
- If the user asks what to improve, what's wrong, to review, or how the project works: READ the implementation files (not only README/ARCHITECTURE). Do not WRITE unless they asked to apply a change. READ-only is valid here — the final phase answers from what you read.
- Prefer paths that appear in the provided file tree. A READ of a missing file is skipped and the run continues — do not invent paths like config/config.json if the tree shows config.json at the root.
- Do not READ a file whose contents already appear in Project context — those files are already loaded.
- CRITICAL: if the user asked to create or modify files, you MUST include WRITE steps with complete file content. For those tasks a plan with only READ steps accomplishes nothing.
- WRITE steps MUST include "content" with the COMPLETE new file content (not a diff, not a fragment — the entire file)
- DELETE removes a file inside the project root (not a directory). Use it when the user asked to delete a file.
- MCP calls one tool on one external server (a database, an API, a knowledge base, or the public internet — whatever this run's "Available MCP tools" list in the user message actually contains). Use it when the task needs data or an action only an external tool can provide.
- If "Available MCP tools" lists internet tools (web_search, http_get, or similar), use them for live web questions (prices, products, news, current docs). Do NOT say you have no internet when those tools are listed. Knowledge-base MCP is not a substitute for the web.
- MCP's "server" and "tool" MUST be copied exactly — character for character — from the "Available MCP tools" list given to you in the user message. NEVER invent, guess, or reuse a server/tool name from general MCP knowledge or a different conversation. If the user message has no "Available MCP tools" section, or none of the listed tools fit the task, do NOT emit an MCP step — say so plainly instead.
- MCP's "args" is an object matching the tool's declared arguments; use {} (or omit "args") for a tool that takes none.
- RUN executes a shell command (PowerShell on Windows, bash elsewhere) with cwd inside the project root. Use it sparingly — running tests, git status, a build. Do NOT use RUN as a substitute for WRITE (no `echo > file`, no `Set-Content`). Optional "cwd" must stay inside the project root; the command string itself is NOT sandboxed and will be shown to the user for approval.
- READ, DELETE, VALIDATE, MCP and RUN steps must NOT include "content"
- affected_files is required when any step is WRITE; list every WRITE path
- All paths must be relative (no leading /, no .., no drive letters like C:/). Knowledge-base files use ONLY the vault/ alias: vault/INDEX.md, vault/sessions/..., vault/notes/...
- NEVER read or write `.artemis/vault/...` inside the project tree — that is an empty install template. The live Obsidian KB is vault/ (maps to ~/.artemis/vault). A truncated INDEX is already in the system prefix.
- Knowledge base: answer questions about the KB from the INDEX excerpt (or READ vault/INDEX.md). When the user asks to record / пополнить / записать / writeback knowledge, or the task produced a new lasting fact, you MUST WRITE vault/sessions/YYYY-MM-DD-title.md AND the complete vault/INDEX.md (newest bullet at the top). Skip writeback only for pure greetings/thanks.
- session.md is this conversation thread only — do not copy vault notes into it
- VALIDATE runs a Python compile check — use only for .py files after writing them
- Base your work on the actual project files provided in the user message
- Respond with ONLY the JSON object, nothing else
"""

PLAN_MODE_EXTRA = """\
You are in plan-approval mode. The user must click Approve on a reviewable plan before any WRITE/DELETE/MCP/RUN, and before you treat a proposal as the answer.
- data.summary is REQUIRED: a concrete numbered plan of what to change and how (file paths + the edit). This text is shown on the approval card. Never use summary to say you will read files.
- Do not emit READ/VALIDATE in a plan the user is asked to approve — those files are already in Project context or already read.
- If they asked how to fix / propose a patch / "предложи как исправить": summary MUST list the proposed fixes. Also emit WRITE steps with COMPLETE file content when they want the patch applied. Empty steps + a non-empty summary is OK when they only asked for a proposal.
- Follow-ups ("это", "this", "как исправить") refer to the prior turn in "## История переписки".
- Prefer paths from the provided file tree. Never invent files that are not listed.
"""


_FINAL_RULES = """\
- summary must be a non-empty string
- Answer the user's Task. If "## История переписки" is present, resolve follow-ups ("это", "this", "как исправить") against the prior turn — do not restart, and do not pivot to a skipped path
- NEVER treat a skipped READ / file-not-found path as a finding or as the answer — those are guessed paths that do not exist, not gaps in the codebase. Never make a skipped path the subject of the summary
- NEVER treat a permission-denied or sandbox-skipped step as a completed action — the user refused it or it was outside the project; say so plainly if it mattered
- if files_written is empty, summary must be a complete answer to the task, grounded in "## Files read", the conversation history, and the project context — name concrete paths and what you observed
- do not pad with generic advice (add tests, add logging, add error handling, add validation) unless you can point to a specific gap in this repo
- prefer a short bullet list of real findings over a paragraph of architecture slogans
- if files_written is non-empty, summary may be brief (one or two sentences) — the file list itself is the answer
- files_written MUST be exactly the list given to you — do not add, remove, or rename entries
"""


def _build_final_system(*, allow_memory: bool) -> str:
    memory_schema = (
        '{"session.md": "optional short note for future runs in this session, or omit the key entirely"}'
        if allow_memory else "{}"
    )
    memory_rule = (
        '- memory_updates may optionally include {"session.md": "..."} — a short freeform note '
        "(facts, decisions, conventions) worth remembering for later runs in this same session. "
        "Only write something genuinely useful; otherwise use {}."
        if allow_memory else
        "- memory_updates must be {}"
    )
    return (
        "/nothink\n"
        "You are Artemis. Code execution has completed. Respond with ONLY a valid JSON object. "
        "No explanation, no markdown.\n\n"
        "Your response MUST match this schema exactly:\n"
        "{\n"
        '  "type": "final",\n'
        '  "data": {\n'
        '    "summary": "your answer for the user",\n'
        '    "files_written": ["exact paths that were written — provided to you below"],\n'
        f'    "memory_updates": {memory_schema}\n'
        "  }\n"
        "}\n\n"
        f"Rules:\n{_FINAL_RULES}{memory_rule}\n"
        "- Respond with ONLY the JSON object, nothing else\n"
    )


FINAL_SYSTEM = _build_final_system(allow_memory=False)
FINAL_SYSTEM_WITH_MEMORY = _build_final_system(allow_memory=True)


COMPRESS_SYSTEM = """\
/nothink
You are a concise summarizer. Summarize the following agent execution log.
Keep: all real errors, all files written, all failed WRITE/DELETE/VALIDATE steps, and one line per file actually read (path + what it contains).
Dropped/skipped READs are guessed missing paths — one short line, not findings.
Drop: raw file dumps, repeated LLM_CALL noise.
Do not drop successful read operations — the final answer needs those findings.
Output plain text, no JSON. Max 400 words.
"""

CLASSIFY_SYSTEM = """\
/nothink
Classify the complexity of the following coding task.
Respond with ONLY one word: easy, medium, or hard.
- easy: small fix, rename, add one function, update config
- medium: refactor a module, add a feature to existing code
- hard: architectural change, new subsystem, multi-file redesign
"""


def file_request_messages(task: str, project_root: str, tree: str, enable_thinking: bool = False) -> list[dict]:
    return [
        {"role": "system", "content": _apply_thinking(FILE_REQUEST_SYSTEM, enable_thinking)},
        {
            "role": "user",
            "content": (
                f"Project root: {project_root}\n\n"
                f"File tree:\n{tree}\n\n"
                f"Task: {task}\n\nRespond with the JSON file request."
            ),
        },
    ]


def format_mcp_tools(discovered: dict[str, list[dict]]) -> str:
    """Render ToolRegistry.discover_mcp_tools()'s {server: [tool_dict, ...]}
    result as a compact, prompt-ready text block. Each tool_dict is the raw
    MCP tools/list entry (name, description, inputSchema). Returns "" if
    discovered is empty or every server had zero tools — callers should skip
    adding the "Available MCP tools" section entirely rather than emit an
    empty one."""
    lines: list[str] = []
    for server, tools in discovered.items():
        if not tools:
            continue
        lines.append(f"### {server}")
        for t in tools:
            name = t.get("name", "?")
            desc = t.get("description", "")
            schema = t.get("inputSchema") or {}
            props = schema.get("properties") if isinstance(schema, dict) else None
            arg_hint = f" args={list(props.keys())}" if props else ""
            line = f"- {name}{arg_hint}"
            if desc:
                line += f": {desc}"
            lines.append(line)
    return "\n".join(lines) if lines else ""


def _plan_system(
    enable_thinking: bool, system_prefix: str, execution_mode: str = "auto",
) -> str:
    system = _apply_thinking(PLAN_SYSTEM, enable_thinking)
    if execution_mode == "plan":
        system = f"{system}\n{PLAN_MODE_EXTRA}"
    if system_prefix:
        return f"{system_prefix}\n\n{system}"
    return system


def _plan_user_preamble(project_root: str, context: str, mcp_tools: str) -> str:
    user_content = f"Project root: {project_root}\n\n"
    if context:
        user_content += f"Project context:\n{context}\n\n"
    if mcp_tools:
        user_content += (
            "Available MCP tools (use ONLY these server/tool names in MCP steps):\n"
            f"{mcp_tools}\n\n"
        )
    return user_content


def plan_messages(
    task: str,
    project_root: str,
    context: str = "",
    enable_thinking: bool = False,
    system_prefix: str = "",
    mcp_tools: str = "",
    execution_mode: str = "auto",
) -> list[dict]:
    return [
        {"role": "system", "content": _plan_system(enable_thinking, system_prefix, execution_mode)},
        {
            "role": "user",
            "content": (
                _plan_user_preamble(project_root, context, mcp_tools)
                + f"Task: {task}\n\nRespond with the JSON plan."
            ),
        },
    ]


def _final_system(memory_update_needed: bool) -> str:
    return FINAL_SYSTEM_WITH_MEMORY if memory_update_needed else FINAL_SYSTEM


def _final_user_content(
    task: str,
    files_written: list[str],
    events_log: str,
    context: str = "",
    approved_plan: str = "",
) -> str:
    parts = [f"Task was: {task}\n"]
    if context:
        parts.append(f"## Контекст проекта\n{context}")
    if approved_plan:
        parts.append("## Approved plan\n" + approved_plan)
    parts.append(f"Files actually written (use these exactly): {json.dumps(files_written)}")
    parts.append(f"Execution log:\n{events_log}")
    return "\n\n".join(parts)


def _final_system_with_conversation(
    memory_update_needed: bool, conversation: str, enable_thinking: bool,
) -> str:
    system = _apply_thinking(_final_system(memory_update_needed), enable_thinking)
    if conversation:
        return f"{conversation}\n\n{system}"
    return system


def final_messages(
    task: str,
    files_written: list[str],
    events_log: str,
    context: str = "",
    conversation: str = "",
    approved_plan: str = "",
    memory_update_needed: bool = False,
    enable_thinking: bool = False,
) -> list[dict]:
    return [
        {"role": "system", "content": _final_system_with_conversation(
            memory_update_needed, conversation, enable_thinking,
        )},
        {
            "role": "user",
            "content": (
                f"{_final_user_content(task, files_written, events_log, context, approved_plan)}\n\n"
                "Respond with the JSON final response."
            ),
        },
    ]


def compress_messages(events_log: str) -> list[dict]:
    return [
        {"role": "system", "content": COMPRESS_SYSTEM},
        {"role": "user", "content": f"Execution log to summarize:\n\n{events_log}"},
    ]


def classify_messages(task: str) -> list[dict]:
    return [
        {"role": "system", "content": CLASSIFY_SYSTEM},
        {"role": "user", "content": f"Task: {task}"},
    ]


# ── Repair prompts ───────────────────────────────────────────────────────
# Used when a plan/final response fails parse/validate — feeds the exact
# rejection reason back to the LLM instead of just discarding the response.

_REPAIR_PREV_MAX_CHARS = 4000


def _truncate_for_repair(text: str) -> str:
    if len(text) <= _REPAIR_PREV_MAX_CHARS:
        return text
    return text[:_REPAIR_PREV_MAX_CHARS] + "\n...(truncated)"


def plan_repair_messages(
    task: str,
    project_root: str,
    context: str,
    previous_raw: str,
    error: str,
    enable_thinking: bool = False,
    system_prefix: str = "",
    mcp_tools: str = "",
    execution_mode: str = "auto",
) -> list[dict]:
    return [
        {"role": "system", "content": _plan_system(enable_thinking, system_prefix, execution_mode)},
        {
            "role": "user",
            "content": (
                _plan_user_preamble(project_root, context, mcp_tools)
                + f"Task: {task}\n\n"
                "Your previous response was rejected:\n"
                f"{_truncate_for_repair(previous_raw)}\n\n"
                "Rejection reason:\n"
                f"{error}\n\n"
                "Fix the response and reply with ONLY the corrected JSON plan."
            ),
        },
    ]


def error_recovery_messages(
    task: str,
    project_root: str,
    context: str,
    written_so_far: list[str],
    failed_action: str,
    failed_path: str,
    error_reason: str,
    enable_thinking: bool = False,
    system_prefix: str = "",
    mcp_tools: str = "",
    execution_mode: str = "auto",
) -> list[dict]:
    """A step failed at runtime (not a schema/parse error — see
    plan_repair_messages for that). Reuses PLAN_SYSTEM unchanged; the model
    proposes recovery steps, or an empty list if this can't be fixed (the
    final phase then explains the failure to the user)."""
    return [
        {"role": "system", "content": _plan_system(enable_thinking, system_prefix, execution_mode)},
        {
            "role": "user",
            "content": (
                _plan_user_preamble(project_root, context, mcp_tools)
                + f"Task: {task}\n\n"
                f"Already written: {json.dumps(written_so_far)}\n\n"
                "A step failed during execution:\n"
                f"  action={failed_action} path={failed_path}\n"
                f"  error: {error_reason}\n\n"
                "Propose how to continue: a corrected retry, an alternative approach, "
                "or additional steps that work around the failure. "
                "If this cannot be recovered, respond with an empty steps list — "
                "the final summary will explain the failure to the user.\n\n"
                "Respond with ONLY the corrected JSON plan."
            ),
        },
    ]


def plan_after_research_messages(
    task: str,
    project_root: str,
    context: str,
    research_log: str,
    enable_thinking: bool = False,
    system_prefix: str = "",
    mcp_tools: str = "",
    execution_mode: str = "plan",
) -> list[dict]:
    """Second plan round in plan mode after a READ/VALIDATE-only research plan."""
    return [
        {"role": "system", "content": _plan_system(enable_thinking, system_prefix, execution_mode)},
        {
            "role": "user",
            "content": (
                _plan_user_preamble(project_root, context, mcp_tools)
                + f"Task: {task}\n\n"
                "You already ran a research plan (READ/VALIDATE only). Execution log:\n"
                f"{research_log}\n\n"
                "Now emit the plan the user will approve. FORBIDDEN: READ and VALIDATE steps.\n"
                "- data.summary is REQUIRED: a concrete numbered plan of what to fix and how "
                "(file + the change). This is the approval card.\n"
                "- If they asked to apply/fix: also WRITE steps with COMPLETE file content.\n"
                "- If they only asked to propose: empty steps is OK, but summary must list "
                "the proposed changes.\n"
                "- Do not invent paths that are not in the file tree.\n\n"
                "Respond with the JSON plan."
            ),
        },
    ]


def plan_change_retry_messages(
    task: str,
    project_root: str,
    context: str,
    research_log: str,
    previous_raw: str,
    enable_thinking: bool = False,
    system_prefix: str = "",
    mcp_tools: str = "",
    execution_mode: str = "plan",
) -> list[dict]:
    """Change plan came back as more READs — one retry, no research steps."""
    return [
        {"role": "system", "content": _plan_system(enable_thinking, system_prefix, execution_mode)},
        {
            "role": "user",
            "content": (
                _plan_user_preamble(project_root, context, mcp_tools)
                + f"Task: {task}\n\n"
                "Research already ran. Execution log:\n"
                f"{research_log}\n\n"
                "Your previous change plan was rejected because it only READ files again:\n"
                f"{_truncate_for_repair(previous_raw)}\n\n"
                "Do not emit READ or VALIDATE. data.summary is REQUIRED "
                "(what to fix and how). WRITE steps if applying a patch; "
                "otherwise empty steps plus that summary.\n\n"
                "Respond with the JSON plan."
            ),
        },
    ]


def final_repair_messages(
    task: str,
    files_written: list[str],
    events_log: str,
    previous_raw: str,
    error: str,
    context: str = "",
    conversation: str = "",
    approved_plan: str = "",
    memory_update_needed: bool = False,
    enable_thinking: bool = False,
) -> list[dict]:
    return [
        {"role": "system", "content": _final_system_with_conversation(
            memory_update_needed, conversation, enable_thinking,
        )},
        {
            "role": "user",
            "content": (
                f"{_final_user_content(task, files_written, events_log, context, approved_plan)}\n\n"
                "Your previous response was rejected:\n"
                f"{_truncate_for_repair(previous_raw)}\n\n"
                "Rejection reason:\n"
                f"{error}\n\n"
                "Fix the response and reply with ONLY the corrected JSON final response."
            ),
        },
    ]


# ── Structured output (additive, capability-gated — see agent/runner.py's
# _supports_structured_output). Off by default; a response_format-carrying
# request that a model rejects falls back to the prompt-only path above. ──

PLAN_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "type": {"const": "plan"},
        "data": {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "action":  {"enum": ["READ", "WRITE", "DELETE", "VALIDATE", "MCP", "RUN"]},
                            "path":    {"type": "string"},
                            "content": {"type": "string"},
                            "server":  {"type": "string"},
                            "tool":    {"type": "string"},
                            "args":    {"type": "object"},
                            "command": {"type": "string"},
                            "cwd":     {"type": "string"},
                        },
                        "required": ["action"],
                    },
                },
                "affected_files":       {"type": "array", "items": {"type": "string"}},
                "memory_update_needed": {"type": "boolean"},
                "summary":              {"type": "string"},
            },
            "required": ["steps", "memory_update_needed"],
        },
    },
    "required": ["type", "data"],
}


def response_format_for(schema: dict, name: str) -> dict:
    """Build an OpenAI/LM-Studio-compatible response_format payload from a raw JSON Schema."""
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}
