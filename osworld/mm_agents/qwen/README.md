# Qwen Agents

This package contains OpenAI-compatible Qwen vision agents for OSWorld.

## Agents

- `QwenAgent`: Qwen computer-use agent with expanded actions, optional CLI actions, DashScope `enable_thinking` handling, and infeasible-task fallback behavior.

Preferred imports for new code:

```python
from mm_agents.qwen import QwenAgent
```

## API Configuration

The agents use an OpenAI-compatible Chat Completions endpoint.

```bash
export OPENAI_BASE_URL=http://127.0.0.1:8000/v1
export OPENAI_API_KEY=dummy
```

Useful runtime knobs:

- `OSWORLD_MAX_RETRY_TIMES`
- `OSWORLD_OPENAI_TIMEOUT`
- `OSWORLD_HTTP_CONNECT_TIMEOUT`
- `OSWORLD_HTTP_READ_TIMEOUT`

## Runner Example

```bash
python scripts/python/run_multienv_qwen.py \
  --model qwen3.7-plus \
  --base_url "$OPENAI_BASE_URL" \
  --api_key "$OPENAI_API_KEY"
```

## CLI Actions

CLI is disabled by default. Enable it explicitly and provide task `tools` entries that resolve through `tool_definitions/`.

```bash
python scripts/python/run_multienv_qwen3vl.py \
  --model qwen3-vl \
  --use_cli \
  --tool_definitions_dir tool_definitions
```

When enabled, Qwen should output CLI actions in the same `<tool_call>` wrapper as GUI actions:

```text
Action: run the CLI tool to create the file.
<tool_call>
{"name": "execute_cli", "arguments": {"command": "cli-anything-drawio --json project new -o /home/user/Documents/diagram.drawio"}}
</tool_call>
```

The parser still accepts fenced `cli` blocks for backward compatibility. Both formats route through the existing `__CLI__:` execution path and feed the result back through previous actions.
