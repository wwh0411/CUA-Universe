"""Core pipeline abstractions for the OS-Gym synthesis framework.

Closely mirrors MobileWorld/synthesis/pipeline.py, but:
- call_llm uses httpx directly (same pattern as KimiAgent) — no BaseAgent dependency
- SynthStep.run prints the prompt for debugging
"""

from __future__ import annotations

import json
import os
import time

import httpx
from loguru import logger
from rich.console import Console
from rich.panel import Panel


# ---------------------------------------------------------------------------
# Shared LLM dispatch
# ---------------------------------------------------------------------------

def call_llm(
    model_name: str,
    base_url: str,
    api_key: str,
    messages: list[dict],
    max_tokens: int = 131072,
    temperature: float = 0.7,
) -> str:
    """Call an OpenAI-compatible chat completions endpoint via httpx."""
    base_url = (base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
    api_key = api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("KIMI_API_KEY") or "empty"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "Connection": "close",
    }
    payload = {
        "model": model_name,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }

    timeout = httpx.Timeout(connect=30.0, read=300.0, write=120.0, pool=60.0)
    for attempt in range(8):
        try:
            with httpx.Client(timeout=timeout, verify=False, http2=False, trust_env=False) as client:
                resp = client.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
            if resp.status_code != 200:
                logger.warning(f"[call_llm] HTTP {resp.status_code}: {resp.text[:300]}. Retrying...")
                time.sleep(min(5 * (attempt + 1), 20))
                continue
            data = resp.json()
            choice = data["choices"][0]
            finish_reason = choice.get("finish_reason")
            if finish_reason == "length":
                content = choice["message"]["content"] or ""
                logger.warning(f"[call_llm] finish_reason=length — response truncated at {len(content)} chars. Consider raising max_tokens.")
                return content + "\n# [TRUNCATED]"
            if finish_reason not in ("stop", None):
                logger.warning(f"[call_llm] finish_reason={finish_reason}. Retrying...")
                time.sleep(min(5 * (attempt + 1), 20))
                continue
            return choice["message"]["content"] or ""
        except Exception as e:
            logger.warning(f"[call_llm] attempt {attempt + 1} error: {type(e).__name__}: {e}")
            time.sleep(min(5 * (attempt + 1), 20))

    logger.error("[call_llm] all retries exhausted, returning empty string")
    return ""


def call_llm_message(
    model_name: str,
    base_url: str,
    api_key: str,
    messages: list[dict],
    max_tokens: int = 131072,
    temperature: float = 0.7,
    enable_thinking: bool = False,
) -> dict:
    """Like call_llm but returns the full message dict, including reasoning_content for thinking models."""
    base_url = (base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
    api_key = api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("KIMI_API_KEY") or "empty"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "Connection": "close",
    }
    payload = {
        "model": model_name,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if enable_thinking:
        payload["enable_thinking"] = True

    timeout = httpx.Timeout(connect=30.0, read=300.0, write=120.0, pool=60.0)
    for attempt in range(8):
        try:
            with httpx.Client(timeout=timeout, verify=False, http2=False, trust_env=False) as client:
                resp = client.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
            if resp.status_code != 200:
                logger.warning(f"[call_llm_message] HTTP {resp.status_code}: {resp.text[:300]}. Retrying...")
                time.sleep(min(5 * (attempt + 1), 20))
                continue
            data = resp.json()
            choice = data["choices"][0]
            finish_reason = choice.get("finish_reason")
            if finish_reason == "length":
                msg = choice["message"]
                content = msg.get("content") or ""
                logger.warning(f"[call_llm_message] finish_reason=length — response truncated at {len(content)} chars. Consider raising max_tokens.")
                msg = dict(msg)
                msg["content"] = content + "\n# [TRUNCATED]"
                return msg
            if finish_reason not in ("stop", None):
                logger.warning(f"[call_llm_message] finish_reason={finish_reason}. Retrying...")
                time.sleep(min(5 * (attempt + 1), 20))
                continue
            return choice["message"]
        except Exception as e:
            logger.warning(f"[call_llm_message] attempt {attempt + 1} error: {type(e).__name__}: {e}")
            time.sleep(min(5 * (attempt + 1), 20))

    logger.error("[call_llm_message] all retries exhausted, returning empty message")
    return {"content": "", "reasoning_content": ""}


# ---------------------------------------------------------------------------
# SynthStep base class
# ---------------------------------------------------------------------------

class SynthStep:
    """Base class for a single synthesis pipeline step.

    Subclass contract
    -----------------
    name : str
        Unique identifier used as the pipeline selector and ctx key prefix.
    build_messages(ctx) -> list[dict]
        Assemble the messages list from the current pipeline context.
    parse_response(raw, ctx) -> dict
        Parse the raw LLM text. Return a dict; its keys are merged into ctx.
    display(result, console)   [optional]
        Rich terminal output after the step completes.
    """

    name: str = "base"

    def build_messages(self, ctx: dict) -> list[dict]:
        raise NotImplementedError(f"{self.__class__.__name__}.build_messages")

    def parse_response(self, raw: str, ctx: dict) -> dict:
        raise NotImplementedError(f"{self.__class__.__name__}.parse_response")

    def display(self, result: dict, console: Console) -> None:
        raw = result.get(f"_raw_{self.name}", "")
        console.print(Panel(str(raw)[:2000], title=f"[bold]{self.name}[/bold]", border_style="cyan"))

    def run(
        self,
        ctx: dict,
        model_name: str,
        base_url: str,
        api_key: str,
        console: Console,
        temperature: float = 0.7,
        max_tokens: int = 65536,
    ) -> dict:
        """Orchestrate: build → call LLM → parse → merge into ctx → display."""
        messages = self.build_messages(ctx)

        logger.info(f"[{self.name}] calling {model_name} (T={temperature}, max_tokens={max_tokens})")
        print("=" * 80)
        print(f"[{self.name}] Prompt:")
        for m in messages:
            content = m.get("content", "")
            if isinstance(content, list):
                for part in content:
                    if part.get("type") == "text":
                        print(part["text"])
            else:
                print(content)
        print("=" * 80)

        raw = call_llm(model_name, base_url, api_key, messages, max_tokens=max_tokens, temperature=temperature)
        logger.info(f"[{self.name}] response received ({len(raw)} chars)")

        result = self.parse_response(raw, ctx)
        ctx.update(result)
        ctx[f"_raw_{self.name}"] = raw

        self.display(result, console)
        return ctx
