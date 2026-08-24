from llm.prompts import (
    FINAL_SYSTEM, FINAL_SYSTEM_WITH_MEMORY, final_messages, final_repair_messages,
)


def test_final_messages_default_uses_empty_memory_updates_prompt():
    msgs = final_messages(task="t", files_written=[], events_log="log")
    assert msgs[0]["content"] == FINAL_SYSTEM
    assert "memory_updates must be {}" in msgs[0]["content"]


def test_final_messages_memory_update_needed_switches_system_prompt():
    msgs = final_messages(
        task="t", files_written=[], events_log="log", memory_update_needed=True,
    )
    assert msgs[0]["content"] == FINAL_SYSTEM_WITH_MEMORY
    assert "session.md" in msgs[0]["content"]
    assert "memory_updates must be {}" not in msgs[0]["content"]


def test_final_messages_includes_project_context_block():
    msgs = final_messages(
        task="what is this project",
        files_written=[],
        events_log="(empty)",
        context="## README\nArtemis is an LLM agent.",
    )
    user = msgs[1]["content"]
    assert "## Контекст проекта" in user
    assert "Artemis is an LLM agent." in user
    assert "what is this project" in user


def test_final_messages_omits_context_block_when_empty():
    msgs = final_messages(task="t", files_written=["a.py"], events_log="log")
    assert "## Контекст проекта" not in msgs[1]["content"]


def test_final_system_summary_rule_is_full_answer_when_no_files():
    assert "grounded in" in FINAL_SYSTEM
    assert "## Files read" in FINAL_SYSTEM
    assert "skipped READ" in FINAL_SYSTEM
    assert "generic advice" in FINAL_SYSTEM
    assert "one or two sentences" in FINAL_SYSTEM  # still allowed when files were written


def test_final_repair_messages_forward_context_and_memory_flag():
    msgs = final_repair_messages(
        task="t", files_written=[], events_log="log",
        previous_raw='{"type":"final"}', error="bad",
        context="## tree", memory_update_needed=True,
    )
    assert msgs[0]["content"] == FINAL_SYSTEM_WITH_MEMORY
    assert "## Контекст проекта" in msgs[1]["content"]
    assert "## tree" in msgs[1]["content"]
