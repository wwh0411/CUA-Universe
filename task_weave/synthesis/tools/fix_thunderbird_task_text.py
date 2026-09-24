#!/usr/bin/env python3
from __future__ import annotations

import json
import re
from pathlib import Path


def main() -> None:
    base = Path("synthesis_output/thunderbird_20seed_400_fixed")
    for p in base.glob("*/*/task_package.json"):
        seed = p.parts[-3]
        data = json.loads(p.read_text())
        expected = data.get("expected") if isinstance(data.get("expected"), dict) else {}
        if seed == "thunderbird_local_account_setup_form":
            instruction = str(data.get("instruction", ""))
            for pattern in [
                r",?\s*then stop before attempting any network login or sign-in,?",
                r",?\s*stopping before any network login or password validation step,?",
                r"\s*Do not proceed to network login or account validation,?",
                r"\s*Stop before attempting any network login or sign-in verification,?",
                r",?\s*then stop before any network login or password validation step,?",
                r",?\s*stopping before any network login or validation step,?",
                r",?\s*stop before any network login or validation step,?",
            ]:
                instruction = re.sub(pattern, "", instruction, flags=re.I)
            instruction = re.sub(r"\s+", " ", instruction).replace("..", ".").replace(".,", ",").strip()
            if "leave the filled form visible" not in instruction.lower():
                instruction = instruction.rstrip(".") + ", and leave the filled form visible."
            instruction = re.sub(
                r"(,?\s*and leave the filled form visible\.){2,}$",
                ", and leave the filled form visible.",
                instruction,
                flags=re.I,
            )
            data["instruction"] = instruction
            data["task_guidance"] = (
                "Open Thunderbird and bring up the account setup form. Fill the visible name and email "
                "fields for anonym-x2024@outlook.com, then leave the filled form visible."
            )
            expected.pop("profile_path", None)
            data["expected"] = expected
        elif seed == "thunderbird_local_profile_management_tab":
            expected.pop("profile_dir", None)
            expected.pop("profile_path", None)
            expected["window_hint"] = "Thunderbird profile management or about:profiles page"
            data["expected"] = expected
            data["task_guidance"] = (
                "Open Thunderbird and navigate to the in-app profile management page, Troubleshooting "
                "Information, or about:profiles. Leave the profile management controls visible."
            )
        elif seed == "thunderbird_local_outgoing_server_review":
            data["task_guidance"] = (
                "Open Thunderbird Account Settings for the Outlook Local Fixture account and review the "
                "outgoing SMTP server entry for smtp-mail.outlook.com. Leave the relevant settings page visible."
            )
        elif seed == "thunderbird_local_remove_account":
            data["task_guidance"] = (
                "Open Thunderbird Account Settings, select the Outlook Local Fixture account, and use Account "
                "Actions to remove that local account fixture or leave the removal confirmation visible."
            )
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    issues: list[tuple[str, str, str, str]] = []
    for p in sorted(base.glob("*/*/task_package.json")):
        seed = p.parts[-3]
        data = json.loads(p.read_text())
        text = "\n".join(str(data.get(k, "")) for k in ["instruction", "task_guidance", "result_vm_path"])
        text += "\n" + json.dumps(data.get("expected", {}), ensure_ascii=False)
        if seed == "thunderbird_local_profile_management_tab" and re.search(r"/home/user/\.thunderbird/osworld\.default", text):
            issues.append((seed, p.parent.name, "profile_exact_path", data.get("instruction", "")[:100]))
        if seed == "thunderbird_local_filters_subfolders" and re.search(r"about:config|hidden preference|mail\.server\.default\.applyIncomingFilters", text):
            issues.append((seed, p.parent.name, "hidden_pref", data.get("instruction", "")[:100]))
        if seed in {"thunderbird_local_plain_signature", "thunderbird_local_reply_quote_plain"} and re.search(r"Address Book|mailing list|calendar event", text, re.I):
            issues.append((seed, p.parent.name, "contact_calendar_drift", data.get("instruction", "")[:100]))
        if seed == "thunderbird_local_account_setup_form" and re.search(r"Address Book|mailing list|send email|network login", text, re.I):
            issues.append((seed, p.parent.name, "account_setup_forbidden", data.get("instruction", "")[:100]))
        if seed in {"thunderbird_local_outgoing_server_review", "thunderbird_local_remove_account"} and re.search(r"automation@example\.com|localhost SMTP", text, re.I):
            issues.append((seed, p.parent.name, "wrong_account_fixture", data.get("instruction", "")[:100]))

    print("AUDIT_ISSUES", len(issues))
    for issue in issues[:20]:
        print(" | ".join(issue))


if __name__ == "__main__":
    main()
