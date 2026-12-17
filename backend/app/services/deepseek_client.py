"""DeepSeek OpenAI-compatible JSON client (P1).

Strict boundaries:
- Never acts as authority for pricing, FX, timezone math, or validation.
- Reads DEEPSEEK_API_KEY dynamically from environment so tests remain isolated.
- Supports httpx.Client injection for deterministic mock-HTTP unit tests.
"""
from __future__ import annotations

import json
import os
import time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx

from app.config import settings

# Conservative per-token pricing for DeepSeek-chat cost envelope estimation (USD / 1M tokens).
_INPUT_USD_PER_M = Decimal("0.27")
_OUTPUT_USD_PER_M = Decimal("1.10")
_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class LlmClientError(Exception):
    """Raised when the LLM provider is unconfigured, unreachable, or returns invalid output."""

    def __init__(self, message: str, *, reason: str = "error"):
        super().__init__(message)
        self.reason = reason


def _classify_http_status(status_code: int) -> str:
    if status_code in {401, 403}:
        return "auth_error"
    if status_code == 402:
        return "insufficient_balance"
    if status_code == 429:
        return "rate_limited"
    if 500 <= status_code < 600:
        return "service_unavailable"
    return f"http_{status_code}"


def _estimate_cost_usd(usage: dict[str, Any] | None) -> str:
    if not usage:
        return "0.01"
    prompt_tokens = Decimal(str(usage.get("prompt_tokens") or 0))
    completion_tokens = Decimal(str(usage.get("completion_tokens") or 0))
    cost = (
        prompt_tokens * _INPUT_USD_PER_M + completion_tokens * _OUTPUT_USD_PER_M
    ) / Decimal("1000000")
    rounded = cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    # Record at least $0.01 whenever tokens were consumed so envelope tracking is conservative.
    if rounded == Decimal("0.00") and (prompt_tokens > 0 or completion_tokens > 0):
        return "0.01"
    return format(rounded, ".2f")


def _strip_json_fences(content: str) -> str:
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


class DeepSeekClient:
    """Thin wrapper over DeepSeek Chat Completions API returning structured JSON."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: int | None = None,
        client: httpx.Client | None = None,
        max_retries: int = 1,
        retry_backoff_seconds: float = 0.6,
    ):
        self.api_key = api_key if api_key is not None else os.getenv("DEEPSEEK_API_KEY", "").strip()
        self.base_url = (base_url or os.getenv("DEEPSEEK_BASE_URL") or settings.deepseek_base_url).rstrip("/")
        self.model = model or os.getenv("DEEPSEEK_MODEL") or settings.deepseek_model
        self.timeout = timeout or settings.llm_timeout_seconds
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self._owns_client = client is None
        self._client = client

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(base_url=self.base_url, timeout=self.timeout)
        return self._client

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        messages: list[dict[str, str]] | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Send a chat completion request expecting a JSON object; returns (data, cost_usd)."""
        if not self.api_key:
            raise LlmClientError("DEEPSEEK_API_KEY is not configured.", reason="unconfigured")

        chat_messages = (
            [{"role": "system", "content": system_prompt}, *messages]
            if messages is not None
            else [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )
        payload = {
            "model": self.model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": chat_messages,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        body: dict[str, Any] | None = None
        last_exc: LlmClientError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._get_client().post(
                    "/chat/completions",
                    headers=headers,
                    json=payload,
                )
                resp.raise_for_status()
                body = resp.json()
                break
            except httpx.TimeoutException as exc:
                last_exc = LlmClientError(f"DeepSeek request timed out: {exc}", reason="timeout")
                should_retry = attempt < self.max_retries
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                reason = _classify_http_status(code)
                last_exc = LlmClientError(f"DeepSeek HTTP {code}", reason=reason)
                should_retry = attempt < self.max_retries and code in _RETRYABLE_STATUS_CODES
            except httpx.HTTPError as exc:
                last_exc = LlmClientError(f"DeepSeek network error: {exc}", reason="network_error")
                should_retry = attempt < self.max_retries
            except ValueError as exc:
                raise LlmClientError("DeepSeek returned non-JSON HTTP body.", reason="invalid_json") from exc

            if should_retry and self.retry_backoff_seconds > 0:
                time.sleep(self.retry_backoff_seconds)
            elif not should_retry:
                break

        if body is None:
            raise last_exc or LlmClientError("DeepSeek request failed.", reason="error")

        try:
            raw_content = body["choices"][0]["message"]["content"]
            parsed = json.loads(_strip_json_fences(raw_content))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LlmClientError("DeepSeek returned invalid JSON content.", reason="invalid_json") from exc

        if not isinstance(parsed, dict):
            raise LlmClientError("DeepSeek JSON response must be an object.", reason="invalid_json")

        return parsed, _estimate_cost_usd(body.get("usage"))


__all__ = ["DeepSeekClient", "LlmClientError"]
