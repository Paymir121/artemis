from unittest.mock import MagicMock

from core.context_budget import ContextBudget
from tools.registry import ToolRegistry


def _registry(servers=None) -> ToolRegistry:
    return ToolRegistry(mcp_servers=servers or [{"name": "s1", "command": ["x"], "enabled": True}])


def test_dispatch_mcp_uses_pool_and_returns_result(sandbox):
    registry = _registry()
    fake_client = MagicMock()
    fake_client.call_tool.return_value = "result text"
    registry._mcp_pool.get = MagicMock(return_value=fake_client)

    result = registry.dispatch(
        "use_mcp_tool", {"server": "s1", "tool": "t", "args": {"a": 1}},
        sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is True
    assert result.content == "result text"
    registry._mcp_pool.get.assert_called_once_with("s1")
    fake_client.call_tool.assert_called_once_with("t", {"a": 1})


def test_dispatch_mcp_unknown_server_does_not_touch_pool(sandbox):
    registry = _registry(servers=[])
    registry._mcp_pool.get = MagicMock()

    result = registry.dispatch(
        "use_mcp_tool", {"server": "missing", "tool": "t", "args": {}},
        sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is False
    assert "not configured" in result.content
    registry._mcp_pool.get.assert_not_called()


def test_dispatch_mcp_error_becomes_failed_result(sandbox):
    from tools.mcp_client import McpError

    registry = _registry()
    registry._mcp_pool.get = MagicMock(side_effect=McpError("boom"))

    result = registry.dispatch(
        "use_mcp_tool", {"server": "s1", "tool": "t", "args": {}},
        sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is False
    assert "boom" in result.content


def test_registry_close_delegates_to_pool():
    registry = _registry(servers=[])
    registry._mcp_pool.close = MagicMock()
    registry.close()
    registry._mcp_pool.close.assert_called_once()
