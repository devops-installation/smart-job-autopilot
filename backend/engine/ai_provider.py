"""Server-side AIProvider abstraction with OpenAI, Gemini, and optional DevelopmentBrowserBridge."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass
import json
from typing import Any
import requests

from db_config import get_ai_config


@dataclass
class AIProviderResult:
    ok: bool
    provider: str
    raw_text: str = ""
    parsed_json: dict[str, Any] | None = None
    error: str = ""
    request_id: str = ""


class AIProvider(ABC):
    provider_name: str = "base"

    @abstractmethod
    async def generate_structured(
        self,
        *,
        prompt: str,
        request_id: str,
        timeout_sec: int = 25,
    ) -> AIProviderResult:
        raise NotImplementedError


class OpenAIProvider(AIProvider):
    provider_name = "openai"

    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        self.api_key = api_key
        self.model = model

    async def generate_structured(
        self,
        *,
        prompt: str,
        request_id: str,
        timeout_sec: int = 25,
    ) -> AIProviderResult:
        if not self.api_key:
            return AIProviderResult(ok=False, provider=self.provider_name, error="OPENAI_API_KEY not configured", request_id=request_id)

        def _call() -> AIProviderResult:
            try:
                resp = requests.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.model,
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": "You are a strict JSON job-application form assistant. Return ONLY valid JSON."},
                            {"role": "user", "content": prompt},
                        ],
                    },
                    timeout=timeout_sec,
                )
                if resp.status_code != 200:
                    return AIProviderResult(ok=False, provider=self.provider_name, error=f"OpenAI HTTP {resp.status_code}: {resp.text[:300]}", request_id=request_id)
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                parsed = json.loads(content)
                return AIProviderResult(ok=True, provider=self.provider_name, raw_text=content, parsed_json=parsed, request_id=request_id)
            except Exception as exc:
                return AIProviderResult(ok=False, provider=self.provider_name, error=str(exc), request_id=request_id)

        return await asyncio.to_thread(_call)


class GeminiProvider(AIProvider):
    provider_name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.0-flash") -> None:
        self.api_key = api_key
        self.model = model

    async def generate_structured(
        self,
        *,
        prompt: str,
        request_id: str,
        timeout_sec: int = 25,
    ) -> AIProviderResult:
        if not self.api_key:
            return AIProviderResult(ok=False, provider=self.provider_name, error="GEMINI_API_KEY not configured", request_id=request_id)

        def _call() -> AIProviderResult:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
                resp = requests.post(
                    url,
                    headers={"Content-Type": "application/json"},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                    },
                    timeout=timeout_sec,
                )
                if resp.status_code != 200:
                    return AIProviderResult(ok=False, provider=self.provider_name, error=f"Gemini HTTP {resp.status_code}: {resp.text[:300]}", request_id=request_id)
                data = resp.json()
                content = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(content)
                return AIProviderResult(ok=True, provider=self.provider_name, raw_text=content, parsed_json=parsed, request_id=request_id)
            except Exception as exc:
                return AIProviderResult(ok=False, provider=self.provider_name, error=str(exc), request_id=request_id)

        return await asyncio.to_thread(_call)


class DevelopmentBrowserBridge(AIProvider):
    """Optional dev/testing adapter wrapping the legacy browser tab bridge."""
    provider_name = "browser_bridge"

    def __init__(self, context=None, preferred: str = "chatgpt") -> None:
        self.context = context
        self.preferred = preferred

    async def generate_structured(
        self,
        *,
        prompt: str,
        request_id: str,
        timeout_sec: int = 45,
    ) -> AIProviderResult:
        if self.context is None:
            return AIProviderResult(
                ok=False,
                provider=self.provider_name,
                error="No server-side AI API key configured and browser CDP context unavailable",
                request_id=request_id,
            )
        from ai_chat_bridge import ask_chatgpt_in_open_tab
        from engine.ai_contract import extract_json_payload

        res = await ask_chatgpt_in_open_tab(
            context=self.context,
            prompt=prompt,
            request_id=request_id,
            single_line=False,
            preserve_raw=True,
            preferred=self.preferred,
            timeout_sec=timeout_sec,
            retries=0,
        )
        if not res.ok:
            return AIProviderResult(ok=False, provider=self.provider_name, error=res.error or res.state, raw_text=res.raw_text, request_id=request_id)
        parsed, err = extract_json_payload(res.raw_text or res.text)
        if parsed is None:
            return AIProviderResult(ok=False, provider=self.provider_name, error=err, raw_text=res.raw_text, request_id=request_id)
        return AIProviderResult(ok=True, provider=self.provider_name, raw_text=res.raw_text, parsed_json=parsed, request_id=request_id)


def get_ai_provider(*, context=None, preferred: str = "auto") -> AIProvider:
    cfg = get_ai_config()
    choice = (preferred if preferred != "auto" else cfg["provider"]) or "auto"
    if choice in ("openai", "auto") and cfg["openai_api_key"]:
        return OpenAIProvider(api_key=cfg["openai_api_key"], model=cfg["openai_model"])
    if choice in ("gemini", "auto") and cfg["gemini_api_key"]:
        return GeminiProvider(api_key=cfg["gemini_api_key"], model=cfg["gemini_model"])
    return DevelopmentBrowserBridge(context=context, preferred="chatgpt" if choice == "auto" else choice)
