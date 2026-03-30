# colab-cli

A command-line interface for Google Colab. Execute code, manage cells, and interact with Colab notebooks directly from your terminal — designed for both humans and AI agents.

Built on top of [colab-mcp](https://github.com/googlecolab/colab-mcp)'s WebSocket server, but replaces the MCP proxy layer with a direct MCP client session for lower latency and simpler architecture.

```
CLI → daemon (localhost) → MCP ClientSession → WebSocket → Colab browser
```

## Install

```bash
pip install git+https://github.com/Gajesh2007/colab-cli.git
```

Or with [uv](https://docs.astral.sh/uv/):

```bash
uv pip install git+https://github.com/Gajesh2007/colab-cli.git
```

## Quick Start

```bash
# Start a session (opens browser to Colab)
colab-cli start

# Execute code
colab-cli exec "print('hello from the terminal!')"

# Pipe scripts
echo "import sys; print(sys.version)" | colab-cli exec

# Run a file
colab-cli exec -f script.py

# See what tools are available
colab-cli tools

# Stop when done
colab-cli stop
```

## Notebook Modes

```bash
# Scratch notebook (ephemeral, not saved)
colab-cli start

# New notebook (saved to your Google Drive)
colab-cli start --new

# Existing notebook by Drive file ID
colab-cli start -n 1A2B3C4D5E6F

# Existing notebook by full URL
colab-cli start -n https://colab.research.google.com/drive/1A2B3C4D5E6F
```

## Commands

| Command | Description |
|---|---|
| `colab-cli start` | Start daemon, open browser, connect to Colab |
| `colab-cli start --new` | Start with a new Drive-saved notebook |
| `colab-cli start -n URL` | Start with an existing notebook |
| `colab-cli start -f` | Start in foreground (for debugging) |
| `colab-cli stop` | Stop the daemon |
| `colab-cli status` | Show connection and notebook info |
| `colab-cli exec CODE` | Execute Python code in Colab |
| `colab-cli exec -f FILE` | Execute code from a file |
| `colab-cli tools` | List all available Colab tools |
| `colab-cli call TOOL ARGS` | Call any tool by name with JSON args |

## How `exec` Works

`exec` is a composite operation that keeps your notebook clean:

1. Adds a temporary code cell at the end of the notebook
2. Runs the cell in the Colab runtime
3. Captures the output
4. Deletes the temporary cell

Your notebook stays uncluttered — no leftover cells from CLI usage.

## Using with AI Agents

colab-cli is designed to be agent-friendly. Agents can:

```bash
# Start a session
colab-cli start --new

# Execute code and parse output
colab-cli exec "import torch; print(torch.cuda.is_available())"
# Output: {"outputs":[{"output_type":"stream","name":"stdout","text":["True\n"]}]}

# Install packages
colab-cli exec "!pip install transformers -q"

# Work with files
colab-cli exec "open('data.csv', 'w').write('a,b\n1,2\n3,4')"

# Use the GPU
colab-cli exec "import torch; x = torch.randn(1000, 1000, device='cuda'); print(x.shape)"

# Call tools directly for cell management
colab-cli call add_code_cell '{"cellIndex": 0, "language": "python", "code": "# setup"}'
colab-cli call get_cells '{}'

# Stop when done
colab-cli stop
```

Output is structured JSON, making it easy to parse programmatically.

## Available Tools

These tools come from the Colab frontend via MCP:

| Tool | Description |
|---|---|
| `add_code_cell` | Insert a code cell at a given index |
| `add_text_cell` | Insert a markdown/text cell |
| `delete_cell` | Delete a cell by ID |
| `get_cells` | Get cell contents (with optional outputs) |
| `move_cell` | Move a cell to a different position |
| `run_code_cell` | Execute a code cell and get output |
| `update_cell` | Overwrite a cell's contents |

## Architecture

```
┌─────────────┐
│  colab-cli  │  CLI commands (start, exec, tools, call, stop)
└──────┬──────┘
       │ JSON over TCP (localhost)
┌──────▼──────┐
│   daemon    │  Background process managing the connection
│             │  - TCP command server for CLI
│             │  - MCP ClientSession for Colab
└──────┬──────┘
       │ MCP protocol over WebSocket
┌──────▼──────┐
│   Colab     │  Browser tab running the notebook
│  frontend   │  Provides tools via MCP (cell ops, code execution)
└─────────────┘
```

The daemon uses `ColabWebSocketServer` from colab-mcp directly as a library — no subprocess, no MCP proxy layer. This gives us a direct WebSocket-to-MCP-session pipeline with minimal overhead.

Session state (daemon PID, port, notebook URL) is stored in `~/.config/colab-cli/`.

## Development

```bash
git clone https://github.com/Gajesh2007/colab-cli.git
cd colab-cli
uv sync --dev
uv run pytest tests/ -v
```

## License

MIT
