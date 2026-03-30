---
name: colab-cli
description: Use this skill to execute Python code on Google Colab from the terminal, access GPU/TPU runtimes, install packages, manage notebook cells, and interact with Colab sessions. Use when the user wants to run code on Colab, needs a GPU, wants to train a model remotely, or mentions Google Colab. Also use when working with .ipynb notebooks on Colab or when the user needs a cloud Python environment.
compatibility: Requires Python 3.13+ and uv. Requires a browser for initial Colab authentication.
metadata:
  author: gajesh2007
  version: "0.1.0"
---

# Google Colab CLI

Execute Python code on Google Colab runtimes directly from the terminal. Supports GPU/TPU access, package installation, file operations, and full notebook cell management.

## Quick Start

```bash
# Start a session (opens browser once for auth)
colab-cli start --new

# Execute code
colab-cli exec "print('hello from Colab!')"

# Stop when done
colab-cli stop
```

## Session Lifecycle

Always follow this pattern:

1. **Start** a session (only needed once per working session)
2. **Execute** code as many times as needed
3. **Stop** when finished

```bash
# Scratch notebook (ephemeral, not saved)
colab-cli start

# New notebook saved to Google Drive
colab-cli start --new

# Existing notebook by Drive file ID
colab-cli start -n 1A2B3C4D5E6F

# Existing notebook by URL
colab-cli start -n https://colab.research.google.com/drive/1A2B3C4D5E6F
```

Check connection status:

```bash
colab-cli status
```

## Executing Code

The `exec` command creates a temporary cell, runs it, captures output, and deletes the cell automatically.

```bash
# Inline code
colab-cli exec "import torch; print(torch.cuda.is_available())"

# Multi-line code (use semicolons or quoted newlines)
colab-cli exec "import numpy as np
x = np.random.rand(3, 3)
print(x)"

# From a file
colab-cli exec -f train.py

# From stdin (useful for piping)
echo "print(42)" | colab-cli exec
cat script.py | colab-cli exec
```

### Output Format

Output is returned as JSON:

```json
{"outputs":[{"output_type":"stream","name":"stdout","text":["Hello\n"]}]}
```

Parse it to extract the text:

```bash
colab-cli exec "print('hello')" | python -c "import sys,json; data=json.load(sys.stdin); print(''.join(data['outputs'][0]['text']))"
```

### Shell Commands

Prefix with `!` to run shell commands in the Colab runtime:

```bash
colab-cli exec "!pip install transformers -q"
colab-cli exec "!nvidia-smi"
colab-cli exec "!ls /content"
```

### Installing Packages

```bash
colab-cli exec "!pip install torch transformers datasets accelerate -q"
```

### Working with Files

```bash
# Write a file to Colab
colab-cli exec "
with open('/content/data.csv', 'w') as f:
    f.write('name,value\na,1\nb,2\n')
"

# Read a file
colab-cli exec "print(open('/content/data.csv').read())"

# Upload from Google Drive
colab-cli exec "
from google.colab import drive
drive.mount('/content/drive')
"
```

## Direct Tool Access

For fine-grained notebook control, use `call` to invoke Colab tools directly.

### List available tools

```bash
colab-cli tools
```

### Cell operations

```bash
# Get all cells
colab-cli call get_cells '{}'

# Get cells with outputs
colab-cli call get_cells '{"includeOutputs": true}'

# Add a code cell at index 0
colab-cli call add_code_cell '{"cellIndex": 0, "language": "python", "code": "# setup cell"}'

# Add a markdown cell
colab-cli call add_text_cell '{"cellIndex": 0, "content": "# My Analysis"}'

# Update an existing cell
colab-cli call update_cell '{"cellId": "abc123", "content": "print(updated)"}'

# Run a specific cell
colab-cli call run_code_cell '{"cellId": "abc123"}'

# Delete a cell
colab-cli call delete_cell '{"cellId": "abc123"}'

# Move a cell
colab-cli call move_cell '{"cellId": "abc123", "cellIndex": 2}'
```

## Available Tools Reference

| Tool | Parameters | Description |
|------|-----------|-------------|
| `add_code_cell` | `cellIndex` (int), `language` (str), `code` (str) | Insert a code cell |
| `add_text_cell` | `cellIndex` (int), `content` (str) | Insert a markdown cell |
| `delete_cell` | `cellId` (str) | Delete a cell |
| `get_cells` | `cellIndexStart?` (int), `cellIndexEnd?` (int), `includeOutputs?` (bool) | Get cell contents |
| `move_cell` | `cellId` (str), `cellIndex` (int) | Reorder a cell |
| `run_code_cell` | `cellId` (str) | Execute a cell |
| `update_cell` | `cellId` (str), `content` (str) | Overwrite cell content |

## Common Patterns

### Check GPU availability

```bash
colab-cli exec "import torch; print(f'GPU: {torch.cuda.get_device_name(0)}') if torch.cuda.is_available() else print('No GPU')"
```

### Train a model

```bash
colab-cli exec -f train.py
```

### Run a multi-step workflow

```bash
colab-cli exec "!pip install transformers torch -q"
colab-cli exec "
from transformers import pipeline
classifier = pipeline('sentiment-analysis')
result = classifier('Colab CLI is awesome!')
print(result)
"
```

### Build a persistent notebook

Use `call` to build up a notebook with permanent cells:

```bash
colab-cli start --new
colab-cli call add_text_cell '{"cellIndex": 0, "content": "# Experiment Log"}'
colab-cli call add_code_cell '{"cellIndex": 1, "language": "python", "code": "import torch\nprint(torch.__version__)"}'
colab-cli call run_code_cell '{"cellId": "CELL_ID_FROM_ABOVE"}'
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "Daemon not running" | Run `colab-cli start` first |
| "Not connected to Colab" | Browser tab may have closed. Run `colab-cli stop && colab-cli start` |
| Timeout on start | Make sure the Colab page loaded fully in the browser |
| "No code provided" | Pass code as argument, `--file`, or pipe to stdin |
