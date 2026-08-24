from llm.prompts import (
    PLAN_JSON_SCHEMA, final_repair_messages, plan_repair_messages, response_format_for,
)


def test_plan_repair_messages_includes_previous_and_reason():
    msgs = plan_repair_messages(
        task="fix the bug", project_root="/proj", context="## tree",
        previous_raw='{"type": "plan"}', error="steps is required",
    )
    assert msgs[0]["role"] == "system"
    user = msgs[1]["content"]
    assert '{"type": "plan"}' in user
    assert "steps is required" in user
    assert "fix the bug" in user


def test_plan_repair_messages_truncates_huge_previous_response():
    huge = "x" * 10_000
    msgs = plan_repair_messages(
        task="t", project_root="/proj", context="", previous_raw=huge, error="bad",
    )
    user = msgs[1]["content"]
    assert len(user) < len(huge) + 1000
    assert "(truncated)" in user


def test_final_repair_messages_includes_files_written_and_reason():
    msgs = final_repair_messages(
        task="t", files_written=["a.py"], events_log="log", previous_raw='{"type":"final"}',
        error="files_written does not reflect actual execution",
    )
    user = msgs[1]["content"]
    assert '["a.py"]' in user
    assert "files_written does not reflect actual execution" in user


def test_response_format_for_shape():
    fmt = response_format_for(PLAN_JSON_SCHEMA, "plan")
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["name"] == "plan"
    assert fmt["json_schema"]["schema"] is PLAN_JSON_SCHEMA
