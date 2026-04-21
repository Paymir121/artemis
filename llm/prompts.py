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
        "action": "VALIDATE",
        "path": "relative/path"
      }
    ],
    "affected_files": ["paths that WRITE steps will create/modify"],
    "memory_update_needed": false
  }
}

Rules:
- steps must not be empty
- CRITICAL: if the task requires creating or modifying any files, you MUST include WRITE steps with complete file content. A plan with only READ steps accomplishes nothing — READ is only for gathering context before writing.
- WRITE steps MUST include "content" with the COMPLETE new file content (not a diff, not a fragment — the entire file)
- READ and VALIDATE steps must NOT include "content"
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
    "summary": "one or two sentences describing what was accomplished",
    "files_written": ["exact paths that were written — provided to you below"],
    "tests_ran": false,
    "tests_passed": null,
    "memory_updates": {}
  }
}

Rules:
- summary must be a non-empty string
- files_written MUST be exactly the list given to you — do not add, remove, or rename entries
- tests_ran must be false
- tests_passed must be null (because tests_ran is false)
- memory_updates must be {}
- Respond with ONLY the JSON object, nothing else
"""


COMPRESS_SYSTEM = """\
/nothink
You are a concise summarizer. Summarize the following agent execution log.
Keep: all errors, all files written, all failed steps, final outcome.
Drop: verbose tool results, repetitive read operations.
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


def final_messages(task: str, files_written: list[str], events_log: str, enable_thinking: bool = False) -> list[dict]:
    return [
        {"role": "system", "content": _apply_thinking(FINAL_SYSTEM, enable_thinking)},
        {
            "role": "user",
            "content": (
                f"Task was: {task}\n\n"
                f"Files actually written (use these exactly): {json.dumps(files_written)}\n\n"
                f"Execution log:\n{events_log}\n\n"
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
