"""Thunderbird application adapter for file-based synthesis.

Thunderbird seeds are JSON scenario files. The GUI app does not open a seed
document; the seed describes realistic mail/contact/calendar intents that can
be exercised through Thunderbird's native CLI entry points and GUI.
"""

from __future__ import annotations

import json
import base64
import shlex
from pathlib import Path
from typing import Any

from task_weave.synthesis.agent_base import VMHandle
from task_weave.synthesis.adapters import register_adapter
from task_weave.synthesis.adapters.base import AppAdapter
from task_weave.synthesis.seed_manifest import SeedRecord


THUNDERBIRD_PROFILE_DIR = "/home/user/.thunderbird/osworld.default"


THUNDERBIRD_TOOL_SEMANTIC_TOKENS: dict[str, tuple[str, ...]] = {
    "thunderbird_app_open": ("open", "launch", "mail", "inbox", "main"),
    "thunderbird_app_help": ("help", "version", "command line", "supported"),
    "thunderbird_open_mail": ("mail", "main", "folder", "inbox", "local folders"),
    "thunderbird_compose_email": ("compose", "draft", "email", "message", "recipient", "subject", "body"),
    "thunderbird_compose_cc_bcc": ("cc", "bcc", "copy", "blind copy", "compose", "email"),
    "thunderbird_compose_attachment": ("attach", "attachment", "file", "compose", "email"),
    "thunderbird_mailto_email": ("mailto", "compose", "draft", "email", "link"),
    "thunderbird_xdg_email": ("xdg-email", "default mail", "compose", "handler"),
    "thunderbird_open_addressbook": ("address book", "contact", "contacts", "recipient"),
    "thunderbird_open_calendar": ("calendar", "event", "schedule", "invite"),
}


THUNDERBIRD_SYNTHESIS_PROMPT = """\
You are generating a single benchmark task for Mozilla Thunderbird.

You are given:
- a JSON seed scenario describing realistic email/contact/calendar work
- screenshots from exploring Thunderbird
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

## Constraints

1. Thunderbird starts from the GUI. The seed JSON is only scenario context and is already placed in /home/user/Documents/.
2. The instruction must be a natural user request, not a click-by-click script.
3. Prefer tasks that mirror OSWorld Thunderbird workflows but remain local and deterministic: visible email drafts, attachments, local folders, local message filters, theme/signature/reply preferences, profile UI, local mailbox state, and exporting/backing up local messages.
4. Do not require a real configured email account, incoming mail, network login, or actually sending mail unless the seed explicitly says an account is configured. Most tasks should ask for a ready-to-review draft rather than a sent message.
5. If the task involves "send email", phrase it as "prepare the email so it is ready to send" unless account_configured is true in the seed.
6. If the seed lists `settings_targets`, `local_folders`, `filters`, `mailbox_messages`, `message_state_tasks`, `export_tasks`, `profile_tasks`, or `account_tasks`, generate local profile tasks inspired by the reference examples. These must remain local to the VM profile and must not require online login.
7. Use only names, email addresses, subjects, preference keys, folder names, filter names, dates, mailbox folders, and attachment paths that appear in the seed metadata.
7a. If `safe_task_templates` is present, choose one of those templates as the task scope. Do not generate a task from a different Thunderbird feature just because a tool chain mentions it.
7b. Treat `forbidden_task_patterns` as hard exclusions. Do not mention those goals, UI paths, account names, profile paths, or preference names in the instruction, guidance, expected values, or verifier.
7c. Only generate account removal, SMTP review, identity, signature, or reply-preference tasks when the seed has a matching `account_fixtures` entry or explicitly names a GUI-visible target. Use the fixture's exact email, account_name, smtp_host, and identity fields; do not invent Outlook/Gmail accounts.
7d. Profile/about tasks should verify that profile management, troubleshooting, or about:profiles is visible. Do not require a specific profile filesystem path unless the seed explicitly has `require_exact_profile_path: true`.
7e. Search/select-message tasks must use subjects or terms from `mailbox_messages` in the same folder the task opens. Do not invent search terms.
8. CLI tools are native Thunderbird commands. They open or focus GUI windows; the final state must be visually confirmable in the GUI.
9. The verifier must be a Python function with entrypoint `verify(result, expected, **kwargs) -> float`.
10. Verifiers should be conservative because Thunderbird compose fields are GUI state. Good checks include:
   - using `wmctrl -l` to detect a Thunderbird or Write/Compose window
   - checking that any required attachment file exists
   - checking the scenario JSON exists at the seed_resource vm_path
   - checking local profile files under /home/user/.thunderbird/osworld.default such as prefs.js, msgFilterRules.dat, or Mail/Local Folders when the task explicitly asks for profile settings, folders, filters, local messages, or exports
   - returning partial credit for visible window readiness and deterministic files
11. Put deterministic paths such as the seed JSON, profile path, prefs path, local folders path, and attachment file in `expected`, then read them with `expected.get(...)` in verifier_code. Avoid hardcoding a path directly in verifier_code unless it is also `result_vm_path`.
12. Do not invent a verifier that reads Thunderbird internals unless the task explicitly changes a local profile file or creates a file on disk.
13. Keep tasks completable in 4-12 actions. Avoid combining unrelated workflows. A task should usually have one primary outcome: either a draft, a folder, a filter, a preference change, a profile tab/window, message marking, or an export.
14. `result_vm_path` can be the seed JSON path for GUI-state tasks, the prefs.js path for profile-setting tasks, the Local Folders directory for folder/message tasks, msgFilterRules.dat for filter tasks, or an explicit output path if the task creates an export/file.
15. The unchanged starting state should score 0 or low partial credit; opening the correct compose/address/calendar/settings window should increase the score.
16. Do not synthesize long checklist tasks that combine theme + signature + reply quote + folder + filter + compose. Those were too brittle in rollout. Split them into narrower OSWorld-like tasks.

Return ONLY one JSON block in this shape:
```json
{
  "instruction": "natural outcome-focused Thunderbird task",
  "why_this_task_fits_this_seed": "one concise sentence",
  "seed_id": "seed identifier",
  "seed_resource": {
    "local_path": "resources/<seed>.json",
    "vm_path": "/home/user/Documents/<seed>.json",
    "format": "json",
    "launch_vm_path": "thunderbird"
  },
  "light_setup_spec": {
    "files_to_place": [
      {
        "resource_path": "resources/<seed>.json",
        "path": "/home/user/Documents/<seed>.json"
      }
    ],
    "app_launch": {
      "command": ["thunderbird"],
      "window_title": "Thunderbird"
    }
  },
  "evaluator": {
    "kind": "python_verifier",
    "entrypoint": "verify"
  },
  "verifier_code": "import os, subprocess\\n\\ndef verify(result, expected, **kwargs):\\n    score = 0.0\\n    try:\\n        windows = subprocess.check_output(['bash', '-lc', 'wmctrl -l 2>/dev/null || true'], text=True, timeout=5)\\n    except Exception:\\n        windows = ''\\n    if 'Thunderbird' in windows or 'Write:' in windows or 'Compose' in windows:\\n        score += 0.5\\n    seed_path = expected.get('seed_path', result) if isinstance(expected, dict) else result\\n    if seed_path and os.path.exists(seed_path):\\n        score += 0.2\\n    return min(score, 1.0)",
  "task_guidance": "short operational hint, including a native Thunderbird CLI command when useful",
  "result_vm_path": "/home/user/Documents/<seed>.json",
  "expected": {
    "seed_path": "/home/user/Documents/<seed>.json",
    "window_hint": "Thunderbird compose window"
  },
  "snapshot": "desktop",
  "source": "file_based_synthesis",
  "related_apps": ["thunderbird"]
}
```
"""


