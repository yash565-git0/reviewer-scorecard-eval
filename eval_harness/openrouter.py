"""Shared OpenRouter HTTP client with backoff, rate-limit handling, and secret redaction."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from dotenv import load_dotenv

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "z-ai/glm-5.3:free"
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_MAX_TOKENS = 2048


class OpenRouterError(RuntimeError):
    """Base exception for OpenRouter API errors."""


class MissingAPIKeyError(OpenRouterError):
    """Raised when OPENROUTER_API_KEY is missing from environment / .env."""


class RateLimitError(OpenRouterError):
    """Raised when OpenRouter returns HTTP 429/403 rate limiting after retries."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def load_env_defaults() -> None:
    """Load `.env` into process environment without overriding explicit env vars."""
    load_dotenv(override=False)


def redact_secret(text: str, secret: str | None) -> str:
    """Replace any occurrence of a secret token in logs or error messages."""
    if not text or not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def parse_json_object(content: str) -> dict[str, Any]:
    """Parse a JSON object from LLM text, tolerating markdown code fences or prose."""
    cleaned = content.strip()
    if not cleaned:
        raise ValueError("LLM returned empty content; expected JSON object.")

    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned, strict=False)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        parsed = json.loads(cleaned[start : end + 1], strict=False)

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        value = float(header_value.strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _is_rate_limit_forbidden(status_code: int, body_text: str) -> bool:
    if status_code != 403:
        return False
    lower = body_text.lower()
    return any(
        marker in lower
        for marker in ("rate limit", "quota", "too many requests", "limit exceeded", "free tier")
    )


@dataclass(frozen=True)
class OpenRouterConfig:
    """Configuration for OpenRouter chat completions."""

    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout_seconds: float = 90.0
    max_retries: int = 3
    backoff_base_seconds: float = 2.0
    max_backoff_seconds: float = 30.0
    app_title: str = "Reviewer Scorecard Eval"

    @classmethod
    def from_env(
        cls,
        *,
        model_env_var: str = "JUDGE_MODEL",
        model_override: str | None = None,
        require_api_key: bool = True,
        timeout_seconds: float = 90.0,
        max_retries: int = 3,
    ) -> OpenRouterConfig:
        load_env_defaults()
        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if require_api_key and not api_key:
            raise MissingAPIKeyError(
                "OPENROUTER_API_KEY is not set. Add it to .env or export it in your shell."
            )

        base_url = os.getenv("OPENROUTER_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/")
        if not base_url:
            base_url = DEFAULT_BASE_URL

        model = (model_override or os.getenv(model_env_var, "")).strip() or DEFAULT_MODEL
        reasoning_effort = (
            os.getenv("OPENROUTER_REASONING_EFFORT", DEFAULT_REASONING_EFFORT).strip()
            or DEFAULT_REASONING_EFFORT
        )
        max_tokens_raw = os.getenv("OPENROUTER_MAX_TOKENS", str(DEFAULT_MAX_TOKENS)).strip()
        try:
            max_tokens = int(max_tokens_raw)
        except ValueError as exc:
            raise OpenRouterError(
                f"OPENROUTER_MAX_TOKENS must be an integer, got {max_tokens_raw!r}"
            ) from exc
        if max_tokens < 1:
            raise OpenRouterError(f"OPENROUTER_MAX_TOKENS must be >= 1, got {max_tokens}")

        return cls(
            api_key=api_key,
            base_url=base_url,
            model=model,
            reasoning_effort=reasoning_effort,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )


@dataclass(frozen=True)
class ChatCompletionResult:
    """Normalized OpenRouter chat completion response."""

    content: str
    model: str
    raw_response: dict[str, Any]


class OpenRouterClient:
    """Minimal, resilient OpenRouter chat completions client."""

    def __init__(
        self,
        config: OpenRouterConfig,
        *,
        http_client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=config.timeout_seconds)
        self._sleep = sleep_fn

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> OpenRouterClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @property
    def endpoint_url(self) -> str:
        return f"{self.config.base_url.rstrip('/')}/chat/completions"

    def build_payload(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        effort = reasoning_effort if reasoning_effort is not None else self.config.reasoning_effort
        payload: dict[str, Any] = {
            "model": model or self.config.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.config.max_tokens,
        }
        if effort:
            # Send OpenAI-compatible `reasoning_effort` everywhere, and OpenRouter's nested
            # `reasoning` object only on OpenRouter (providers like Sarvam reject it).
            payload["reasoning_effort"] = effort
            if "openrouter.ai" in self.config.base_url.lower():
                payload["reasoning"] = {"effort": effort}
        if response_format is not None:
            payload["response_format"] = response_format
        return payload

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "X-Title": self.config.app_title,
        }

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> ChatCompletionResult:
        """Send a chat completion request with exponential backoff and rate-limit handling."""
        if not self.config.api_key:
            raise MissingAPIKeyError(
                "OPENROUTER_API_KEY is not set. Add it to .env or export it in your shell."
            )

        payload = self.build_payload(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            response_format=response_format,
        )
        headers = self._headers()
        last_error: Exception | None = None

        for attempt in range(self.config.max_retries + 1):
            try:
                response = self._client.post(
                    self.endpoint_url,
                    headers=headers,
                    json=payload,
                    timeout=self.config.timeout_seconds,
                )
            except (httpx.TimeoutException, httpx.NetworkError, httpx.TransportError) as exc:
                safe_msg = redact_secret(str(exc), self.config.api_key)
                last_error = OpenRouterError(f"OpenRouter network error: {safe_msg}")
                if attempt < self.config.max_retries:
                    delay = min(
                        self.config.backoff_base_seconds * (2**attempt),
                        self.config.max_backoff_seconds,
                    )
                    self._sleep(delay)
                    continue
                raise last_error from None

            status = response.status_code
            if status == 200:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise OpenRouterError("OpenRouter returned invalid JSON payload.") from exc
                content = _extract_message_content(data)
                returned_model = str(data.get("model") or payload["model"])
                return ChatCompletionResult(
                    content=content,
                    model=returned_model,
                    raw_response=data,
                )

            body_snippet = redact_secret(response.text[:400], self.config.api_key)
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))

            if status == 429 or _is_rate_limit_forbidden(status, body_snippet):
                if attempt < self.config.max_retries:
                    delay = (
                        min(retry_after, self.config.max_backoff_seconds)
                        if retry_after is not None
                        else min(
                            self.config.backoff_base_seconds * (2**attempt),
                            self.config.max_backoff_seconds,
                        )
                    )
                    self._sleep(delay)
                    continue
                raise RateLimitError(
                    f"OpenRouter rate limit / quota reached (HTTP {status}): {body_snippet}",
                    status_code=status,
                    retry_after=retry_after,
                )

            if status >= 500:
                last_error = OpenRouterError(
                    f"OpenRouter server error (HTTP {status}): {body_snippet}"
                )
                if attempt < self.config.max_retries:
                    delay = min(
                        self.config.backoff_base_seconds * (2**attempt),
                        self.config.max_backoff_seconds,
                    )
                    self._sleep(delay)
                    continue
                raise last_error

            if status == 403:
                raise RateLimitError(
                    f"OpenRouter forbidden (HTTP 403): {body_snippet}",
                    status_code=status,
                    retry_after=retry_after,
                )

            raise OpenRouterError(f"OpenRouter API error (HTTP {status}): {body_snippet}")

        raise last_error or OpenRouterError("OpenRouter request failed after retries.")


def _extract_message_content(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise OpenRouterError("OpenRouter response missing `choices` list.")
    message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("text")
        ]
        return "".join(parts)
    if content is None:
        return ""
    return str(content)
