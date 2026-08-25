from llm.prompts import COMPRESS_SYSTEM, FILE_REQUEST_SYSTEM, PLAN_SYSTEM


def test_plan_system_allows_read_only_for_review_questions():
    assert "READ-only is valid" in PLAN_SYSTEM
    assert "Empty steps ONLY for greetings" in PLAN_SYSTEM
    assert "A READ of a missing file is skipped" in PLAN_SYSTEM
    assert "already appear in Project context" in PLAN_SYSTEM
    assert "A plan with only READ steps accomplishes nothing — READ is only for gathering context" not in PLAN_SYSTEM


def test_file_request_allows_empty_when_not_about_repo():
    assert "Empty [] is allowed" in FILE_REQUEST_SYSTEM


def test_compress_keeps_read_findings():
    assert "one line per file actually read" in COMPRESS_SYSTEM
    assert "Do not drop successful read operations" in COMPRESS_SYSTEM
    assert "not findings" in COMPRESS_SYSTEM


def test_plan_system_documents_mcp_action():
    assert '"action": "MCP"' in PLAN_SYSTEM
    assert "copied exactly" in PLAN_SYSTEM
    assert "NEVER invent" in PLAN_SYSTEM
    assert "web_search" in PLAN_SYSTEM
    assert "Do NOT say you have no internet" in PLAN_SYSTEM


def test_plan_system_documents_vault_alias():
    assert "vault/INDEX.md" in PLAN_SYSTEM
    assert ".artemis/vault" in PLAN_SYSTEM
    assert "MUST WRITE" in PLAN_SYSTEM


def test_file_request_skips_stub_vault():
    from llm.prompts import FILE_REQUEST_SYSTEM
    assert ".artemis/vault" in FILE_REQUEST_SYSTEM


def test_plan_messages_adds_plan_mode_rules():
    from llm.prompts import PLAN_MODE_EXTRA, plan_messages

    auto = plan_messages("task", "/root")
    assert PLAN_MODE_EXTRA not in auto[0]["content"]
    plan = plan_messages("task", "/root", execution_mode="plan")
    assert PLAN_MODE_EXTRA in plan[0]["content"]
    assert "plan-approval mode" in plan[0]["content"]


def test_plan_after_research_asks_for_write_plan():
    from llm.prompts import plan_after_research_messages

    msgs = plan_after_research_messages(
        task="предложи как это исправить",
        project_root="/root",
        context="## a.py",
        research_log="## Files read\n### a.py\nprint(1)",
    )
    user = msgs[1]["content"]
    assert "research plan" in user
    assert "FORBIDDEN: READ" in user
    assert "data.summary is REQUIRED" in user
    assert "WRITE steps" in user
    assert "предложи как это исправить" in user
    assert "plan-approval mode" in msgs[0]["content"]


def test_plan_change_retry_forbids_read():
    from llm.prompts import plan_change_retry_messages

    msgs = plan_change_retry_messages(
        task="t", project_root="/root", context="ctx",
        research_log="log", previous_raw='{"type":"plan"}',
    )
    user = msgs[1]["content"]
    assert "only READ files again" in user
    assert "Do not emit READ" in user
    assert "data.summary is REQUIRED" in user