@register_adapter
class ThunderbirdAdapter(AppAdapter):
    """Adapter for Mozilla Thunderbird native CLI + GUI workflows."""

    name = "thunderbird"
    supported_formats = ["json"]

    def _load_seed_json(self, seed: SeedRecord) -> dict[str, Any]:
        try:
            with open(seed.local_path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def introspect_seed(self, seed: SeedRecord, output_dir: Path) -> dict[str, Any]:
        data = self._load_seed_json(seed)
        contacts = data.get("contacts") or []
        draft = data.get("draft") or {}
        calendar = data.get("calendar_event") or {}
        attachments = data.get("attachments") or []
        settings_targets = data.get("settings_targets") or []
        local_folders = data.get("local_folders") or []
        filters = data.get("filters") or []
        mailbox_messages = data.get("mailbox_messages") or []
        message_state_tasks = data.get("message_state_tasks") or []
        export_tasks = data.get("export_tasks") or []
        profile_tasks = data.get("profile_tasks") or []
        account_tasks = data.get("account_tasks") or []
        account_fixtures = data.get("account_fixtures") or []
        meta = {
            "format": "json",
            "scenario_type": data.get("scenario_type", ""),
            "title": data.get("title", seed.seed_id),
            "reference_examples": data.get("reference_examples", []),
            "account_configured": bool(data.get("account_configured", False)),
            "profile": data.get("profile", {}),
            "contacts": contacts,
            "draft": draft,
            "calendar_event": calendar,
            "attachments": attachments,
            "settings_targets": settings_targets,
            "local_folders": local_folders,
            "filters": filters,
            "mailbox_messages": mailbox_messages,
            "message_state_tasks": message_state_tasks,
            "export_tasks": export_tasks,
            "profile_tasks": profile_tasks,
            "account_tasks": account_tasks,
            "account_fixtures": account_fixtures,
            "safe_task_templates": data.get("safe_task_templates", []),
            "forbidden_task_patterns": data.get("forbidden_task_patterns", []),
            "quality_notes": data.get("quality_notes", []),
            "cli_affordances": [
                "open main Thunderbird window",
                "open mail and local folders window",
                "open prefilled compose window",
                "open compose via mailto URI",
                "open address book",
                "open calendar",
            ],
            "safe_task_boundary": (
                "Prepare visible drafts and UI state. Do not require actual sending "
                "unless account_configured is true."
            ),
        }
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / f"{seed.seed_id}_metadata.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return meta

    def get_vm_paths(self, seed: SeedRecord) -> dict[str, str]:
        name = Path(seed.local_path).name or f"{seed.seed_id}.json"
        source_vm_path = f"/home/user/Documents/{name}"
        return {
            "source_vm_path": source_vm_path,
            "launch_vm_path": "thunderbird",
        }

    def prepare_seed_on_vm(self, vm: VMHandle, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        ok = vm.upload_file(seed.local_path, paths["source_vm_path"])
        if not ok:
            raise RuntimeError(f"Failed to upload Thunderbird seed to VM: {seed.local_path}")
        for command in self._profile_setup_commands():
            result = vm.shell(command, wait=0.2)
            if not result.get("ok"):
                raise RuntimeError(f"Failed to create Thunderbird profile fixture: {result.get('stderr')}")
        for command in self._profile_fixture_commands(seed):
            result = vm.shell(command, wait=0.2)
            if not result.get("ok"):
                raise RuntimeError(f"Failed to create Thunderbird local fixture: {result.get('stderr')}")
        for command in self._attachment_setup_commands(seed):
            result = vm.shell(command, wait=0.2)
            if not result.get("ok"):
                raise RuntimeError(f"Failed to create Thunderbird attachment fixture: {result.get('stderr')}")
        return paths

    def build_launch_cmd(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        return f"DISPLAY=:0 {self._launch_cli(seed)} > /tmp/thunderbird.log 2>&1 &"

    def get_post_launch_commands(self, seed: SeedRecord, vm_paths: dict[str, str]) -> list[str]:
        return self._attachment_setup_commands(seed)

    def _profile_setup_commands(self) -> list[str]:
        prefs = """\
user_pref("app.update.enabled", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("calendar.integration.notify", false);
user_pref("mail.account.account1.identities", "id1");
user_pref("mail.account.account1.server", "server1");
user_pref("mail.accountmanager.accounts", "account1");
user_pref("mail.accountmanager.defaultaccount", "account1");
user_pref("mail.identity.id1.email", "automation@example.com");
user_pref("mail.identity.id1.fullName", "OSWorld User");
user_pref("mail.identity.id1.smtpServer", "smtp1");
user_pref("mail.provider.enabled", false);
user_pref("mail.server.server1.directory", "/home/user/.thunderbird/osworld.default/Mail/Local Folders");
user_pref("mail.server.server1.hostname", "Local Folders");
user_pref("mail.server.server1.name", "Local Folders");
user_pref("mail.server.server1.type", "none");
user_pref("mail.server.server1.userName", "nobody");
user_pref("mail.shell.checkDefaultClient", false);
user_pref("mail.smtp.defaultserver", "smtp1");
user_pref("mail.smtpserver.smtp1.hostname", "localhost");
user_pref("mail.smtpserver.smtp1.port", 25);
user_pref("mail.smtpserver.smtp1.username", "automation@example.com");
user_pref("mail.smtpservers", "smtp1");
user_pref("mailnews.start_page.enabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
"""
        return [
            (
                f"mkdir -p {THUNDERBIRD_PROFILE_DIR}/Mail/'Local Folders' && "
                f"cat > {THUNDERBIRD_PROFILE_DIR}/prefs.js <<'EOF'\n{prefs}EOF\n"
                f"cp {THUNDERBIRD_PROFILE_DIR}/prefs.js {THUNDERBIRD_PROFILE_DIR}/user.js"
            )
        ]

    def _attachment_setup_commands(self, seed: SeedRecord) -> list[str]:
        commands: list[str] = []
        for item in self._load_seed_json(seed).get("attachments") or []:
            if not isinstance(item, dict):
                continue
            vm_path = str(item.get("vm_path") or "").strip()
            content = str(item.get("content") or "")
            if not vm_path or not content:
                continue
            encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
            commands.append(
                f"mkdir -p {shlex.quote(str(Path(vm_path).parent))} && "
                f"printf %s {shlex.quote(encoded)} | base64 -d > {shlex.quote(vm_path)}"
            )
        return commands

    def _profile_fixture_commands(self, seed: SeedRecord) -> list[str]:
        data = self._load_seed_json(seed)
        payload = base64.b64encode(json.dumps(data).encode("utf-8")).decode("ascii")
        script = f"""\
import base64
import json
import os
from pathlib import Path

data = json.loads(base64.b64decode({payload!r}).decode("utf-8"))
profile = Path({THUNDERBIRD_PROFILE_DIR!r})
local_root = profile / "Mail" / "Local Folders"
local_root.mkdir(parents=True, exist_ok=True)
prefs_path = profile / "prefs.js"

def touch_folder(name: str) -> None:
    parts = [p.strip() for p in str(name or "").strip().strip("/").split("/") if p.strip()]
    if not parts:
        return
    parent = local_root
    for index, part in enumerate(parts):
        folder_file = parent / part
        folder_file.parent.mkdir(parents=True, exist_ok=True)
        folder_file.touch(exist_ok=True)
        (parent / f"{{part}}.msf").touch(exist_ok=True)
        if index < len(parts) - 1:
            parent = parent / f"{{part}}.sbd"
            parent.mkdir(parents=True, exist_ok=True)

def folder_path(name: str) -> Path:
    parts = [p.strip() for p in str(name or "").strip().strip("/").split("/") if p.strip()]
    if not parts:
        return local_root / "Inbox"
    parent = local_root
    for part in parts[:-1]:
        parent = parent / f"{{part}}.sbd"
    return parent / parts[-1]

def message_block(index: int, message: dict) -> str:
    subject = str(message.get("subject") or f"Local message {{index}}")
    sender = str(message.get("from") or "newsletter@example.com")
    recipient = str(message.get("to") or "automation@example.com")
    body = str(message.get("body") or subject)
    msgid = str(message.get("message_id") or f"local-{{index}}@osworld.example")
    status = str(message.get("x_mozilla_status") or "0001")
    status2 = str(message.get("x_mozilla_status2") or "00000000")
    return (
        f"From - Fri Jun 05 00:00:{{index:02d}} 2026\\n"
        f"X-Mozilla-Status: {{status}}\\n"
        f"X-Mozilla-Status2: {{status2}}\\n"
        f"Message-ID: <{{msgid}}>\\n"
        f"From: {{sender}}\\n"
        f"To: {{recipient}}\\n"
        f"Subject: {{subject}}\\n"
        "Date: Fri, 05 Jun 2026 00:00:00 +0000\\n"
        "Content-Type: text/plain; charset=UTF-8\\n"
        "\\n"
        f"{{body}}\\n\\n"
    )

for folder in data.get("preexisting_local_folders") or []:
    touch_folder(folder)

messages_by_folder = {{}}
for message in data.get("mailbox_messages") or []:
    if not isinstance(message, dict):
        continue
    folder = str(message.get("folder") or "Inbox").strip()
    if not folder:
        continue
    messages_by_folder.setdefault(folder, []).append(message)

for folder, messages in messages_by_folder.items():
    touch_folder(folder)
    folder_file = folder_path(folder)
    folder_file.parent.mkdir(parents=True, exist_ok=True)
    with folder_file.open("w", encoding="utf-8") as f:
        for idx, message in enumerate(messages, 1):
            f.write(message_block(idx, message))
    (folder_file.parent / f"{{folder_file.name}}.msf").touch(exist_ok=True)

addressbook = data.get("addressbook_contacts") or data.get("contacts") or []
if addressbook:
    cards = profile / "abook.sqlite.fixture.json"
    cards.write_text(json.dumps(addressbook, ensure_ascii=False, indent=2), encoding="utf-8")

account_fixtures = [a for a in data.get("account_fixtures") or [] if isinstance(a, dict)]
if account_fixtures:
    prefs = prefs_path.read_text(encoding="utf-8") if prefs_path.exists() else ""
    accounts = ["account1"]
    smtp_servers = ["smtp1"]
    lines = []
    for offset, account in enumerate(account_fixtures, 2):
        email = str(account.get("email") or f"user{{offset}}@example.com")
        name = str(account.get("account_name") or email)
        full_name = str(account.get("full_name") or "OSWorld User")
        incoming_host = str(account.get("incoming_host") or "localhost")
        incoming_type = str(account.get("incoming_type") or "imap")
        smtp_host = str(account.get("smtp_host") or "localhost")
        server_key = f"server{{offset}}"
        account_key = f"account{{offset}}"
        identity_key = f"id{{offset}}"
        smtp_key = f"smtp{{offset}}"
        accounts.append(account_key)
        smtp_servers.append(smtp_key)
        incoming_dir = profile / "ImapMail" / incoming_host
        incoming_dir.mkdir(parents=True, exist_ok=True)
        lines.extend([
            f'user_pref("mail.account.{{account_key}}.identities", "{{identity_key}}");',
            f'user_pref("mail.account.{{account_key}}.server", "{{server_key}}");',
            f'user_pref("mail.identity.{{identity_key}}.email", "{{email}}");',
            f'user_pref("mail.identity.{{identity_key}}.fullName", "{{full_name}}");',
            f'user_pref("mail.identity.{{identity_key}}.smtpServer", "{{smtp_key}}");',
            f'user_pref("mail.server.{{server_key}}.directory", "{{incoming_dir}}");',
            f'user_pref("mail.server.{{server_key}}.hostname", "{{incoming_host}}");',
            f'user_pref("mail.server.{{server_key}}.name", "{{name}}");',
            f'user_pref("mail.server.{{server_key}}.type", "{{incoming_type}}");',
            f'user_pref("mail.server.{{server_key}}.userName", "{{email}}");',
            f'user_pref("mail.smtpserver.{{smtp_key}}.authMethod", 3);',
            f'user_pref("mail.smtpserver.{{smtp_key}}.hostname", "{{smtp_host}}");',
            f'user_pref("mail.smtpserver.{{smtp_key}}.port", 587);',
            f'user_pref("mail.smtpserver.{{smtp_key}}.try_ssl", 2);',
            f'user_pref("mail.smtpserver.{{smtp_key}}.username", "{{email}}");',
        ])
    lines.extend([
        f'user_pref("mail.accountmanager.accounts", "{{",".join(accounts)}}");',
        f'user_pref("mail.accountmanager.defaultaccount", "{{accounts[-1]}}");',
        f'user_pref("mail.smtp.defaultserver", "{{smtp_servers[-1]}}");',
        f'user_pref("mail.smtpservers", "{{",".join(smtp_servers)}}");',
    ])
    prefs = prefs.rstrip() + "\\n" + "\\n".join(lines) + "\\n"
    prefs_path.write_text(prefs, encoding="utf-8")
    (profile / "user.js").write_text(prefs, encoding="utf-8")

fixture_summary = {{
    "preexisting_local_folders": data.get("preexisting_local_folders") or [],
    "target_local_folders": data.get("local_folders") or [],
    "mailbox_message_count": sum(len(v) for v in messages_by_folder.values()),
    "mailbox_folders": sorted(messages_by_folder),
    "filters": data.get("filters") or [],
    "settings_targets": data.get("settings_targets") or [],
    "account_fixtures": account_fixtures,
    "safe_task_templates": data.get("safe_task_templates") or [],
}}
(profile / "osworld_fixture_summary.json").write_text(
    json.dumps(fixture_summary, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
"""
        return ["python3 - <<'PY'\n" + script + "PY"]

    def _launch_cli(self, seed: SeedRecord) -> str:
        data = self._load_seed_json(seed)
        scenario_type = str(data.get("scenario_type") or "")
        if scenario_type == "contacts_calendar":
            return f"thunderbird --profile {shlex.quote(THUNDERBIRD_PROFILE_DIR)} -calendar"
        if scenario_type in {
            "profile_settings",
            "local_folders",
            "filters",
            "mailbox_management",
            "message_state",
            "account_profile",
            "export_backup",
            "profile_ui",
        }:
            return f"thunderbird --profile {shlex.quote(THUNDERBIRD_PROFILE_DIR)}"

        draft = data.get("draft") if isinstance(data.get("draft"), dict) else {}
        to_value = str(draft.get("to") or "")
        subject = str(draft.get("subject") or "")
        body_points = draft.get("body_points") or []
        body = "\n".join(str(point) for point in body_points if point)
        fields = [
            f"to='{self._compose_escape(to_value)}'",
            f"subject='{self._compose_escape(subject)}'",
            f"body='{self._compose_escape(body)}'",
        ]
        cc_value = str(draft.get("cc") or "")
        if cc_value:
            fields.insert(1, f"cc='{self._compose_escape(cc_value)}'")
        attachments = data.get("attachments") or []
        if attachments and isinstance(attachments[0], dict):
            attachment_path = str(attachments[0].get("vm_path") or "")
            if attachment_path:
                fields.append(f"attachment='{self._compose_escape(attachment_path)}'")
        return (
            f"thunderbird --profile {shlex.quote(THUNDERBIRD_PROFILE_DIR)} "
            "-compose " + shlex.quote(",".join(fields))
        )

    def _launch_command_list(self, seed: SeedRecord) -> list[str]:
        data = self._load_seed_json(seed)
        scenario_type = str(data.get("scenario_type") or "")
        if scenario_type == "contacts_calendar":
            return ["thunderbird", "--profile", THUNDERBIRD_PROFILE_DIR, "-calendar"]
        return ["sh", "-lc", self._launch_cli(seed)]

    @staticmethod
    def _compose_escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def build_kill_cmd(self) -> str:
        return "pkill -f thunderbird || true"

    def build_exploration_hint(self, seed: SeedRecord, vm_paths: dict[str, str]) -> str:
        data = self._load_seed_json(seed)
        title = data.get("title", seed.seed_id)
        return (
            f"Explore Thunderbird for this scenario: {title}. "
            f"Seed JSON: {vm_paths['source_vm_path']}. "
            "Focus on native CLI-to-GUI workflows: opening the main mail UI, "
            "opening prefilled compose windows, using mailto/default-mail commands, "
            "opening Address Book, opening Calendar, attaching existing files, "
            "working with Local Folders, Message Filters, Settings, profile/about pages, "
            "local message state, and confirming that command-line actions are visible in the GUI. "
            "Avoid depending on a configured mail account unless the seed says one exists."
        )

    def get_app_description(self) -> str:
        return (
            "Mozilla Thunderbird is a desktop email, contacts, and calendar application. "
            "Its native command line can launch or focus the GUI, open a prefilled email "
            "compose window, handle mailto links, open Address Book, and open Calendar. "
            "For benchmark tasks, the reliable workflow is CLI-assisted GUI work: use "
            "CLI to create the correct visible window, then use the GUI to review, edit, "
            "attach files, prepare the message, create folders, configure filters, adjust "
            "local preferences, mark local messages, or export local mailbox content. A "
            "configured online mail account should not be assumed."
        )

    def get_app_launch_wait(self) -> float:
        return 18.0

    def get_readiness_command(self) -> str | None:
        return "pgrep -f thunderbird >/dev/null"

    def get_exploration_goals(self) -> list[str | dict[str, Any]]:
        return [
            {
                "name": "thunderbird_compose_workflows",
                "prompt": (
                    "Goal: explore email compose workflows through Thunderbird native CLI and GUI.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Use thunderbird -compose to open a prefilled draft\n"
                    "- Try To, Cc, Bcc, Subject, Body, and attachment fields\n"
                    "- Confirm the compose window is visible and editable\n"
                    "- Check whether Save/Close draft behavior is available without an account\n"
                    "- Prefer single-outcome draft/attachment tasks rather than mixing folders and filters\n"
                    "Target tool families:\n"
                    "- thunderbird_compose_email\n"
                    "- thunderbird_compose_cc_bcc\n"
                    "- thunderbird_compose_attachment"
                ),
            },
            {
                "name": "thunderbird_mailto_default_handler",
                "prompt": (
                    "Goal: explore mailto and default mail handler workflows.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Open a compose window from a mailto URI\n"
                    "- Try xdg-email with subject/body\n"
                    "- Compare whether the GUI fields match the command inputs\n"
                    "- Identify quoting or URL-encoding issues that affect reliability\n"
                    "Target tool families:\n"
                    "- thunderbird_mailto_email\n"
                    "- thunderbird_xdg_email"
                ),
            },
            {
                "name": "thunderbird_contacts_calendar",
                "prompt": (
                    "Goal: explore non-mail windows reachable from Thunderbird CLI.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Open Address Book and inspect contact creation/edit affordances\n"
                    "- Open Calendar and inspect event creation/edit affordances\n"
                    "- Verify whether these windows/tabs are visible after native CLI calls\n"
                    "Target tool families:\n"
                    "- thunderbird_open_addressbook\n"
                    "- thunderbird_open_calendar"
                ),
            },
            {
                "name": "thunderbird_local_profile_workflows",
                "prompt": (
                    "Goal: explore local Thunderbird profile workflows inspired by OSWorld tasks.\n"
                    "Prioritize these UI states and actions:\n"
                    "- Create Local Folders and inspect existing local mailbox folders\n"
                    "- Open Message Filters and create/edit filter rules\n"
                    "- Open Settings/Add-ons and Themes/Account Settings for dark mode, signature, reply quote, and filter options\n"
                    "- Open profile/about pages if available from the app UI\n"
                    "- Inspect local messages for star/read/message-list operations and export/save affordances\n"
                    "Target tool families:\n"
                    "- create_local_folder_gui\n"
                    "- create_message_filter_gui\n"
                    "- change_thunderbird_preference_gui\n"
                    "- mark_local_message_gui\n"
                    "- export_local_messages_gui"
                ),
            },
        ]

    def get_synthesis_prompt(self) -> str:
        return THUNDERBIRD_SYNTHESIS_PROMPT

    def get_cli_registry(self) -> list[dict[str, Any]]:
        cli_path = Path(__file__).resolve().parent.parent.parent / "tool_definitions" / "thunderbird-cli.json"
        if not cli_path.exists():
            return []
        with open(cli_path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []

    def get_tool_semantic_tokens(self) -> dict[str, tuple[str, ...]]:
        return THUNDERBIRD_TOOL_SEMANTIC_TOKENS

    def allow_reuse_compatible_chains(self) -> bool:
        """Thunderbird has narrow seed scopes; reuse compatible chains for volume."""
        return True

    def is_tool_chain_compatible_with_seed(self, seed: SeedRecord, chain: dict[str, Any]) -> bool:
        data = self._load_seed_json(seed)
        tools = [tool for tool in chain.get("tools", []) if isinstance(tool, dict)]
        if not tools:
            return False

        categories = {
            category
            for tool in tools
            for category in self._tool_categories(tool)
        }
        categories.discard("open")
        if not categories:
            return True

        allowed = self._allowed_categories_for_seed(seed, data)
        disallowed = categories - allowed
        if disallowed:
            return False

        tool_text = " ".join(
            f"{tool.get('name', '')} {tool.get('description', '')}".lower()
            for tool in tools
        )
        scenario_type = str(data.get("scenario_type") or seed.metadata.get("scenario_type") or "")
        if scenario_type == "account_profile" and not seed.seed_id.endswith("account_setup_form"):
            if "account" not in categories:
                return False
            if any(token in tool_text for token in ("theme", "add-on", "addons", "signature", "reply", "quote", "composition", "calendar", "address book")):
                return False
        if seed.seed_id.endswith("account_setup_form"):
            if any(token in tool_text for token in ("theme", "add-on", "addons", "signature", "reply", "quote", "composition", "calendar", "address book", "mailing list")):
                return False
            if not any(token in tool_text for token in ("account", "setup", "settings")):
                return False
        if scenario_type == "profile_settings":
            if self._seed_mentions(data, ("signature",)) and not self._seed_mentions(data, ("reply", "quote")):
                if any(token in tool_text for token in ("theme", "add-on", "addons", "calendar", "address book")):
                    return False
                if any(token in tool_text for token in ("reply", "quote", "composition")):
                    return False
                if not any(token in tool_text for token in ("signature", "account")):
                    return False
            elif self._seed_mentions(data, ("reply", "quote", "composition")):
                if any(token in tool_text for token in ("theme", "add-on", "addons", "calendar", "address book", "signature")):
                    return False
                if not any(token in tool_text for token in ("reply", "quote", "composition", "account")):
                    return False
            elif self._seed_mentions(data, ("theme", "dark")):
                if any(token in tool_text for token in ("signature", "reply", "quote", "composition", "account", "calendar", "address book", "remove account")):
                    return False

        # Account/profile preference tasks must be backed by a visible account
        # fixture or by an explicit local account setup seed.
        account_sensitive = {"account", "profile_settings"} & categories
        if account_sensitive:
            has_fixture = bool(data.get("account_fixtures"))
            is_setup_form = seed.seed_id.endswith("account_setup_form")
            is_theme_only = bool(categories == {"profile_settings"} and self._seed_mentions(data, ("theme", "dark")))
            if not (has_fixture or is_setup_form or is_theme_only):
                return False

        return True

    def _allowed_categories_for_seed(self, seed: SeedRecord, data: dict[str, Any]) -> set[str]:
        scenario_type = str(data.get("scenario_type") or seed.metadata.get("scenario_type") or "")
        seed_id = seed.seed_id

        if scenario_type == "email_attachment":
            return {"compose"}
        if scenario_type == "local_folders":
            return {"folder"}
        if scenario_type == "filters":
            return {"folder", "filter"}
        if scenario_type == "mailbox_management":
            return {"mailbox", "message"}
        if scenario_type == "profile_ui":
            return {"profile_ui", "profile_settings", "account"}
        if scenario_type == "export_backup":
            return {"mailbox", "export"}
        if scenario_type == "message_state":
            return {"mailbox", "message"}
        if scenario_type == "contacts_calendar":
            if data.get("calendar_event") or "calendar" in seed_id:
                return {"calendar"}
            return {"contact"}
        if scenario_type == "account_profile":
            if seed_id.endswith("account_setup_form"):
                return {"account", "profile_settings"}
            return {"account", "profile_settings"}
        if scenario_type == "profile_settings":
            if self._seed_mentions(data, ("signature", "reply", "quote", "composition")):
                return {"profile_settings", "account"}
            return {"profile_settings"}
        return {"compose", "contact", "calendar", "folder", "filter", "mailbox", "message", "export", "profile_settings", "profile_ui", "account"}

    def _tool_categories(self, tool: dict[str, Any]) -> set[str]:
        name = str(tool.get("name") or "").lower()
        desc = str(tool.get("description") or "").lower()
        text = f"{name} {desc}"
        categories: set[str] = set()

        if name in {"thunderbird_app_open", "thunderbird_app_help", "thunderbird_open_mail"}:
            return {"open"}
        if any(token in name for token in ("compose", "mailto", "xdg_email", "attachment", "attach", "draft", "recipient")):
            categories.add("compose")
        if any(token in name for token in ("addressbook", "address_book", "contact", "mailing_list")):
            categories.add("contact")
        if any(token in name for token in ("calendar", "event")):
            categories.add("calendar")
        if any(token in name for token in ("create_local_folder", "new_folder", "folder_tree")):
            categories.add("folder")
        if "filter" in name:
            categories.add("filter")
        if any(token in name for token in ("message_list", "local_message", "inbox", "mailbox", "search")):
            categories.add("mailbox")
        if any(token in name for token in ("star", "read", "unread", "mark")):
            categories.add("message")
        if any(token in name for token in ("export", "backup", "eml", "save_as")):
            categories.add("export")
        if any(token in name for token in ("preference", "settings", "theme", "signature", "reply", "quote", "composition", "add_ons", "addons")):
            categories.add("profile_settings")
        if any(token in name for token in ("profile_management", "about_profiles", "troubleshooting")):
            categories.add("profile_ui")
        if any(token in name for token in ("account", "smtp", "outgoing_server", "identity", "remove_account")):
            categories.add("account")

        if categories:
            return categories

        if any(token in text for token in ("compose", "mailto", "xdg-email", "attachment", "attach", "draft", "recipient")):
            categories.add("compose")
        if any(token in text for token in ("addressbook", "address book", "contact", "mailing list")):
            categories.add("contact")
        if any(token in text for token in ("calendar", "event", "schedule")):
            categories.add("calendar")
        if any(token in text for token in ("local folder", "new folder", "create folder")):
            categories.add("folder")
        if "filter" in text:
            categories.add("filter")
        if any(token in text for token in ("message list", "local message", "inbox", "mailbox", "search")):
            categories.add("mailbox")
        if any(token in text for token in ("star", "read", "unread", "mark")):
            categories.add("message")
        if any(token in text for token in ("export", "backup", ".eml", "save as")):
            categories.add("export")
        if any(token in text for token in ("preference", "settings", "theme", "signature", "reply", "quote", "composition", "add-ons", "addons")):
            categories.add("profile_settings")
        if any(token in text for token in ("profile management", "about:profiles", "troubleshooting", "profiles page")):
            categories.add("profile_ui")
        if any(token in text for token in ("account", "smtp", "outgoing server", "identity", "remove account")):
            categories.add("account")

        return categories or {"open"}

    def get_seed_fallback_tool_chains(self, seed: SeedRecord) -> list[dict[str, Any]]:
        data = self._load_seed_json(seed)
        scenario_type = str(data.get("scenario_type") or seed.metadata.get("scenario_type") or "")
        seed_id = seed.seed_id

        def tool(name: str, description: str, mode: str = "gui") -> dict[str, str]:
            return {"name": name, "description": description, "mode": mode}

        app_open = tool(
            "thunderbird_app_open",
            "Open or focus the Thunderbird main window for the local profile.",
            "cli",
        )
        mail_open = tool(
            "thunderbird_open_mail",
            "Open Thunderbird's mail window and folder pane for the local profile.",
            "cli",
        )

        if scenario_type == "profile_ui":
            return [{
                "task_hint": "Open about:profiles or Troubleshooting Information and leave profile management controls visible.",
                "tools": [
                    app_open,
                    tool("open_profile_management_gui", "Open Thunderbird's in-app profile management or about:profiles page."),
                ],
            }]
        if seed_id.endswith("account_setup_form"):
            return [{
                "task_hint": "Open the account setup form and fill the requested local name/email fields without signing in.",
                "tools": [
                    app_open,
                    tool("open_account_setup_form_gui", "Open Thunderbird's account setup form and fill visible name and email fields."),
                ],
            }]
        if seed_id.endswith("remove_account"):
            return [{
                "task_hint": "Use Account Settings to remove or prepare removal of the fixture account named in the seed.",
                "tools": [
                    mail_open,
                    tool("open_account_settings_gui", "Open Thunderbird Account Settings for the configured fixture account."),
                    tool("remove_account_gui", "Use Account Actions to remove the selected local account fixture."),
                ],
            }]
        if seed_id.endswith("outgoing_server_review"):
            return [{
                "task_hint": "Open Account Settings and review the outgoing SMTP server fixture named in the seed.",
                "tools": [
                    mail_open,
                    tool("open_account_settings_gui", "Open Thunderbird Account Settings for the configured fixture account."),
                    tool("review_outgoing_server_settings_gui", "Open Outgoing Server settings and inspect the SMTP host for the fixture account."),
                ],
            }]
        if scenario_type == "profile_settings" and self._seed_mentions(data, ("signature",)):
            return [{
                "task_hint": "Open Account Settings and set the plain text signature value named in the seed.",
                "tools": [
                    mail_open,
                    tool("open_account_settings_gui", "Open Thunderbird Account Settings for the local account fixture."),
                    tool("navigate_to_account_signature_settings", "Open the account identity signature section and edit the signature field."),
                ],
            }]
        if scenario_type == "profile_settings" and self._seed_mentions(data, ("reply", "quote", "composition")):
            return [{
                "task_hint": "Open Account Settings Composition & Addressing and set the reply quote behavior named in the seed.",
                "tools": [
                    mail_open,
                    tool("open_account_settings_gui", "Open Thunderbird Account Settings for the local account fixture."),
                    tool("configure_composition_setting", "Change the visible account Composition & Addressing reply setting."),
                ],
            }]
        return []

    def _seed_mentions(self, data: dict[str, Any], tokens: tuple[str, ...]) -> bool:
        haystack = json.dumps(
            {
                "title": data.get("title"),
                "scenario_type": data.get("scenario_type"),
                "settings_targets": data.get("settings_targets"),
                "safe_task_templates": data.get("safe_task_templates"),
                "account_tasks": data.get("account_tasks"),
                "quality_notes": data.get("quality_notes"),
            },
            ensure_ascii=False,
        ).lower()
        return any(token in haystack for token in tokens)

    def get_gui_whitelist(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "edit_compose_body_in_gui",
                "match": ["compose", "body", "message", "write", "draft"],
                "description": "Edit the visible Thunderbird compose message body in the GUI.",
            },
            {
                "name": "add_attachment_in_compose_gui",
                "match": ["attach", "attachment", "paperclip", "file"],
                "description": "Use the compose window attachment controls to add a file.",
            },
            {
                "name": "create_calendar_event_gui",
                "match": ["calendar", "event", "new event", "schedule"],
                "description": "Create or edit a Thunderbird calendar event through the GUI.",
            },
            {
                "name": "change_thunderbird_preference_gui",
                "match": ["settings", "preferences", "dark mode", "signature", "quote"],
                "description": "Open Thunderbird settings/preferences and change a local profile option such as theme, signature, or reply quote behavior.",
            },
            {
                "name": "create_local_folder_gui",
                "match": ["local folder", "folder", "create folder", "new folder"],
                "description": "Create a named folder under Thunderbird Local Folders through the folder tree context menu.",
            },
            {
                "name": "create_message_filter_gui",
                "match": ["message filter", "filter", "move", "forward", "subject contains"],
                "description": "Open Thunderbird Message Filters and create a local rule such as moving or forwarding messages based on conditions.",
            },
            {
                "name": "open_message_filters_gui",
                "match": ["message filters", "tools", "filter rules", "manage filters"],
                "description": "Open the Thunderbird Message Filters dialog from the application menu or Tools menu.",
            },
            {
                "name": "open_account_settings_gui",
                "match": ["account settings", "identity", "signature", "smtp", "reply"],
                "description": "Open Thunderbird Account Settings for the local profile and inspect identity, signature, composition, or SMTP-related settings.",
            },
            {
                "name": "open_addons_themes_gui",
                "match": ["add-ons", "themes", "dark", "compact dark", "appearance"],
                "description": "Open Thunderbird Add-ons and Themes and choose or inspect an installed theme.",
            },
            {
                "name": "open_profile_management_gui",
                "match": ["about profiles", "profile management", "profiles", "troubleshooting"],
                "description": "Open Thunderbird's in-app profile management or about profiles page rather than the startup profile chooser.",
            },
            {
                "name": "mark_local_message_gui",
                "match": ["star", "read", "unread", "message list", "local message"],
                "description": "Select messages in a local Thunderbird folder and change their visible state such as starring or read/unread.",
            },
            {
                "name": "export_local_messages_gui",
                "match": ["export", "save as", "eml", "backup", "messages"],
                "description": "Select local Thunderbird messages and save or export them as files to a requested local folder.",
            },
            {
                "name": "remove_account_gui",
                "match": ["remove account", "account actions", "account settings"],
                "description": "Use Thunderbird Account Settings to remove or inspect removal controls for a local account fixture.",
            },
        ]

    def get_cli_gui_sync_hint(self) -> str:
        return (
            "- **Thunderbird CLI↔GUI behavior:**\n"
            "  Native Thunderbird CLI commands open or focus GUI windows directly; "
            "there is no separate file reload step.\n"
            "  After every CLI command, wait for the Thunderbird/Write/Address Book/"
            "Calendar window to appear and visually confirm the requested fields.\n"
            "  Do not terminate immediately after a CLI command if the compose window "
            "is not visible or the fields are not populated.\n"
            "  Unless the task explicitly says an account is configured, prepare a "
            "ready-to-send draft but do not require actually sending mail."
        )

    def build_light_setup_spec(self, seed: SeedRecord) -> dict[str, Any]:
        paths = self.get_vm_paths(seed)
        local_filename = Path(seed.local_path).name
        spec = {
            "files_to_place": [
                {
                    "resource_path": f"resources/{local_filename}",
                    "path": paths["source_vm_path"],
                }
            ],
            "app_launch": {
                "command": self._launch_command_list(seed),
                "window_title": "Thunderbird",
                "pre_launch": [
                    *self._profile_setup_commands(),
                    *self._profile_fixture_commands(seed),
                    *self._attachment_setup_commands(seed),
                ],
                "_meta": {
                    "seed_json": paths["source_vm_path"],
                    "native_cli": True,
                },
            },
        }
        cli_registry = self.get_cli_registry()
        if cli_registry:
            spec["cli_tools"] = [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "usage": t.get("usage", ""),
                    "params": dict(t.get("params", {})),
                }
                for t in cli_registry
            ]
        return spec

    def build_seed_resource_spec(self, seed: SeedRecord) -> dict[str, str]:
        paths = self.get_vm_paths(seed)
        return {
            "local_path": f"resources/{Path(seed.local_path).name}",
            "vm_path": paths["source_vm_path"],
            "launch_vm_path": paths["launch_vm_path"],
            "format": seed.format,
        }
