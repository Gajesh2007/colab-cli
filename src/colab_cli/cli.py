"""Click-based CLI for interacting with Google Colab notebooks.

Commands talk to a background daemon (see daemon.py) over a local TCP socket.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time

import click

COLAB = "https://colab.research.google.com"

CONFIG_DIR = os.path.expanduser("~/.config/colab-cli")
PORT_FILE = os.path.join(CONFIG_DIR, "port")
PID_FILE = os.path.join(CONFIG_DIR, "pid")
LOG_FILE = os.path.join(CONFIG_DIR, "daemon.log")
SESSION_FILE = os.path.join(CONFIG_DIR, "session.json")


# ------------------------------------------------------------------
# IPC helpers
# ------------------------------------------------------------------


def _read_daemon_info():
    """Return (port, pid) or (None, None) if daemon isn't running."""
    try:
        with open(PORT_FILE) as f:
            port = int(f.read().strip())
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)  # check process alive
        return port, pid
    except (FileNotFoundError, ValueError, ProcessLookupError, PermissionError):
        return None, None


async def _send(command: dict, timeout: float = 300) -> dict:
    port, _ = _read_daemon_info()
    if port is None:
        return {"ok": False, "error": "Daemon not running. Start with: colab-cli start"}
    try:
        reader, writer = await asyncio.open_connection("localhost", port)
        writer.write(json.dumps(command).encode() + b"\n")
        await writer.drain()
        data = await asyncio.wait_for(reader.readline(), timeout=timeout)
        writer.close()
        await writer.wait_closed()
        return json.loads(data.decode())
    except ConnectionRefusedError:
        return {"ok": False, "error": "Daemon not responding. Try: colab-cli stop && colab-cli start"}
    except asyncio.TimeoutError:
        return {"ok": False, "error": "Command timed out"}


def _run(coro):
    """Run an async coroutine from sync Click handlers."""
    return asyncio.run(coro)


def _die(msg: str):
    click.echo(f"Error: {msg}", err=True)
    sys.exit(1)


# ------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------


@click.group()
@click.version_option(package_name="colab-cli")
def cli():
    """CLI tool for interacting with Google Colab notebooks.

    Start a connection with `colab-cli start`, then use `tools`, `call`,
    and `exec` to interact with the connected Colab session.
    """


@cli.command()
@click.option("--foreground", "-f", is_flag=True, help="Run in foreground (block)")
@click.option(
    "--notebook", "-n",
    help="Notebook URL or Google Drive file ID to open",
)
@click.option(
    "--new", "create_new", is_flag=True,
    help="Create a new notebook (saved to Drive)",
)
def start(foreground, notebook, create_new):
    """Start the Colab connection daemon and open a browser session.

    \b
    Examples:
      colab-cli start                                    # scratch notebook
      colab-cli start --new                              # new saved notebook
      colab-cli start -n 1A2B3C4D5E                     # Drive file ID
      colab-cli start -n https://colab.research.google.com/drive/1A2B3C4D5E
    """
    port, pid = _read_daemon_info()
    if port is not None:
        click.echo(f"Daemon already running (pid={pid}, port={port})")
        return

    os.makedirs(CONFIG_DIR, exist_ok=True)

    # Resolve notebook URL
    notebook_url = None
    if notebook:
        if notebook.startswith("http"):
            notebook_url = notebook
        else:
            notebook_url = f"{COLAB}/drive/{notebook}"
    elif create_new:
        notebook_url = f"{COLAB}/#create=true"

    # Write session config for the daemon to read
    with open(SESSION_FILE, "w") as f:
        json.dump({"notebook_url": notebook_url}, f)

    if foreground:
        from colab_cli.daemon import run_daemon

        asyncio.run(run_daemon())
        return

    # Launch daemon as a detached subprocess
    log_fd = open(LOG_FILE, "w")
    subprocess.Popen(
        [sys.executable, "-m", "colab_cli.daemon"],
        start_new_session=True,
        stdout=log_fd,
        stderr=log_fd,
    )
    label = notebook_url or "scratch notebook"
    click.echo(f"Daemon starting ({label})...")

    # Poll until daemon writes its port file (up to 60s)
    for _ in range(60):
        time.sleep(1)
        port, pid = _read_daemon_info()
        if port is not None:
            click.echo(f"Daemon ready (pid={pid}, port={port})")
            click.echo("Waiting for Colab browser connection...")
            result = _run(_send({"action": "wait_connected"}, timeout=130))
            if result.get("ok"):
                click.echo("Connected to Colab!")
            else:
                click.echo(f"Note: {result.get('error', 'unknown')}")
            return

    click.echo(f"Daemon failed to start. Check logs: {LOG_FILE}")
    sys.exit(1)


