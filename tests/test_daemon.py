"""Tests for the daemon command processing logic."""

import asyncio
import json

import pytest
from unittest.mock import AsyncMock, MagicMock

from colab_cli.daemon import ColabDaemon, _build_colab_url, _format_result


# ------------------------------------------------------------------
# _format_result
# ------------------------------------------------------------------


class TestFormatResult:
    def test_string(self):
        assert _format_result("hello") == "hello"

    def test_call_tool_result(self):
        item = MagicMock()
        item.text = '{"output": 42}'
        result = MagicMock()
        result.content = [item]
        assert _format_result(result) == '{"output": 42}'

    def test_multi_content(self):
        a = MagicMock()
        a.text = "line1"
        b = MagicMock()
        b.text = "line2"
        result = MagicMock()
        result.content = [a, b]
        assert _format_result(result) == "line1\nline2"

    def test_binary_content(self):
        item = MagicMock(spec=["data", "mimeType"])
        item.data = b"..."
        item.mimeType = "image/png"
        del item.text
        result = MagicMock()
        result.content = [item]
        assert "[binary: image/png]" in _format_result(result)

    def test_other(self):
        assert _format_result(42) == "42"


# ------------------------------------------------------------------
# _build_colab_url
# ------------------------------------------------------------------


class TestBuildColabUrl:
    def test_scratch(self):
        url = _build_colab_url(None, "tok", 9999)
        assert "empty.ipynb" in url
        assert "mcpProxyToken=tok" in url
        assert "mcpProxyPort=9999" in url

    def test_drive_file_id(self):
        url = _build_colab_url("1ABC123", "tok", 8888)
        assert url.startswith("https://colab.research.google.com/drive/1ABC123")
        assert "mcpProxyToken=tok" in url

    def test_full_url(self):
        nb = "https://colab.research.google.com/drive/1XYZ"
        url = _build_colab_url(nb, "tok", 7777)
        assert url.startswith(nb)
        assert "#mcpProxyToken=tok&mcpProxyPort=7777" in url

    def test_url_with_existing_fragment(self):
        nb = "https://colab.research.google.com/drive/1XYZ#scrollTo=cell1"
        url = _build_colab_url(nb, "tok", 7777)
        assert "scrollTo=cell1" in url
        assert "mcpProxyToken=tok" in url

    def test_create_new(self):
        nb = "https://colab.research.google.com/#create=true"
        url = _build_colab_url(nb, "tok", 6666)
        assert "create=true" in url
        assert "mcpProxyToken=tok" in url


# ------------------------------------------------------------------
# Helpers for building mocks
# ------------------------------------------------------------------


def _mock_call_result(text: str):
    """Build a mock CallToolResult with a single TextContent."""
    item = MagicMock()
    item.text = text
    result = MagicMock()
    result.content = [item]
    return result


def _make_tool(name, description="", input_schema=None):
    t = MagicMock()
    t.name = name
    t.description = description
    t.inputSchema = input_schema or {}
    return t


# ------------------------------------------------------------------
# Daemon command processing
# ------------------------------------------------------------------


