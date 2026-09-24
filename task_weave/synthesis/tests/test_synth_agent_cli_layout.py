"""Unit tests for the CLI-result placement in SynthExecutionAgent.predict.

Verifies that historical CLI stdout/rc is attached to the user message that
shows the screenshot taken AFTER that CLI executed (i.e. step K's CLI result
appears as a `{"type": "text"}` content item BEFORE the image_url of step
K+1's user message), and that the trailing `# Previous CLI Results:` block
no longer exists.
"""
from __future__ import annotations

import os
import sys

# Allow `mm_agents` import when running tests directly from this directory.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_THIS_DIR)
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

from mm_agents.synth_execution_agent import SynthExecutionAgent, _cli_text_item


def _make_agent(max_image_history: int = 3) -> SynthExecutionAgent:
    agent = SynthExecutionAgent(
        model="dummy",
        api_key="x",
        base_url="http://localhost",
        max_steps=20,
        max_image_history=max_image_history,
        thinking=True,
    )
    return agent


def _canned_assistant_response(action_text: str, code_text: str) -> dict:
    """Return a fake LLM message dict the parser can digest."""
    return {
        "content": f"## Action:\n{action_text}\n## Code:\n```python\n{code_text}\n```\n",
        "reasoning_content": "think...",
    }


def _seed_history(agent: SynthExecutionAgent, history: list[dict]) -> None:
    """Pre-populate agent.observations/actions/cots from a compact spec.

    Each entry: {"action": str, "thought": str, "obs_marker": bytes}.
    `action` may already include the CLI sentinel '→ [rc=..., output=...]'.
    """
    for h in history:
        agent.observations.append({"screenshot": h["obs_marker"]})
        agent.actions.append(h["action"])
        agent.cots.append({"thought": h.get("thought", ""), "action": h["action"]})


def _call_predict_with_mocked_llm(agent: SynthExecutionAgent, current_obs_bytes: bytes,
                                  llm_action: str = "Click somewhere",
                                  llm_code: str = "pyautogui.click(100,100)") -> None:
    """Invoke predict() with _call_llm patched to return a canned response."""
    canned = _canned_assistant_response(llm_action, llm_code)
    agent._call_llm = lambda messages: canned  # type: ignore[assignment]
    agent.predict(
        instruction="Do the thing.",
        obs={"screenshot": current_obs_bytes},
        task_guidance=None,
        step_idx=len(agent.actions) + 1,
    )


def _user_messages(agent: SynthExecutionAgent) -> list[dict]:
    return [m for m in agent.last_messages_raw if m["role"] == "user"]


def _all_text(agent: SynthExecutionAgent) -> str:
    out: list[str] = []
    for m in agent.last_messages_raw:
        c = m.get("content")
        if isinstance(c, str):
            out.append(c)
        elif isinstance(c, list):
            for it in c:
                if isinstance(it, dict) and it.get("type") == "text":
                    out.append(it.get("text", ""))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_no_cli_history_yields_clean_last_user():
    """No CLI anywhere -> no CLI text items; trailing CLI block absent."""
    agent = _make_agent(max_image_history=3)
    _seed_history(agent, [
        {"action": "Move mouse", "thought": "t1", "obs_marker": b"img0"},
        {"action": "Click button", "thought": "t2", "obs_marker": b"img1"},
    ])
    _call_predict_with_mocked_llm(agent, current_obs_bytes=b"img_cur")

    text_blob = _all_text(agent)
    assert "Previous CLI Results" not in text_blob
    assert "Previous CLI Result:" not in text_blob

    user_msgs = _user_messages(agent)
    # Two historical user (image-only) + one current user (image + instruction).
    assert len(user_msgs) == 3
    for um in user_msgs[:-1]:
        types = [it.get("type") for it in um["content"]]
        assert types == ["image_url"], f"unexpected history user content: {types}"
    last_types = [it.get("type") for it in user_msgs[-1]["content"]]
    assert last_types == ["image_url", "text"], f"last user content: {last_types}"


