"""Chrome browser application adapter for file-based synthesis.

Browser seeds are different from file-based apps: the "seed" is a URL that
identifies a starting page, not a file the agent edits. We still keep a small
metadata JSON file on disk per seed (URL + structural hints) so the existing
manifest / introspection / setup pipeline keeps working, but the actual
launch path is the URL.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.seed_manifest import SeedRecord


# ---------------------------------------------------------------------------
# VM-side paths (constants)
# ---------------------------------------------------------------------------

CHROME_BIN = "/usr/bin/google-chrome"
CHROME_PROFILE_DIR = "/home/user/.chrome-domshell-profile"
DOMSHELL_TOKEN_FILE = "/home/user/.domshell-token"
DOMSHELL_LOG_FILE = "/tmp/domshell.log"
CHROME_LOG_FILE = "/tmp/chrome.log"
REMOTE_DEBUG_PORT = 9222
DOMSHELL_HTTP_PORT = 3001
BROWSER_CLI_BIN = "/home/user/.local/bin/cli-anything-browser"


# ---------------------------------------------------------------------------
# Browser synthesis prompt
# ---------------------------------------------------------------------------

BROWSER_SYNTHESIS_PROMPT = """\
You are designing a file-based desktop GUI benchmark task for the Google Chrome browser.

You are given:
- a seed URL describing a specific page that will already be loaded when the task starts
- screenshots from exploring this page
- a tool chain that the task should naturally require

Your job is to generate ONE complete task package as JSON.

Seed information:
SEED_INFO

Semantic summary:
SEED_SEMANTIC_SUMMARY

Application:
APP_DESCRIPTION

Tool chain:
TOOL_CHAIN

Exploration reasoning:
EXPLORATION_REASONING

Supporting exploration runs:
SUPPORT_RUNS

## Available CLI Tools

CLI_TOOL_REGISTRY

Requirements:
1. The task must be grounded in this exact seed page (URL and its visible content).
2. The instruction must read like a natural user request — describe the desired
   outcome, not click-by-click steps. Put operational hints in `task_guidance`.
3. The task must plausibly require the given tool chain in order.
3a. Prefer concrete browser interactions: filling and submitting a form, clicking
    a specific link, toggling a setting, sorting/filtering a table, searching for
    a term and opening a result, navigating back/forward through history.
3b. Optimize for reliability — prefer tasks completable in 6-12 actions.
3c. Avoid tasks that depend on dynamic content that changes between visits
    (latest news, search-engine rankings, live counters).
3d. Every task must end in a verifiable observable state. Good options:
    - Final page URL matches an expected path (e.g. `/post`, `/secure`, `/wiki/Hypertext`)
    - The current page DOM contains specific text the agent caused to appear
      (e.g. an echo of the submitted form field, a flash message, a search hit)
    - A specific checkbox/select state in the DOM.
4. The setup is minimal: launch Chrome at the seed URL with the DOMShell profile.
   Do NOT ask the agent to first navigate to the seed page — it's already open.
5. The evaluator must be a Python verifier with entrypoint `verify`.
6. The verifier must check meaningful properties of the FINAL browser state.
6a. Prefer one of these verification strategies, in order:
    - **URL check**: read the page URL from Chrome DevTools and string-match it.
    - **DOM-text check**: read the page HTML/DOM and look for a specific substring
      the agent's actions caused to be present.
    - **CLI-anything-browser check**: invoke `cli-anything-browser fs grep <pattern>`
      and parse its output.
6b. Use Chrome's remote-debugging endpoint (port 9222) when reading state:
    `curl -s http://localhost:9222/json | python3 -c "..."` to enumerate tabs and
    get the active URL, or invoke `cli-anything-browser page info --json`.
6c. Prefer a small rubric with 3-5 independent checks and partial credit. Each
    check should be tied to a piece of the requested outcome, not to whether
    the agent happened to use a particular tool.
6d. The unchanged starting page should score 0.0 (or below 0.1 if the verifier
    reserves a guard for "page failed to load").
7. The verifier code will be executed by `python3` on the VM. Allowed imports:
   `os`, `re`, `json`, `subprocess`, `urllib`. The verifier should fall back
   gracefully (return 0.0) if the network endpoint is unreachable.
