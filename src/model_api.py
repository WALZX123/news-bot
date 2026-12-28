"""Small OpenAI-compatible chat transport for the editorial pipeline."""
from types import SimpleNamespace

import httpx


class ModelClient:
    def __init__(self, *, api_key, timeout, base_url):
        self.http = httpx.Client(timeout=timeout, follow_redirects=False)
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.headers = {"Authorization": f"Bearer {api_key}"}

    def create(self, *, model, max_tokens, system, messages, **options):
        response = self.http.post(self.url, headers=self.headers, json={
            "model": model, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, *messages],
            **options,
        })
        response.raise_for_status()
        try:
            payload = response.json()
        except (ValueError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        choices = payload.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        message = choice.get("message") if isinstance(choice, dict) else None
        raw_usage = payload.get("usage")
        if not isinstance(raw_usage, dict):
            raw_usage = {}
        usage = SimpleNamespace(input_tokens=raw_usage.get("prompt_tokens"),
                                output_tokens=raw_usage.get("completion_tokens"),
                                cache_read_input_tokens=raw_usage.get("prompt_cache_hit_tokens"))
        reason = choice.get("finish_reason") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            reason = "invalid_response"
        elif reason in ("stop", "end_turn"):
            reason = "end_turn"
        elif reason not in ("length", "content_filter", "tool_calls", "function_call"):
            reason = "unknown"
        return SimpleNamespace(
            content=[SimpleNamespace(text=message.get("content") if isinstance(message, dict) else None)],
            stop_reason=reason,
            usage=usage,
        )

    def close(self):
        self.http.close()
