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
- files must be a non-empty list of relative paths (no leading /, no ..)
- Select only files genuinely relevant to the task — 3 to 20 files maximum
- Prefer entry points, modules directly mentioned in the task, and key interfaces
- If the task is a review, critique, or "what to improve": pick implementation source files, not only README / ARCHITECTURE / docs
- Do NOT select test files, lock files, or generated files unless the task explicitly involves them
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
- CRITICAL: if the user asked to create or modify files, you MUST include WRITE steps with complete file content. For those tasks a plan with only READ steps accomplishes nothing.
- WRITE steps MUST include "content" with the COMPLETE new file content (not a diff, not a fragment — the entire file)
- DELETE removes a file inside the project root (not a directory). Use it when the user asked to delete a file.
- READ, DELETE and VALIDATE steps must NOT include "content"
- affected_files is required when any step is WRITE; list every WRITE path
- All paths must be relative (no leading /, no ..)
- VALIDATE runs a Python compile check — use only for .py files after writing them
- Base your work on the actual project files provided in the user message
- Respond with ONLY the JSON object, nothing else
"""


FINAL_SYSTEM = """\
/nothink
You are Artemis. Code execution has completed. Respond with ONLY a valid JSON object. No explanation, no markdown.

Your response MUST match this schema exactly:
{
  "type": "final",
  "data": {
    "summary": "your answer for the user",
    "files_written": ["exact paths that were written — provided to you below"],
    "tests_ran": false,
    "tests_passed": null,
    "memory_updates": {}
  }
}

Rules:
- summary must be a non-empty string
- NEVER treat a skipped READ / file-not-found path as a finding or as the answer — those are guessed paths that do not exist, not gaps in the codebase
- if files_written is empty, summary must be a complete answer to the task, grounded in "## Files read" and the project context — name concrete paths and what you observed
- do not pad with generic advice (add tests, add logging, add error handling, add validation) unless you can point to a specific gap in this repo
- prefer a short bullet list of real findings over a paragraph of architecture slogans
- if files_written is non-empty, summary may be brief (one or two sentences) — the file list itself is the answer
- files_written MUST be exactly the list given to you — do not add, remove, or rename entries
- tests_ran must be false
- tests_passed must be null (because tests_ran is false)
- memory_updates must be {}
- Respond with ONLY the JSON object, nothing else
"""

# Same as FINAL_SYSTEM, except memory_updates may carry a freeform note for
# future runs in this session — used when the plan phase set
# memory_update_needed: true. The memory_updates JSON key/shape stays "{}"
# in FINAL_SYSTEM above when this isn't used, so default behavior is
# unchanged unless the plan explicitly asked for it.
FINAL_SYSTEM_WITH_MEMORY = """\
/nothink
You are Artemis. Code execution has completed. Respond with ONLY a valid JSON object. No explanation, no markdown.

Your response MUST match this schema exactly:
{
  "type": "final",
  "data": {
    "summary": "your answer for the user",
    "files_written": ["exact paths that were written — provided to you below"],
    "tests_ran": false,
    "tests_passed": null,
    "memory_updates": {"session.md": "optional short note for future runs in this session, or omit the key entirely"}
  }
}

Rules:
- summary must be a non-empty string
- NEVER treat a skipped READ / file-not-found path as a finding or as the answer — those are guessed paths that do not exist, not gaps in the codebase
- if files_written is empty, summary must be a complete answer to the task, grounded in "## Files read" and the project context — name concrete paths and what you observed
- do not pad with generic advice (add tests, add logging, add error handling, add validation) unless you can point to a specific gap in this repo
- prefer a short bullet list of real findings over a paragraph of architecture slogans
- if files_written is non-empty, summary may be brief (one or two sentences) — the file list itself is the answer
- files_written MUST be exactly the list given to you — do not add, remove, or rename entries
- tests_ran must be false
- tests_passed must be null (because tests_ran is false)
- memory_updates may optionally include {"session.md": "..."} — a short freeform note (facts, decisions, conventions) worth remembering for later runs in this same session. Only write something genuinely useful; otherwise use {}.
- Respond with ONLY the JSON object, nothing else
"""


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


def plan_messages(
    task: str,
    project_root: str,
    context: str = "",
    enable_thinking: bool = False,
    system_prefix: str = "",
) -> list[dict]:
    system = _apply_thinking(PLAN_SYSTEM, enable_thinking)
    if system_prefix:
        system = f"{system_prefix}\n\n{system}"
    user_content = f"Project root: {project_root}\n\n"
    if context:
        user_content += f"Project context:\n{context}\n\n"
    user_content += f"Task: {task}\n\nRespond with the JSON plan."
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]


def _final_system(memory_update_needed: bool) -> str:
    return FINAL_SYSTEM_WITH_MEMORY if memory_update_needed else FINAL_SYSTEM


def _final_user_content(task: str, files_written: list[str], events_log: str, context: str = "") -> str:
    parts = [f"Task was: {task}\n"]
    if context:
        parts.append(f"## Контекст проекта\n{context}")
    parts.append(f"Files actually written (use these exactly): {json.dumps(files_written)}")
    parts.append(f"Execution log:\n{events_log}")
    return "\n\n".join(parts)


def final_messages(
    task: str,
    files_written: list[str],
    events_log: str,
    context: str = "",
    memory_update_needed: bool = False,
    enable_thinking: bool = False,
) -> list[dict]:
    return [
        {"role": "system", "content": _apply_thinking(_final_system(memory_update_needed), enable_thinking)},
        {
            "role": "user",
            "content": (
                f"{_final_user_content(task, files_written, events_log, context)}\n\n"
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
) -> list[dict]:
    system = _apply_thinking(PLAN_SYSTEM, enable_thinking)
    if system_prefix:
        system = f"{system_prefix}\n\n{system}"
    user_content = f"Project root: {project_root}\n\n"
    if context:
        user_content += f"Project context:\n{context}\n\n"
    user_content += (
        f"Task: {task}\n\n"
        "Your previous response was rejected:\n"
        f"{_truncate_for_repair(previous_raw)}\n\n"
        "Rejection reason:\n"
        f"{error}\n\n"
        "Fix the response and reply with ONLY the corrected JSON plan."
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]


def final_repair_messages(
    task: str,
    files_written: list[str],
    events_log: str,
    previous_raw: str,
    error: str,
    context: str = "",
    memory_update_needed: bool = False,
    enable_thinking: bool = False,
) -> list[dict]:
    return [
        {"role": "system", "content": _apply_thinking(_final_system(memory_update_needed), enable_thinking)},
        {
            "role": "user",
            "content": (
                f"{_final_user_content(task, files_written, events_log, context)}\n\n"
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
                            "action":  {"enum": ["READ", "WRITE", "DELETE", "VALIDATE", "MCP"]},
                            "path":    {"type": "string"},
                            "content": {"type": "string"},
                            "server":  {"type": "string"},
                            "tool":    {"type": "string"},
                            "args":    {"type": "object"},
                        },
                        "required": ["action"],
                    },
                },
                "affected_files":       {"type": "array", "items": {"type": "string"}},
                "memory_update_needed": {"type": "boolean"},
            },
            "required": ["steps", "memory_update_needed"],
        },
    },
    "required": ["type", "data"],
}


def response_format_for(schema: dict, name: str) -> dict:
    """Build an OpenAI/LM-Studio-compatible response_format payload from a raw JSON Schema."""
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}
