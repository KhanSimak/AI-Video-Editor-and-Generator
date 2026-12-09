"""Gemini text client (generateContent with JSON output). Works for the storyboard writer.

Request shape follows Google's public REST docs:
  POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent
  header x-goog-api-key; body {systemInstruction, contents, generationConfig{responseMimeType}}
  reply: candidates[0].content.parts[].text

NOT verified against the live API (no key was available when this was written); the default
model name is a guess too, so set CLIPFORGE_LLM_MODEL to a model your key can use.
Run scripts/smoke_llm.py once with a real key.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Callable

from .base import LLMError

DEFAULT_MODEL = "gemini-3.5-flash-lite"
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
HttpPost = Callable[[str, dict, dict, float], dict]


def _urllib_post(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read()[:500].decode("utf-8", "replace")
        raise LLMError(f"Gemini API error {exc.code}: {body}", exc.code == 429 or exc.code >= 500) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(f"Gemini API unreachable: {exc}", True) from None
    except json.JSONDecodeError as exc:
        raise LLMError(f"Gemini API returned invalid JSON: {exc}", True) from None


class GeminiClient:
    name = "gemini"

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, timeout_s: float = 60.0,
                 http_post: HttpPost = _urllib_post):
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set")
        self.api_key, self.model, self.timeout_s, self.http_post = api_key, model, timeout_s, http_post

    @classmethod
    def from_env(cls) -> "GeminiClient":
        return cls(os.environ.get("GEMINI_API_KEY", ""), os.environ.get("CLIPFORGE_LLM_MODEL", DEFAULT_MODEL))

    def complete_json(self, system: str, user: str) -> dict:
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": [{"text": user}]}],
                   "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8}}
        body = self.http_post(URL.format(model=self.model),
                              {"x-goog-api-key": self.api_key, "content-type": "application/json"},
                              payload, self.timeout_s)
        return parse_json_reply(body)


def parse_json_reply(body: dict) -> dict:
    feedback = (body.get("promptFeedback") or {}).get("blockReason")
    if feedback:
        raise LLMError(f"the request was blocked by Gemini ({feedback})")
    candidates = body.get("candidates") or []
    if not candidates:
        raise LLMError("Gemini returned no answer")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts).strip()
    if not text:
        raise LLMError(f"Gemini returned an empty answer (finish reason: {candidates[0].get('finishReason')})")
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)        # some models wrap JSON in a code fence
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"the model did not return valid JSON: {exc}", True) from None
    if not isinstance(data, dict):
        raise LLMError("the model returned JSON, but not an object", True)
    return data
