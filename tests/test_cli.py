"""Tests for CLI argument parsing and output formatting."""

import json
import os
from unittest.mock import patch, AsyncMock

import pytest
from click.testing import CliRunner

from colab_cli.cli import cli


@pytest.fixture
def runner():
    return CliRunner()


class TestCLIHelp:
    def test_main_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "Colab" in result.output

    def test_start_help(self, runner):
        result = runner.invoke(cli, ["start", "--help"])
        assert result.exit_code == 0
        assert "daemon" in result.output.lower() or "Start" in result.output

    def test_exec_help(self, runner):
        result = runner.invoke(cli, ["exec", "--help"])
        assert result.exit_code == 0
        assert "code" in result.output.lower()

    def test_tools_help(self, runner):
        result = runner.invoke(cli, ["tools", "--help"])
        assert result.exit_code == 0

    def test_call_help(self, runner):
        result = runner.invoke(cli, ["call", "--help"])
        assert result.exit_code == 0
        assert "TOOL_NAME" in result.output


class TestCLINoConnection:
    """Tests that commands fail gracefully when no daemon is running."""

    def test_status_no_daemon(self, runner, tmp_path):
        with patch("colab_cli.cli.CONFIG_DIR", str(tmp_path)):
            with patch("colab_cli.cli.PID_FILE", str(tmp_path / "pid")):
                with patch("colab_cli.cli.PORT_FILE", str(tmp_path / "port")):
                    result = runner.invoke(cli, ["status"])
                    assert result.exit_code == 0
                    assert "not running" in result.output

    def test_stop_no_daemon(self, runner, tmp_path):
        with patch("colab_cli.cli.CONFIG_DIR", str(tmp_path)):
            with patch("colab_cli.cli.PID_FILE", str(tmp_path / "pid")):
                with patch("colab_cli.cli.PORT_FILE", str(tmp_path / "port")):
                    result = runner.invoke(cli, ["stop"])
                    assert result.exit_code == 0
                    assert "not running" in result.output.lower()


class TestCLIWithMockedDaemon:
    """Tests with a mocked IPC layer."""

    def _mock_send(self, response):
        """Return a patch that makes _send return a fixed response."""
        async def fake_send(cmd, timeout=300):
            return response
        return patch("colab_cli.cli._send", side_effect=fake_send)

    def test_tools_output(self, runner):
        tools_response = {
            "ok": True,
            "tools": [
                {
                    "name": "execute_code",
                    "description": "Run Python code",
                    "parameters": {
                        "properties": {
                            "code": {
                                "type": "string",
                                "description": "The code to run",
                            }
                        },
                        "required": ["code"],
                    },
                }
            ],
        }
        with self._mock_send(tools_response):
            with patch("colab_cli.cli._read_daemon_info", return_value=(9999, 1234)):
                result = runner.invoke(cli, ["tools"])
                assert result.exit_code == 0
                assert "execute_code" in result.output
                assert "Run Python code" in result.output

    def test_call_tool(self, runner):
        with self._mock_send({"ok": True, "result": "42\n"}):
            with patch("colab_cli.cli._read_daemon_info", return_value=(9999, 1234)):
                result = runner.invoke(
                    cli, ["call", "execute_code", '{"code": "print(42)"}']
                )
                assert result.exit_code == 0
                assert "42" in result.output

    def test_call_invalid_json(self, runner):
        with patch("colab_cli.cli._read_daemon_info", return_value=(9999, 1234)):
            result = runner.invoke(cli, ["call", "foo", "not json"])
            assert result.exit_code == 1
            assert "Invalid JSON" in result.output

    def test_exec_code(self, runner):
        with self._mock_send({"ok": True, "result": "hello\n"}):
            with patch("colab_cli.cli._read_daemon_info", return_value=(9999, 1234)):
                result = runner.invoke(cli, ["exec", "print('hello')"])
                assert result.exit_code == 0
                assert "hello" in result.output

    def test_exec_from_stdin(self, runner):
        with self._mock_send({"ok": True, "result": "99\n"}):
            with patch("colab_cli.cli._read_daemon_info", return_value=(9999, 1234)):
                result = runner.invoke(cli, ["exec"], input="print(99)\n")
                assert result.exit_code == 0
                assert "99" in result.output

    def test_exec_error(self, runner):
        with self._mock_send({"ok": False, "error": "NameError: x not defined"}):
            with patch("colab_cli.cli._read_daemon_info", return_value=(9999, 1234)):
                result = runner.invoke(cli, ["exec", "print(x)"])
                assert result.exit_code == 1
                assert "NameError" in result.output

    def test_status_connected(self, runner):
        with self._mock_send({"ok": True, "status": "connected", "tools": 5}):
            with patch("colab_cli.cli._read_daemon_info", return_value=(9999, 1234)):
                result = runner.invoke(cli, ["status"])
                assert result.exit_code == 0
                assert "connected" in result.output
                assert "5" in result.output