8. The verifier must stay consistent with the task contract.
8a. Use the `result` argument as a generic anchor (URL or path string from
    expected). Read state via Chrome DevTools or cli-anything-browser as needed.
8b. Good verifier shape:
    ```
    import subprocess, json
    def verify(result, expected, **kwargs) -> float:
        try:
            out = subprocess.check_output(
                ["cli-anything-browser", "page", "info", "--json"],
                timeout=15, text=True,
            )
            data = json.loads(out)
        except Exception:
            return 0.0
        ...
    ```
9. Keep the setup deterministic. The DOMShell extension and token are
   pre-installed; the agent does not need to set them up.
10. If CLI tools (marked with [CLI]) are in the tool chain, the agent can run
    shell commands. The task_guidance should mention CLI as an alternative path.
    The instruction should remain method-agnostic.
11. The task guidance should make the task easier:
11a. Mention which element on the page is the likely first anchor (a button name,
     an input label, a section header).
11b. Mention any keyboard shortcut or CLI command that helps.
11c. Keep `instruction` concise and outcome-focused.

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural language task that starts from an already-open page",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/<seed_id>.json",
    "vm_path": "/home/user/Documents/<seed_id>.json",
    "format": "json",
    "url": "https://example.com/some/page"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/<seed_id>.json",
        "path": "/home/user/Documents/<seed_id>.json"
      }
    ],
    "app_launch": {
      "command": ["google-chrome", "--user-data-dir=/home/user/.chrome-domshell-profile", "--remote-debugging-port=9222", "https://example.com/some/page"],
      "window_title": "Google Chrome"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import json, subprocess\\n\\ndef verify(result, expected, **kwargs) -> float:\\n    try:\\n        out = subprocess.check_output(['cli-anything-browser', 'page', 'info', '--json'], timeout=15, text=True)\\n        data = json.loads(out)\\n    except Exception:\\n        return 0.0\\n    return 0.0",
  "task_guidance": "optional short guidance",
  "result_vm_path": "",
  "expected": {
    "type": "rule",
    "rules": {"expected_url_substring": "/post"}
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["browser"]
}
```
"""


# ---------------------------------------------------------------------------
# Browser tool semantic tokens (CLI verbs → keywords for coverage checks)
# ---------------------------------------------------------------------------

BROWSER_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "browser_page_open":          ("open", "navigate", "go to", "url"),
    "browser_page_reload":        ("reload", "refresh"),
    "browser_page_back":          ("back", "previous", "history"),
    "browser_page_forward":       ("forward", "history"),
    "browser_page_info":          ("info", "current page", "url", "title"),
    "browser_fs_ls":              ("list", "elements", "ls", "tree"),
    "browser_fs_cd":              ("navigate", "change", "directory", "tree", "section"),
    "browser_fs_cat":             ("read", "content", "show", "inspect"),
    "browser_fs_grep":            ("search", "find", "grep", "pattern", "text"),
    "browser_fs_pwd":             ("current", "where", "path"),
    "browser_act_click":          ("click", "press", "button", "link", "submit"),
    "browser_act_type":           ("type", "enter", "input", "fill", "text"),
    "browser_session_status":     ("status", "session", "state"),
    "browser_session_daemon_start": ("daemon", "start", "persistent"),
    "browser_session_daemon_stop":  ("daemon", "stop"),
}


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------

@register_adapter
class BrowserAdapter(AppAdapter):
    """Adapter for Google Chrome via the cli-anything-browser (DOMShell) harness.

    Seed model: each seed is a small JSON file describing a starting URL plus
    structural hints (key element names, page kind, verifier hooks). The URL is
    what gets opened in Chrome; the JSON file lives on disk so the manifest /
    introspection / file-upload machinery keeps working.
    """

    name = "browser"
    supported_formats = ["json"]

    # ------------------------------------------------------------------
    # 1. Introspection
    # ------------------------------------------------------------------

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        meta: dict[str, Any] = {"introspection_source": "browser_seed_json"}
        try:
            with open(seed.local_path, encoding="utf-8") as f:
                payload = json.load(f)
        except Exception as exc:
            meta["error"] = f"failed to parse seed json: {exc}"
            payload = {}

        for key in ("url", "title", "kind", "key_elements", "verifier_hooks", "notes"):
            if key in payload:
                meta[key] = payload[key]

        # Fall back to seed.metadata if the JSON didn't carry it (e.g. URL only set in manifest)
        if "url" not in meta and "url" in seed.metadata:
            meta["url"] = seed.metadata["url"]
        if "kind" not in meta and "kind" in seed.metadata:
            meta["kind"] = seed.metadata["kind"]

        out_path = output_dir / f"{seed.seed_id}.json"
        out_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    # ------------------------------------------------------------------
    # 2. VM preparation
    # ------------------------------------------------------------------

    def _seed_url(self, seed: SeedRecord) -> str:
        url = seed.metadata.get("url")
        if not url and Path(seed.local_path).is_file():
            try:
                with open(seed.local_path, encoding="utf-8") as f:
                    url = json.load(f).get("url")
            except Exception:
                url = None
        if not url:
            raise RuntimeError(f"browser seed {seed.seed_id} has no url in metadata or json")
        return str(url)

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        name = Path(seed.local_path).name or f"{seed.seed_id}.json"
        source_vm_path = f"/home/user/Documents/{name}"
        # launch_vm_path is the URL, not a file path. Pipeline code treats this
        # as an opaque string passed to build_launch_cmd.
        return {
            "source_vm_path": source_vm_path,
            "launch_vm_path": self._seed_url(seed),
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload seed json to VM: {seed.local_path}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        url = vm_paths["launch_vm_path"]
        # Use shell variable substitution for the token so this string is
        # deterministic across seeds. The token file is provisioned by
        # _ensure_browser_cli during rollout setup.
        return (
            f"export DOMSHELL_TOKEN=\"$(cat {DOMSHELL_TOKEN_FILE} 2>/dev/null)\" && "
            f"DISPLAY=:0 {CHROME_BIN} "
            f"--user-data-dir={CHROME_PROFILE_DIR} "
            f"--remote-debugging-port={REMOTE_DEBUG_PORT} "
            f"--no-first-run --no-default-browser-check "
            f"--disable-popup-blocking --disable-infobars "
            f"'{url}' > {CHROME_LOG_FILE} 2>&1 &"
        )

    def get_post_launch_commands(self, seed: SeedRecord, vm_paths: dict[str, str]) -> list[str]:
        """Start the DOMShell MCP HTTP server in the background.

        cli-anything-browser connects to this server over HTTP (port 3001 by
        default) using DOMSHELL_TOKEN. We launch it after Chrome so the
        extension is alive when the server tries to talk to it.
        """
        return [
            # Make sure no stale server is running from a previous attempt
            "pkill -f 'apireno/domshell' 2>/dev/null || true",
            # Start the MCP HTTP server with the persisted token
            (
                f"export DOMSHELL_TOKEN=\"$(cat {DOMSHELL_TOKEN_FILE} 2>/dev/null)\" && "
                f"nohup npx --yes @apireno/domshell "
                f"--token \"$DOMSHELL_TOKEN\" --allow-write "
                f"--port {DOMSHELL_HTTP_PORT} "
                f"> {DOMSHELL_LOG_FILE} 2>&1 &"
            ),
            # Give the server a moment to bind its port
            "sleep 3",
        ]

    def build_kill_cmd(self) -> str:
        return (
            "pkill -f 'apireno/domshell' 2>/dev/null; "
            "pkill -f 'google-chrome' 2>/dev/null; "
            "true"
        )

    # ------------------------------------------------------------------
    # 3. Exploration
    # ------------------------------------------------------------------

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        url = vm_paths["launch_vm_path"]
        kind = str(seed.metadata.get("kind", "page"))
        key_elements = seed.metadata.get("key_elements") or []
        ke = ", ".join(str(x) for x in key_elements) if key_elements else "n/a"
        return (
            f"Explore this Chrome page: {seed.seed_id} (kind={kind}). URL: {url}.\n"
            "Use cli-anything-browser to navigate the accessibility tree:\n"
            "  - `fs ls /` and `fs ls <subtree>` to discover structure\n"
            "  - `fs grep <pattern>` to find named elements quickly\n"
            "  - `act click <path>` / `act type <path> <text>` to interact\n"
            "  - `page open <url>` / `page back` / `page forward` for navigation\n"
            f"Likely high-value targets on this page: {ke}.\n"
            "Look for forms, navigation menus, tabs, modals, and stateful widgets "
            "(checkboxes, dropdowns, toggles). Avoid filling personal data or making "
            "real purchases."
        )

    def get_app_description(self) -> str:
        return (
            "Google Chrome — the web browser. Used to view, navigate, and interact "
            "with web pages. Core interactions: opening URLs, clicking links and "
            "buttons, filling and submitting forms, navigating back/forward through "
            "history, and reading rendered content. In this environment Chrome is "
            "driven by cli-anything-browser, which exposes the page's accessibility "
            "tree as a virtual filesystem (fs ls / fs cd / fs cat / fs grep) plus "
            "action verbs (act click, act type) and page navigation (page open, "
            "page back, page reload). Unlike file-based apps there is no document "
            "to save — task success is judged by the final URL and/or DOM state."
        )

    def get_app_launch_wait(self) -> float:
        # Chrome cold-start with extension + DOMShell server bind takes longer than drawio.
        return 15.0

    def get_readiness_command(self) -> str | None:
        # Chrome DevTools HTTP endpoint is the first thing to come up; once it
        # answers /json/version, the browser is ready to load pages. The
        # DOMShell MCP server is started by post_launch_commands and gets its
        # own `sleep 3`, so we don't poll it here.
        return (
            "curl -fsS --max-time 3 "
            f"http://localhost:{REMOTE_DEBUG_PORT}/json/version "
            "| grep -q Browser && echo available"
        )

    # ------------------------------------------------------------------
    # 3b. CLI tools
    # ------------------------------------------------------------------

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = (
            Path(__file__).resolve().parent.parent.parent
            / "tool_definitions"
            / "cli-anything-browser.json"
        )
        if not cli_path.exists():
            return []
        with open(cli_path, encoding="utf-8") as f:
            return json.load(f)

    def get_cli_gui_sync_hint(self) -> str:
        # DOMShell drives the live Chrome page; CLI actions ARE the GUI actions.
        # No sync hint needed.
        return ""

    # ------------------------------------------------------------------
    # 4. Task synthesis
    # ------------------------------------------------------------------

    def get_synthesis_prompt(self) -> str:
        return BROWSER_SYNTHESIS_PROMPT

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return BROWSER_TOOL_SEMANTIC_TOKENS

    # ------------------------------------------------------------------
    # 5. Validation hooks
    # ------------------------------------------------------------------

    def get_procedural_tokens(self) -> tuple[str, ...]:
        return (
            "step 1",
            "step 2",
            "first,",
            "then,",
            "next,",
            "finally,",
            "click ",
            "double-click",
            "right-click",
        )

    def get_transient_ui_tokens(self) -> tuple[str, ...]:
        return (
            "focused_element",
            "scroll_position",
            "hovered_link",
        )

    # ------------------------------------------------------------------
    # 6. Setup spec
    # ------------------------------------------------------------------

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        url = paths["launch_vm_path"]
        seed_filename = Path(paths["source_vm_path"]).name
        local_filename = Path(seed.local_path).name
        return {
            "files_to_place": [
                {
                    "resource_path": f"resources/{local_filename}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                # NOTE: the literal command here is what gets serialized into
                # task_package.json. The runtime build_launch_cmd above runs the
                # canonical version (with token export); this is the human
                # readable summary.
                "command": [
                    "google-chrome",
                    f"--user-data-dir={CHROME_PROFILE_DIR}",
                    f"--remote-debugging-port={REMOTE_DEBUG_PORT}",
                    url,
                ],
                "window_title": "Google Chrome",
                "post_launch": [
                    (
                        f"export DOMSHELL_TOKEN=\"$(cat {DOMSHELL_TOKEN_FILE})\" && "
                        f"nohup npx --yes @apireno/domshell "
                        f"--token \"$DOMSHELL_TOKEN\" --allow-write "
                        f"--port {DOMSHELL_HTTP_PORT} "
                        f"> {DOMSHELL_LOG_FILE} 2>&1 &"
                    ),
                    "sleep 3",
                ],
                "_meta": {
                    "seed_url": url,
                    "seed_kind": str(seed.metadata.get("kind", "")),
                },
            },
        }

    def build_seed_resource_spec(self, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        return {
            "local_path": f"resources/{Path(seed.local_path).name}",
            "vm_path": paths["source_vm_path"],
            "launch_vm_path": paths["launch_vm_path"],
            "format": seed.format,
            "url": paths["launch_vm_path"],
        }
