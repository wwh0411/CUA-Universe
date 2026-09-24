---
name: cli-doc-to-tools
description: Use when converting CLI tool documentation (README, man page, --help output) into a structured tool_definitions JSON file for OSWorld task injection. Triggers on requests like "generate tool definitions for X", "convert CLI docs to tools JSON", "create tool_definitions file for cli-anything-*".
---

# CLI Doc → Tool Definitions

Convert CLI documentation into an `app_forge/tool_definitions/*.json` registry file for the OSWorld tool injection system.

## Output Format

One JSON array file per CLI binary, saved to `app_forge/tool_definitions/<binary-name>.json`:

```json
[
  {
    "name": "<binary>_<subcommand>",
    "description": "One sentence: what this sub-command does",
    "usage": "<binary> <subcommand> --param1 <type> --param2 <type>"
  }
]
```

**Field rules:**
- `name`: `<binary>_<subcommand>` in snake_case, e.g. `drawio_add_shape`
- `description`: one sentence, action-first (e.g. "Add a shape to a draw.io diagram")
- `usage`: exact invocation with typed placeholders (`<path>`, `<int>`, `<text>`, `<opt1|opt2>`)
- No `binary` field — all tools are assumed on PATH

## Process

1. **Read the docs** — accept any of: README file path, `--help` text pasted inline, or a man page
2. **Identify sub-commands** — list every distinct sub-command or action the tool supports
3. **One entry per sub-command** — do not merge multiple sub-commands into one entry
4. **Write the file** — save to `app_forge/tool_definitions/<binary-name>.json` relative to the CUA-Universe repository root

## Example

Input (from `cli-anything-drawio --help`):
```
Commands:
  create       Create a new empty diagram
  add-shape    Add a shape to an existing diagram
               --file   Path to .drawio file
               --type   Shape type: rect, cylinder, ellipse
               --label  Text label
               --x, --y Position in pixels
  add-connector Connect two shapes
               --file   Path to .drawio file
               --from   Source shape ID
               --to     Target shape ID
               --label  Connector label
```

Output (`app_forge/tool_definitions/cli-anything-drawio.json`):
```json
[
  {
    "name": "drawio_create",
    "description": "Create a new empty draw.io diagram file",
    "usage": "cli-anything-drawio create --output <path>"
  },
  {
    "name": "drawio_add_shape",
    "description": "Add a shape to an existing draw.io diagram",
    "usage": "cli-anything-drawio add-shape --file <path> --type <rect|cylinder|ellipse> --label <text> --x <int> --y <int>"
  },
  {
    "name": "drawio_add_connector",
    "description": "Connect two shapes with a labeled arrow",
    "usage": "cli-anything-drawio add-connector --file <path> --from <id> --to <id> --label <text>"
  }
]
```

## Referencing in Task JSON

After generating, task JSONs reference tools using dot-syntax for single-tool precision:

```json
{
  "tools": [
    "cli-anything-drawio",
    "cli-anything-drawio.drawio_add_shape"
  ]
}
```

| Syntax | Loads |
|--------|-------|
| `"cli-anything-drawio"` | All tools in the file |
| `"cli-anything-drawio.drawio_add_shape"` | Only that one tool |

Tool naming and loading conventions are documented in `app_forge/CLI_TOOLS.md`.
