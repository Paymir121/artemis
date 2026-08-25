"""Cursor-style always-allow rules and permission-denial helpers.

Matching follows the same fnmatch convention as `.artemisignore`
(agent/runner.py::_is_ignored): case-insensitive on Windows, `*` matches
across slashes, and a pattern may match either the full path or the basename.
"""

import fnmatch


def rule_allows(
    rules: tuple | list,
    action: str,
    *,
    path: str | None = None,
    command: str | None = None,
    server: str | None = None,
    tool: str | None = None,
) -> bool:
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        if str(rule.get("action") or "") != action:
            continue
        if action in ("READ", "WRITE", "DELETE") and path is not None and "path_glob" in rule:
            if _path_matches(path, str(rule["path_glob"])):
                return True
        elif action == "RUN" and command is not None and "command_glob" in rule:
            if fnmatch.fnmatch(command, str(rule["command_glob"])):
                return True
        elif action == "MCP" and server is not None and "server" in rule:
            if fnmatch.fnmatch(server, str(rule["server"])) and fnmatch.fnmatch(
                tool or "", str(rule.get("tool", "*"))
            ):
                return True
    return False


def is_sandbox_escape(reason: str) -> bool:
    return "escapes project root" in reason.lower()


def is_permission_denied(reason: str) -> bool:
    return reason.lower().startswith("permission denied")


def _path_matches(path: str, glob: str) -> bool:
    npath = path.replace("\\", "/")
    nglob = glob.replace("\\", "/")
    if fnmatch.fnmatch(npath, nglob):
        return True
    return fnmatch.fnmatch(npath.split("/")[-1], nglob)
