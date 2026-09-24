"""Small compatibility helpers for synthesized task-package schemas."""

from __future__ import annotations

from typing import Any, Mapping


def task_instruction(task_package: Mapping[str, Any]) -> str:
    """Return the user-visible task text from supported package schemas.

    Most packages store ``instruction`` at the top level. Two legacy QGIS
    packages instead use either ``task.instruction`` or a string ``task``.
    Keeping this in one place prevents rollout and rejudge from silently
    sending an empty task to an agent or judge.
    """
    direct = task_package.get("instruction")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    task = task_package.get("task")
    if isinstance(task, Mapping):
        nested = task.get("instruction")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    if isinstance(task, str) and task.strip():
        return task.strip()
    return ""