@cli.command()
def stop():
    """Stop the Colab connection daemon."""
    _, pid = _read_daemon_info()
    if pid is None:
        click.echo("Daemon not running.")
        return
    try:
        os.kill(pid, signal.SIGTERM)
        click.echo(f"Daemon stopped (pid={pid})")
    except ProcessLookupError:
        click.echo("Daemon already stopped.")
    for f in (PORT_FILE, PID_FILE, SESSION_FILE):
        try:
            os.remove(f)
        except FileNotFoundError:
            pass


@cli.command()
def status():
    """Show daemon and Colab connection status."""
    port, pid = _read_daemon_info()
    if port is None:
        click.echo("Daemon: not running")
        return

    click.echo(f"Daemon: running (pid={pid}, port={port})")

    # Show notebook info from session config
    try:
        with open(SESSION_FILE) as f:
            session = json.load(f)
        nb = session.get("notebook_url")
        click.echo(f"Notebook: {nb or 'scratch'}")
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    result = _run(_send({"action": "status"}))
    if result.get("ok"):
        click.echo(f"Colab:  {result['status']}")
        click.echo(f"Tools:  {result.get('tools', 0)} available")
    else:
        click.echo(f"Error:  {result.get('error')}")


@cli.command()
def tools():
    """List available Colab tools."""
    result = _run(_send({"action": "tools"}))
    if not result.get("ok"):
        _die(result.get("error", "unknown error"))

    tool_list = result.get("tools", [])
    if not tool_list:
        click.echo("No tools available. Is the Colab browser connected?")
        return

    for t in tool_list:
        click.echo(f"\n  {t['name']}")
        if t.get("description"):
            click.echo(f"    {t['description']}")
        params = t.get("parameters", {})
        props = params.get("properties", {})
        if props:
            required = set(params.get("required", []))
            for pname, pinfo in props.items():
                req = " (required)" if pname in required else ""
                ptype = pinfo.get("type", "")
                pdesc = pinfo.get("description", "")
                click.echo(f"    --{pname}: {ptype}{req}  {pdesc}")
    click.echo()


@cli.command("call")
@click.argument("tool_name")
@click.argument("args_json", default="{}")
def call_tool(tool_name, args_json):
    """Call a Colab tool by name.

    TOOL_NAME is the tool to call.
    ARGS_JSON is a JSON object of arguments (default: {}).

    \b
    Examples:
      colab-cli call open_colab_browser_connection
      colab-cli call execute_code '{"code": "print(42)"}'
    """
    try:
        args = json.loads(args_json)
    except json.JSONDecodeError as e:
        _die(f"Invalid JSON: {e}")

    result = _run(_send({"action": "call", "tool": tool_name, "args": args}))
    if result.get("ok"):
        click.echo(result.get("result", ""))
    else:
        _die(result.get("error", "unknown error"))


@cli.command("exec")
@click.argument("code", required=False)
@click.option("--file", "-f", "filepath", type=click.Path(exists=True), help="Read code from file")
def exec_code(code, filepath):
    """Execute Python code in the connected Colab runtime.

    \b
    Provide code as an argument, via --file, or pipe to stdin:
      colab-cli exec "print('hello')"
      colab-cli exec -f script.py
      echo "1+1" | colab-cli exec
    """
    if filepath:
        with open(filepath) as f:
            code = f.read()
    elif code is None or code == "-":
        if sys.stdin.isatty() and code is None:
            _die("Provide code as argument, --file, or pipe to stdin.")
        code = sys.stdin.read()

    result = _run(_send({"action": "exec", "code": code}))
    if result.get("ok"):
        output = result.get("result", "")
        if output:
            click.echo(output)
    else:
        _die(result.get("error", "unknown error"))


if __name__ == "__main__":
    cli()
