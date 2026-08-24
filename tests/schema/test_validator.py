import pytest

from schema.validator import ValidationError, validate_response


def _plan(steps, affected_files=None, memory_update_needed=False):
    data = {"steps": steps, "memory_update_needed": memory_update_needed}
    if affected_files is not None:
        data["affected_files"] = affected_files
    return {"type": "plan", "data": data}


def _final(**overrides):
    data = {
        "summary": "did the thing",
        "tests_ran": False,
        "tests_passed": None,
        "files_written": [],
        "memory_updates": {},
    }
    data.update(overrides)
    return {"type": "final", "data": data}


class TestPlan:
    def test_valid_read_only_plan(self):
        validate_response(_plan([{"action": "READ", "path": "a.py"}]))

    def test_write_requires_content(self):
        with pytest.raises(ValidationError, match="content is required"):
            validate_response(_plan([{"action": "WRITE", "path": "a.py"}]))

    def test_write_content_must_be_string(self):
        with pytest.raises(ValidationError, match="must be a string"):
            validate_response(_plan([{"action": "WRITE", "path": "a.py", "content": 123}]))

    def test_write_requires_affected_files(self):
        with pytest.raises(ValidationError, match="affected_files required"):
            validate_response(_plan([{"action": "WRITE", "path": "a.py", "content": "x"}]))

    def test_write_with_affected_files_ok(self):
        validate_response(_plan(
            [{"action": "WRITE", "path": "a.py", "content": "x"}],
            affected_files=["a.py"],
        ))

    def test_read_only_plan_does_not_require_affected_files(self):
        validate_response(_plan([{"action": "READ", "path": "a.py"}], affected_files=None))

    def test_unknown_action_rejected(self):
        with pytest.raises(ValidationError, match="not in"):
            validate_response(_plan([{"action": "BOGUS", "path": "a.py"}]))

    def test_delete_action_ok(self):
        validate_response(_plan([{"action": "DELETE", "path": "notes.txt"}]))

    def test_missing_memory_update_needed(self):
        plan = _plan([{"action": "READ", "path": "a.py"}])
        del plan["data"]["memory_update_needed"]
        with pytest.raises(ValidationError, match="memory_update_needed"):
            validate_response(plan)

    def test_mcp_requires_server_and_tool(self):
        with pytest.raises(ValidationError, match="server"):
            validate_response(_plan([{"action": "MCP", "tool": "search"}]))

    def test_mcp_valid_defaults_path_to_tool(self):
        plan = _plan([{"action": "MCP", "server": "s", "tool": "search"}])
        validate_response(plan)
        assert plan["data"]["steps"][0]["path"] == "search"

    def test_mcp_args_must_be_object(self):
        with pytest.raises(ValidationError, match="args must be an object"):
            validate_response(_plan([{"action": "MCP", "server": "s", "tool": "t", "args": []}]))

    def test_non_mcp_step_requires_path(self):
        with pytest.raises(ValidationError, match="path"):
            validate_response(_plan([{"action": "READ"}]))

    def test_step_must_be_object(self):
        with pytest.raises(ValidationError, match="must be an object"):
            validate_response(_plan(["not-a-dict"]))


class TestFinal:
    def test_valid_no_tests(self):
        validate_response(_final())

    def test_tests_passed_must_be_null_when_not_ran(self):
        with pytest.raises(ValidationError, match="must be null"):
            validate_response(_final(tests_ran=False, tests_passed=True))

    def test_tests_passed_must_be_bool_when_ran(self):
        with pytest.raises(ValidationError, match="must be boolean"):
            validate_response(_final(tests_ran=True, tests_passed=None))

    def test_tests_ran_true_with_bool_passed_ok(self):
        validate_response(_final(tests_ran=True, tests_passed=False))

    def test_files_written_must_be_list(self):
        with pytest.raises(ValidationError, match="files_written must be a list"):
            validate_response(_final(files_written="a.py"))

    def test_memory_updates_must_be_object(self):
        with pytest.raises(ValidationError, match="memory_updates must be an object"):
            validate_response(_final(memory_updates=[]))

    def test_summary_required(self):
        final = _final()
        del final["data"]["summary"]
        with pytest.raises(ValidationError, match="summary"):
            validate_response(final)


class TestFileRequest:
    def _fr(self, files, reason="because"):
        return {"type": "file_request", "data": {"files": files, "reason": reason}}

    def test_valid(self):
        validate_response(self._fr(["a.py", "b/c.py"]))

    def test_empty_files_rejected(self):
        with pytest.raises(ValidationError, match="must not be empty"):
            validate_response(self._fr([]))

    def test_absolute_path_rejected(self):
        with pytest.raises(ValidationError, match="relative path"):
            validate_response(self._fr(["/etc/passwd"]))

    def test_parent_traversal_rejected(self):
        with pytest.raises(ValidationError, match="relative path"):
            validate_response(self._fr(["../secret.txt"]))

    def test_reason_required(self):
        with pytest.raises(ValidationError, match="reason"):
            validate_response(self._fr(["a.py"], reason=""))


class TestTopLevel:
    def test_unknown_type_rejected(self):
        with pytest.raises(ValidationError, match="unknown type"):
            validate_response({"type": "bogus", "data": {}})

    def test_type_required(self):
        with pytest.raises(ValidationError, match="type"):
            validate_response({"data": {}})
