from schema.parser import ParseError

ALLOWED_ACTIONS = {"READ", "WRITE", "VALIDATE", "MCP"}


class ValidationError(Exception):
    pass


def validate_response(obj: dict) -> None:
    _require_nonempty_string(obj, "type")
    response_type = obj["type"]

    if response_type == "plan":
        _validate_plan(obj)
    elif response_type == "final":
        _validate_final(obj)
    elif response_type == "tool":
        _validate_tool(obj)
    elif response_type == "file_request":
        _validate_file_request(obj)
    else:
        raise ValidationError(f"unknown type: '{response_type}'")


def _validate_plan(obj: dict) -> None:
    data = _require_dict(obj, "data")
    steps = _require_list(data, "steps")

    if len(steps) == 0:
        raise ValidationError("plan.data.steps must not be empty")

    has_write = False
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ValidationError(f"steps[{i}] must be an object")
        _require_nonempty_string(step, "action", context=f"steps[{i}]")
        action = step["action"]
        if action not in ALLOWED_ACTIONS:
            raise ValidationError(
                f"steps[{i}].action '{action}' not in {ALLOWED_ACTIONS}"
            )
        if action == "MCP":
            _require_nonempty_string(step, "server", context=f"steps[{i}]")
            _require_nonempty_string(step, "tool",   context=f"steps[{i}]")
            if "args" in step and not isinstance(step["args"], dict):
                raise ValidationError(f"steps[{i}].args must be an object")
            if "path" not in step:
                step["path"] = step.get("tool", "mcp")
        else:
            _require_nonempty_string(step, "path", context=f"steps[{i}]")
        if action == "WRITE":
            has_write = True
            if "content" not in step:
                raise ValidationError(f"steps[{i}].content is required for WRITE action")
            if not isinstance(step["content"], str):
                raise ValidationError(f"steps[{i}].content must be a string")

    if has_write:
        affected = data.get("affected_files")
        if not isinstance(affected, list) or len(affected) == 0:
            raise ValidationError(
                "plan.data.affected_files required when WRITE step exists"
            )

    if "memory_update_needed" not in data:
        raise ValidationError("plan.data.memory_update_needed is required")
    if not isinstance(data["memory_update_needed"], bool):
        raise ValidationError("plan.data.memory_update_needed must be boolean")


def _validate_final(obj: dict) -> None:
    data = _require_dict(obj, "data")
    _require_nonempty_string(data, "summary", context="data")

    if "tests_ran" not in data:
        raise ValidationError("final.data.tests_ran is required")
    tests_ran = data["tests_ran"]
    if not isinstance(tests_ran, bool):
        raise ValidationError("final.data.tests_ran must be boolean")

    if "tests_passed" not in data:
        raise ValidationError("final.data.tests_passed is required")
    tests_passed = data["tests_passed"]

    if not tests_ran:
        if tests_passed is not None:
            raise ValidationError(
                "final.data.tests_passed must be null when tests_ran is false"
            )
    else:
        if not isinstance(tests_passed, bool):
            raise ValidationError(
                "final.data.tests_passed must be boolean when tests_ran is true"
            )

    if "files_written" not in data:
        raise ValidationError("final.data.files_written is required")
    if not isinstance(data["files_written"], list):
        raise ValidationError("final.data.files_written must be a list")

    if "memory_updates" not in data:
        raise ValidationError("final.data.memory_updates is required")
    if not isinstance(data["memory_updates"], dict):
        raise ValidationError("final.data.memory_updates must be an object")


def _validate_file_request(obj: dict) -> None:
    data = _require_dict(obj, "data")
    files = _require_list(data, "files")
    if len(files) == 0:
        raise ValidationError("file_request.data.files must not be empty")
    for i, f in enumerate(files):
        if not isinstance(f, str) or not f.strip():
            raise ValidationError(f"file_request.data.files[{i}] must be a non-empty string")
        if f.startswith("/") or f.startswith(".."):
            raise ValidationError(f"file_request.data.files[{i}] must be a relative path")
    _require_nonempty_string(data, "reason", context="data")


def _validate_tool(obj: dict) -> None:
    data = _require_dict(obj, "data")
    _require_nonempty_string(data, "name", context="data")
    if "args" not in data:
        raise ValidationError("tool.data.args is required")
    if not isinstance(data["args"], dict):
        raise ValidationError("tool.data.args must be an object")


def _require_dict(obj: dict, key: str, context: str = "root") -> dict:
    if key not in obj:
        raise ValidationError(f"{context}.{key} is required")
    val = obj[key]
    if not isinstance(val, dict):
        raise ValidationError(f"{context}.{key} must be an object")
    return val


def _require_list(obj: dict, key: str, context: str = "data") -> list:
    if key not in obj:
        raise ValidationError(f"{context}.{key} is required")
    val = obj[key]
    if not isinstance(val, list):
        raise ValidationError(f"{context}.{key} must be a list")
    return val


def _require_nonempty_string(obj: dict, key: str, context: str = "root") -> None:
    if key not in obj:
        raise ValidationError(f"{context}.{key} is required")
    val = obj[key]
    if not isinstance(val, str):
        raise ValidationError(f"{context}.{key} must be a string")
    if val.strip() == "":
        raise ValidationError(f"{context}.{key} must not be empty")