class TestDaemonProcessCommand:
    @pytest.fixture
    def daemon(self):
        d = ColabDaemon()
        d.session = AsyncMock()
        d.connected = True
        d._session_lock = asyncio.Lock()

        # list_tools returns proper ListToolsResult-like object
        tools_result = MagicMock()
        tools_result.tools = [
            _make_tool("add_code_cell", "Add a code cell"),
            _make_tool("run_code_cell", "Run a code cell"),
            _make_tool("get_cells", "Get cells"),
            _make_tool("delete_cell", "Delete a cell"),
        ]
        d.session.list_tools = AsyncMock(return_value=tools_result)

        # Default call_tool returns simple text
        d.session.call_tool = AsyncMock(
            return_value=_mock_call_result("ok")
        )
        return d

    @pytest.mark.asyncio
    async def test_status(self, daemon):
        result = await daemon._process_command({"action": "status"})
        assert result["ok"]
        assert result["status"] == "connected"
        assert result["tools"] == 4

    @pytest.mark.asyncio
    async def test_tools(self, daemon):
        result = await daemon._process_command({"action": "tools"})
        assert result["ok"]
        assert len(result["tools"]) == 4
        assert result["tools"][0]["name"] == "add_code_cell"

    @pytest.mark.asyncio
    async def test_call_tool(self, daemon):
        daemon.session.call_tool = AsyncMock(
            return_value=_mock_call_result("42")
        )
        result = await daemon._process_command(
            {"action": "call", "tool": "get_cells", "args": {}}
        )
        assert result["ok"]
        assert result["result"] == "42"
        daemon.session.call_tool.assert_called_once_with("get_cells", {})

    @pytest.mark.asyncio
    async def test_call_missing_tool_name(self, daemon):
        result = await daemon._process_command({"action": "call", "args": {}})
        assert not result["ok"]
        assert "Missing tool name" in result["error"]

    @pytest.mark.asyncio
    async def test_call_not_connected(self, daemon):
        daemon.session = None
        daemon.connected = False
        daemon.wss = None
        result = await daemon._process_command(
            {"action": "call", "tool": "get_cells", "args": {}}
        )
        assert not result["ok"]
        assert "Not connected" in result["error"]

    @pytest.mark.asyncio
    async def test_exec(self, daemon):
        """exec should add_code_cell → run_code_cell → delete_cell."""
        cells_json = '{"cells": [{"id": "c1"}]}'
        add_json = '{"newCellId": "tmp123"}'
        run_json = '{"outputs": [{"output_type": "stream", "text": ["hello\\n"]}]}'

        daemon.session.call_tool = AsyncMock(
            side_effect=[
                _mock_call_result(cells_json),   # get_cells
                _mock_call_result(add_json),      # add_code_cell
                _mock_call_result(run_json),      # run_code_cell
                _mock_call_result(""),             # delete_cell
            ]
        )

        result = await daemon._process_command(
            {"action": "exec", "code": "print('hello')"}
        )
        assert result["ok"]
        assert "hello" in result["result"]

        # Verify the sequence of calls
        calls = daemon.session.call_tool.call_args_list
        assert calls[0].args[0] == "get_cells"
        assert calls[1].args[0] == "add_code_cell"
        assert calls[1].args[1]["code"] == "print('hello')"
        assert calls[1].args[1]["cellIndex"] == 1  # after existing cell
        assert calls[2].args[0] == "run_code_cell"
        assert calls[2].args[1]["cellId"] == "tmp123"
        assert calls[3].args[0] == "delete_cell"
        assert calls[3].args[1]["cellId"] == "tmp123"

    @pytest.mark.asyncio
    async def test_exec_no_code(self, daemon):
        result = await daemon._process_command({"action": "exec", "code": ""})
        assert not result["ok"]
        assert "No code" in result["error"]

    @pytest.mark.asyncio
    async def test_exec_cleanup_on_error(self, daemon):
        """Temp cell should be deleted even if run_code_cell fails."""
        daemon.session.call_tool = AsyncMock(
            side_effect=[
                _mock_call_result('{"cells": []}'),      # get_cells
                _mock_call_result('{"newCellId": "t1"}'), # add_code_cell
                RuntimeError("kernel died"),               # run_code_cell
                _mock_call_result(""),                     # delete_cell
            ]
        )
        result = await daemon._process_command(
            {"action": "exec", "code": "boom"}
        )
        assert not result["ok"]
        assert "kernel died" in result["error"]
        # delete_cell still called in finally
        calls = daemon.session.call_tool.call_args_list
        assert calls[-1].args[0] == "delete_cell"

    @pytest.mark.asyncio
    async def test_call_tool_error(self, daemon):
        daemon.session.call_tool = AsyncMock(side_effect=RuntimeError("boom"))
        result = await daemon._process_command(
            {"action": "call", "tool": "get_cells", "args": {}}
        )
        assert not result["ok"]
        assert "boom" in result["error"]

    @pytest.mark.asyncio
    async def test_unknown_action(self, daemon):
        result = await daemon._process_command({"action": "bogus"})
        assert not result["ok"]
        assert "Unknown action" in result["error"]


# ------------------------------------------------------------------
# TCP round-trip
# ------------------------------------------------------------------


class TestDaemonIPC:
    @pytest.mark.asyncio
    async def test_tcp_round_trip(self):
        daemon = ColabDaemon()
        daemon.session = AsyncMock()
        daemon.connected = True
        daemon._session_lock = asyncio.Lock()

        tools_result = MagicMock()
        tools_result.tools = [_make_tool("t1", "test")]
        daemon.session.list_tools = AsyncMock(return_value=tools_result)

        server = await asyncio.start_server(
            daemon._handle_command, "localhost", 0
        )
        port = server.sockets[0].getsockname()[1]

        async with server:
            reader, writer = await asyncio.open_connection("localhost", port)
            writer.write(json.dumps({"action": "status"}).encode() + b"\n")
            await writer.drain()

            data = await asyncio.wait_for(reader.readline(), timeout=5)
            writer.close()
            await writer.wait_closed()

        result = json.loads(data.decode())
        assert result["ok"]
        assert result["status"] == "connected"
