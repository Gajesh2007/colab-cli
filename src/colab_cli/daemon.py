"""Background daemon that connects directly to Google Colab via WebSocket.

Starts a local WebSocket server (from colab-mcp), waits for the Colab browser
frontend to connect, then creates a raw MCP ClientSession over the WebSocket
streams.  No subprocess, no MCP proxy — direct communication.

CLI commands are served over a local TCP socket using JSON lines.
"""

import asyncio
from contextlib import AsyncExitStack
import json
import logging
import os
import signal
import sys
import webbrowser

from urllib.parse import urlparse, urlunparse

from colab_mcp.websocket_server import ColabWebSocketServer, COLAB, SCRATCH_PATH
from mcp.client.session import ClientSession

CONFIG_DIR = os.path.expanduser("~/.config/colab-cli")
PORT_FILE = os.path.join(CONFIG_DIR, "port")
PID_FILE = os.path.join(CONFIG_DIR, "pid")
SESSION_FILE = os.path.join(CONFIG_DIR, "session.json")

CONNECTION_TIMEOUT = 120  # seconds

logger = logging.getLogger("colab-cli.daemon")


class ColabDaemon:
    def __init__(self):
        self.wss: ColabWebSocketServer | None = None
        self.session: ClientSession | None = None
        self.cmd_server = None
        self.port = None
        self.connected = False
        self._tools_cache = None
        self._exit_stack = AsyncExitStack()
        self._session_lock = asyncio.Lock()

    async def start(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)

        # TCP command server — start first so CLI can connect immediately
        self.cmd_server = await asyncio.start_server(
            self._handle_command, "localhost", 0
        )
        self.port = self.cmd_server.sockets[0].getsockname()[1]

        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
        with open(PORT_FILE, "w") as f:
            f.write(str(self.port))

        print(f"Command server listening on port {self.port}", flush=True)

        # WebSocket server for Colab frontend
        self.wss = await self._exit_stack.enter_async_context(
            ColabWebSocketServer()
        )
        print(f"WebSocket server on ws://localhost:{self.wss.port}", flush=True)

        # Read session config (notebook URL, etc.)
        session_config = {}
        if os.path.exists(SESSION_FILE):
            with open(SESSION_FILE) as f:
                session_config = json.load(f)

        notebook_url = session_config.get("notebook_url")

        # Build Colab URL with MCP proxy params
        url = _build_colab_url(notebook_url, self.wss.token, self.wss.port)
        webbrowser.open_new(url)

        label = notebook_url or "scratch notebook"
        print(f"Opening {label}...", flush=True)
        print("Waiting for Colab browser connection...", flush=True)

        # Monitor connection in the background
        asyncio.create_task(self._connection_monitor())

        # Graceful shutdown
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda: asyncio.create_task(self.stop()))

        async with self.cmd_server:
            await self.cmd_server.serve_forever()

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    async def _connection_monitor(self):
        """Wait for the Colab frontend to connect, then init MCP session."""
        try:
            await self.wss.connection_live.wait()
            await self._ensure_session()
            if self.connected:
                n = len(self._tools_cache or [])
                print(f"Connected! {n} tool(s) available.", flush=True)
        except Exception as e:
            logger.error("Connection monitor error: %s", e)

    async def _ensure_session(self) -> bool:
        """Lazily create the MCP session once the WebSocket is live."""
        if self.session is not None:
            return True
        async with self._session_lock:
            if self.session is not None:
                return True
            if not self.wss or not self.wss.connection_live.is_set():
                return False
            self.session = await self._exit_stack.enter_async_context(
                ClientSession(self.wss.read_stream, self.wss.write_stream)
            )
            await self.session.initialize()
            self.connected = True
            await self._refresh_tools()
            return True

    # ------------------------------------------------------------------
    # Tool helpers
    # ------------------------------------------------------------------

    async def _refresh_tools(self):
        if not self.session:
            return
        try:
            result = await self.session.list_tools()
            self._tools_cache = []
            for t in result.tools:
                info = {"name": t.name, "description": t.description or ""}
                if t.inputSchema:
                    info["parameters"] = t.inputSchema
                self._tools_cache.append(info)
        except Exception as e:
            logger.error("Failed to refresh tools: %s", e)

    # ------------------------------------------------------------------
    # TCP command server
    # ------------------------------------------------------------------

    async def _handle_command(self, reader, writer):
        try:
            data = await asyncio.wait_for(reader.readline(), timeout=10)
            if not data:
                return
            command = json.loads(data.decode())
            response = await self._process_command(command)
            writer.write(json.dumps(response).encode() + b"\n")
            await writer.drain()
        except Exception as e:
            try:
                writer.write(
                    json.dumps({"ok": False, "error": str(e)}).encode() + b"\n"
                )
                await writer.drain()
            except Exception:
                pass
        finally:
            writer.close()
            await writer.wait_closed()

    async def _process_command(self, command: dict) -> dict:
        action = command.get("action")

        if action == "status":
            await self._refresh_tools()
            return {
                "ok": True,
                "status": "connected" if self.connected else "waiting",
                "tools": len(self._tools_cache) if self._tools_cache else 0,
            }

        if action == "tools":
            await self._refresh_tools()
            return {"ok": True, "tools": self._tools_cache or []}

        if action == "call":
            return await self._handle_call(command)

        if action == "exec":
            return await self._handle_exec(command)

        if action == "wait_connected":
            return await self._handle_wait_connected()

        return {"ok": False, "error": f"Unknown action: {action}"}

    async def _handle_call(self, command: dict) -> dict:
        tool_name = command.get("tool")
        args = command.get("args", {})
        if not tool_name:
            return {"ok": False, "error": "Missing tool name"}
        if not await self._ensure_session():
            return {"ok": False, "error": "Not connected to Colab"}
        try:
            result = await self.session.call_tool(tool_name, args)
            return {"ok": True, "result": _format_result(result)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    async def _handle_exec(self, command: dict) -> dict:
        """Execute code: add a temp cell, run it, capture output, delete cell."""
        code = command.get("code", "")
        if not code:
            return {"ok": False, "error": "No code provided"}
        if not await self._ensure_session():
            return {"ok": False, "error": "Not connected to Colab"}

        cell_id = None
        try:
            # Find how many cells exist so we can append
            cells_result = await self.session.call_tool("get_cells", {})
            cells_data = json.loads(cells_result.content[0].text)
            cell_count = len(cells_data.get("cells", []))

            # Add a temporary code cell at the end
            add_result = await self.session.call_tool(
                "add_code_cell",
                {"cellIndex": cell_count, "language": "python", "code": code},
            )
            cell_id = json.loads(add_result.content[0].text)["newCellId"]

            # Run the cell
            run_result = await self.session.call_tool(
                "run_code_cell", {"cellId": cell_id}
            )

            return {"ok": True, "result": _format_result(run_result)}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        finally:
            # Always clean up the temp cell
            if cell_id:
                try:
                    await self.session.call_tool("delete_cell", {"cellId": cell_id})
                except Exception:
                    pass

    async def _handle_wait_connected(self) -> dict:
        if self.connected:
            return {"ok": True}
        for _ in range(CONNECTION_TIMEOUT):
            await asyncio.sleep(1)
            if await self._ensure_session():
                return {"ok": True}
        return {"ok": False, "error": f"Timeout ({CONNECTION_TIMEOUT}s)"}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def stop(self):
        logger.info("Shutting down daemon")
        if self.cmd_server:
            self.cmd_server.close()
        await self._exit_stack.aclose()
        for f in (PID_FILE, PORT_FILE):
            try:
                os.remove(f)
            except FileNotFoundError:
                pass


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def _build_colab_url(notebook_url: str | None, token: str, port: int) -> str:
    """Build a Colab URL with MCP proxy params in the fragment."""
    mcp_params = f"mcpProxyToken={token}&mcpProxyPort={port}"

    if notebook_url is None:
        return f"{COLAB}{SCRATCH_PATH}#{mcp_params}"

    # Normalize bare file IDs to full URLs
    if not notebook_url.startswith("http"):
        notebook_url = f"{COLAB}/drive/{notebook_url}"

    # Append MCP params to the URL fragment
    parsed = urlparse(notebook_url)
    fragment = parsed.fragment
    if fragment:
        new_fragment = f"{fragment}&{mcp_params}"
    else:
        new_fragment = mcp_params
    return urlunparse(parsed._replace(fragment=new_fragment))


def _format_result(result) -> str:
    """Extract text from an MCP CallToolResult."""
    if isinstance(result, str):
        return result
    if hasattr(result, "content"):
        parts = []
        for item in result.content:
            if hasattr(item, "text"):
                parts.append(item.text)
            elif hasattr(item, "data"):
                parts.append(
                    f"[binary: {getattr(item, 'mimeType', 'unknown')}]"
                )
            else:
                parts.append(str(item))
        return "\n".join(parts)
    if isinstance(result, list):
        return "\n".join(str(item) for item in result)
    return str(result)


async def run_daemon():
    daemon = ColabDaemon()
    await daemon.start()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(run_daemon())