def test_cli_in_window_attaches_before_next_image():
    """CLI at step K (in-window) -> text item before image_url of step K+1's user."""
    agent = _make_agent(max_image_history=3)
    _seed_history(agent, [
        {  # step 1: CLI
            "action": "Open settings.json → [rc=0, output=]",
            "thought": "t1", "obs_marker": b"img0",
        },
        {  # step 2: GUI (post-CLI screenshot lives here)
            "action": "Wait for editor",
            "thought": "t2", "obs_marker": b"img1",
        },
        {  # step 3: GUI
            "action": "Click line 5",
            "thought": "t3", "obs_marker": b"img2",
        },
    ])
    _call_predict_with_mocked_llm(agent, current_obs_bytes=b"img_cur")

    user_msgs = _user_messages(agent)
    # 3 historical (one per past step, all in-window) + 1 current.
    assert len(user_msgs) == 4

    # Step 1's screenshot (user_msgs[0]) has no preceding CLI -> no prepend.
    assert [it.get("type") for it in user_msgs[0]["content"]] == ["image_url"]

    # Step 2's screenshot (user_msgs[1]) follows step 1's CLI -> prepend.
    second = user_msgs[1]["content"]
    assert second[0].get("type") == "text"
    assert second[0]["text"].startswith("# Previous CLI Result:")
    assert "Step 1 CLI result:" in second[0]["text"]
    assert "→ [rc=0, output=]" in second[0]["text"]
    assert second[1].get("type") == "image_url"

    # Step 3's screenshot (user_msgs[2]) follows step 2 (GUI) -> no prepend.
    assert [it.get("type") for it in user_msgs[2]["content"]] == ["image_url"]

    # Current user (step 4) follows step 3 (GUI) -> no CLI prepend.
    assert [it.get("type") for it in user_msgs[-1]["content"]] == ["image_url", "text"]

    # Sanity: no trailing global CLI block lurking anywhere.
    assert "Previous CLI Results" not in _all_text(agent)


def test_cli_out_of_window_is_dropped():
    """CLI in an out-of-window step has no user message to attach to -> dropped."""
    agent = _make_agent(max_image_history=2)
    _seed_history(agent, [
        {  # step 1: CLI (out of window)
            "action": "ls /tmp → [rc=0, output=file_a file_b]",
            "thought": "t1", "obs_marker": b"img0",
        },
        {  # step 2: GUI (out of window — its obs follows the CLI but is itself out-of-window)
            "action": "Click somewhere",
            "thought": "t2", "obs_marker": b"img1",
        },
        {  # step 3: GUI (in-window)
            "action": "Move mouse",
            "thought": "t3", "obs_marker": b"img2",
        },
        {  # step 4: GUI (in-window)
            "action": "Click again",
            "thought": "t4", "obs_marker": b"img3",
        },
    ])
    _call_predict_with_mocked_llm(agent, current_obs_bytes=b"img_cur")

    text_blob = _all_text(agent)
    # The dropped CLI must NOT reappear anywhere.
    assert "Step 1 CLI result:" not in text_blob
    assert "Previous CLI Results" not in text_blob
    assert "Previous CLI Result:" not in text_blob


def test_cli_in_immediately_previous_step_attaches_to_current_user():
    """If actions[-1] is a CLI, its result prepends the current observation user."""
    agent = _make_agent(max_image_history=3)
    _seed_history(agent, [
        {"action": "Move mouse", "thought": "t1", "obs_marker": b"img0"},
        {"action": "Click", "thought": "t2", "obs_marker": b"img1"},
        {  # step 3: CLI — current step T=4 should carry its result.
            "action": "cat foo.txt → [rc=0, output=hello]",
            "thought": "t3", "obs_marker": b"img2",
        },
    ])
    _call_predict_with_mocked_llm(agent, current_obs_bytes=b"img_cur")

    last_user = _user_messages(agent)[-1]
    types = [it.get("type") for it in last_user["content"]]
    assert types == ["text", "image_url", "text"], f"got {types}"
    assert last_user["content"][0]["text"].startswith("# Previous CLI Result:")
    assert "Step 3 CLI result:" in last_user["content"][0]["text"]
    assert "→ [rc=0, output=hello]" in last_user["content"][0]["text"]
    # The trailing instruction text remains.
    assert "Do the thing." in last_user["content"][2]["text"]
    # No legacy block.
    assert "Previous CLI Results" not in _all_text(agent)


def test_cli_text_item_helper():
    """The pure helper returns None for non-CLI strings and a text item otherwise."""
    assert _cli_text_item("Click somewhere", 1) is None
    assert _cli_text_item("WAIT", 1) is None
    assert _cli_text_item(None, 1) is None  # type: ignore[arg-type]

    item = _cli_text_item("ls /tmp → [rc=0, output=]", 3)
    assert item is not None
    assert item["type"] == "text"
    assert item["text"] == "# Previous CLI Result:\nStep 3 CLI result: ls /tmp → [rc=0, output=]"


if __name__ == "__main__":
    test_no_cli_history_yields_clean_last_user()
    test_cli_in_window_attaches_before_next_image()
    test_cli_out_of_window_is_dropped()
    test_cli_in_immediately_previous_step_attaches_to_current_user()
    test_cli_text_item_helper()
    print("ALL TESTS PASSED")
