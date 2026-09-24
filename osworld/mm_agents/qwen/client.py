import os
import time
from typing import Dict, List, Optional

import openai
from requests.exceptions import SSLError


MAX_RETRY_TIMES = int(os.getenv("OSWORLD_MAX_RETRY_TIMES", "5"))


class TokenTelemetryUnavailableError(RuntimeError):
    """The model response cannot be used for token-efficiency evaluation."""


def telemetry_failure(reason: str) -> Dict:
    """Represent an unaccounted provider response in episode telemetry.

    Keeping this event is deliberate: an API response without usage must never
    disappear from an otherwise apparently complete token-efficiency report.
    """
    return {
        "telemetry_available": False,
        "telemetry_error": reason,
    }


def extract_content_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                if "text" in part:
                    parts.append(part.get("text", ""))
            else:
                text = getattr(part, "text", None)
                if text:
                    parts.append(text)
        return "".join(parts)
    return str(content)


def extract_message_field(message, field: str):
    value = getattr(message, field, None)
    if value is not None:
        return value

    if hasattr(message, "model_dump"):
        dumped = message.model_dump()
        return dumped.get(field)

    if isinstance(message, dict):
        return message.get(field)

    return None


def merge_reasoning_content(content, reasoning_content) -> str:
    content_text = extract_content_text(content)
    reasoning_text = extract_content_text(reasoning_content).strip()
    if not reasoning_text:
        return content_text
    return f"<think>\n{reasoning_text}\n</think>\n\n{content_text.lstrip()}"


def extract_usage(response) -> Optional[Dict]:
    """Return OpenAI-compatible usage without assuming a particular SDK version."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return None
    if hasattr(usage, "model_dump"):
        usage = usage.model_dump(exclude_none=True)
    elif not isinstance(usage, dict):
        usage = {
            key: getattr(usage, key)
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if getattr(usage, key, None) is not None
        }
    return dict(usage) if usage else None


def normalize_usage(usage: Optional[Dict]) -> Optional[Dict]:
    """Normalize provider usage and reject incomplete OpenAI-compatible telemetry."""
    if not usage:
        return None

    normalized = dict(usage)
    # Some compatible providers use the Responses API field names. Preserve the
    # original fields while exposing the evaluator's OpenAI-compatible schema.
    normalized.setdefault("prompt_tokens", normalized.get("input_tokens"))
    normalized.setdefault("completion_tokens", normalized.get("output_tokens"))
    if normalized.get("total_tokens") is None:
        prompt_tokens = normalized.get("prompt_tokens")
        completion_tokens = normalized.get("completion_tokens")
        if prompt_tokens is not None and completion_tokens is not None:
            normalized["total_tokens"] = prompt_tokens + completion_tokens

    required = ("prompt_tokens", "completion_tokens", "total_tokens")
    if any(normalized.get(key) is None for key in required):
        return None
    try:
        for key in required:
            normalized[key] = int(normalized[key])
    except (TypeError, ValueError):
        return None

    # A completed model request must consume input and have a nonzero total.
    # Completion tokens may legitimately be zero for provider-side edge cases,
    # but are still recorded explicitly rather than silently omitted.
    if normalized["prompt_tokens"] <= 0 or normalized["total_tokens"] <= 0:
        return None
    return normalized


def call_openai_compatible(
    payload: Dict,
    model: str,
    *,
    base_url: Optional[str],
    api_key: Optional[str],
    default_max_tokens: int,
    default_temperature: float,
    default_top_p: float,
    logger=None,
    usage_collector: Optional[List[Optional[Dict]]] = None,
    usage_callback=None,
) -> str:
    resolved_base_url = base_url or os.environ.get("OPENAI_BASE_URL", "http://127.0.0.1:8000/v1")
    resolved_api_key = api_key or os.environ.get("OPENAI_API_KEY", "dummy")
    default_timeout = str(
        float(os.environ.get("OSWORLD_HTTP_CONNECT_TIMEOUT", "10"))
        + float(os.environ.get("OSWORLD_HTTP_READ_TIMEOUT", "120"))
    )
    timeout_s = float(os.environ.get("OSWORLD_OPENAI_TIMEOUT", default_timeout))

    try:
        client = openai.OpenAI(base_url=resolved_base_url, api_key=resolved_api_key, timeout=timeout_s)
    except TypeError:
        client = openai.OpenAI(base_url=resolved_base_url, api_key=resolved_api_key)

    retryable_types = tuple(
        exc
        for exc in [
            SSLError,
            TokenTelemetryUnavailableError,
            getattr(openai, "APIConnectionError", None),
            getattr(openai, "APITimeoutError", None),
            getattr(openai, "RateLimitError", None),
            getattr(openai, "BadRequestError", None),
            getattr(openai, "InternalServerError", None),
        ]
        if isinstance(exc, type)
    )

    last_err: Optional[Exception] = None
    for attempt in range(1, MAX_RETRY_TIMES + 1):
        try:
            create_kwargs = dict(
                model=model,
                messages=payload["messages"],
                max_tokens=payload.get("max_tokens", default_max_tokens),
                temperature=payload.get("temperature", default_temperature),
                top_p=payload.get("top_p", default_top_p),
            )
            extra_body = payload.get("extra_body")
            if extra_body:
                create_kwargs["extra_body"] = extra_body
            response = client.chat.completions.create(**create_kwargs)
            usage = normalize_usage(extract_usage(response))
            if usage is None:
                reason = (
                    "Model API response did not provide complete token telemetry "
                    "(prompt_tokens, completion_tokens, total_tokens)."
                )
                if usage_collector is not None:
                    usage_collector.append(telemetry_failure(reason))
                raise TokenTelemetryUnavailableError(reason)
            if usage_collector is not None:
                usage_collector.append(usage)
            if usage_callback is not None:
                usage_callback(usage)
            message = response.choices[0].message
            content = extract_message_field(message, "content")
            reasoning_content = extract_message_field(message, "reasoning_content")
            return merge_reasoning_content(content, reasoning_content)
        except retryable_types as exc:
            last_err = exc
            if logger:
                logger.warning(
                    "[QwenAgent] call_llm failed attempt %d/%d: %s",
                    attempt,
                    MAX_RETRY_TIMES,
                    exc,
                )
            time.sleep(min(5.0 * attempt, 30.0))

    if last_err is not None:
        raise last_err
    return ""
