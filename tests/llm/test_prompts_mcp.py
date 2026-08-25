from llm.prompts import error_recovery_messages, format_mcp_tools, plan_messages, plan_repair_messages


def test_format_mcp_tools_renders_server_and_tool_names():
    discovered = {
        "dsinvent-sqlite": [
            {"name": "query", "description": "Run a SQL query", "inputSchema": {"properties": {"sql": {}}}},
        ],
    }
    text = format_mcp_tools(discovered)
    assert "dsinvent-sqlite" in text
    assert "query" in text
    assert "sql" in text
    assert "Run a SQL query" in text


def test_format_mcp_tools_empty_dict_returns_empty_string():
    assert format_mcp_tools({}) == ""


def test_format_mcp_tools_skips_servers_with_no_tools():
    assert format_mcp_tools({"s1": []}) == ""


def test_plan_messages_includes_mcp_tools_when_given():
    msgs = plan_messages("task", "/root", context="ctx", mcp_tools="### s1\n- t1: desc")
    user = msgs[1]["content"]
    assert "Available MCP tools" in user
    assert "### s1" in user


def test_plan_messages_omits_mcp_section_when_empty():
    msgs = plan_messages("task", "/root", context="ctx")
    assert "Available MCP tools" not in msgs[1]["content"]


def test_plan_repair_messages_includes_mcp_tools_when_given():
    msgs = plan_repair_messages(
        task="t", project_root="/root", context="ctx", previous_raw="prev", error="err",
        mcp_tools="### s1\n- t1",
    )
    assert "Available MCP tools" in msgs[1]["content"]


def test_error_recovery_messages_includes_mcp_tools_when_given():
    msgs = error_recovery_messages(
        task="t", project_root="/root", context="ctx", written_so_far=[],
        failed_action="MCP", failed_path="tool", error_reason="boom",
        mcp_tools="### s1\n- t1",
    )
    assert "Available MCP tools" in msgs[1]["content"]
