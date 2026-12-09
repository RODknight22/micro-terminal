"""Proveedor ligero de modelos con fallback determinista para micro-agentes."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
from pydantic import BaseModel, Field

from micro_terminal.config import Settings

_GEMINI_ENDPOINT_TMPL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_MODEL_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_DEFAULT_TIMEOUT_SEC = 2.5


class ProviderResult(BaseModel):
    """Resultado normalizado de una llamada a micro-modelo o fallback cuantitativo."""

    model_used: str
    raw_text: str
    parsed_json: dict[str, Any] | None = None
    estimated_tokens: int = Field(default=0, ge=0)
    used_fallback: bool = False


def estimate_tokens(*texts: str) -> int:
    """Estimación rápida de tokens (~4 caracteres por token)."""
    total_chars = sum(len(text) for text in texts if text)
    if total_chars == 0:
        return 0
    return max(1, (total_chars + 3) // 4)


def parse_json_safe(text: str) -> dict[str, Any] | None:
    """Extrae un objeto JSON desde texto plano o bloques markdown ```json."""
    if not text or not isinstance(text, str):
        return None

    candidates: list[str] = [text.strip()]

    for match in _FENCE_RE.finditer(text):
        inner = match.group(1).strip()
        if inner:
            candidates.append(inner)

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(text[first_brace : last_brace + 1].strip())

    for candidate in candidates:
        if not candidate:
            continue
        try:
            decoded = json.loads(candidate)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(decoded, dict):
            return decoded

    return None


class MicroModelProvider:
    """Cliente asíncrono ligero para gemini-4-hydrogen, Ollama y quant-fallback."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_sec: float = _DEFAULT_TIMEOUT_SEC,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self._http_client = http_client
        self.timeout_sec = min(2.5, max(0.1, float(timeout_sec)))

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
    ) -> ProviderResult:
        """Solicita JSON compacto al proveedor activo o cae a quant-fallback."""
        mode = (self.settings.provider or "auto").strip().lower()

        if mode in ("auto", "gemini") and self.settings.gemini_api_key:
            gemini_result = await self._call_gemini(system_prompt, user_prompt)
            if gemini_result is not None:
                return gemini_result

        if mode == "ollama":
            ollama_result = await self._call_ollama(system_prompt, user_prompt)
            if ollama_result is not None:
                return ollama_result

        return self._build_fallback(fallback_payload)

    def _build_fallback(self, fallback_payload: dict[str, Any]) -> ProviderResult:
        payload_copy = dict(fallback_payload)
        return ProviderResult(
            model_used="quant-fallback",
            raw_text=json.dumps(payload_copy, ensure_ascii=False),
            parsed_json=payload_copy,
            estimated_tokens=0,
            used_fallback=True,
        )

    async def _post_json(
        self,
        url: str,
        json_body: dict[str, Any],
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        if self._http_client is not None:
            return await self._http_client.post(
                url,
                params=params,
                headers=headers,
                json=json_body,
                timeout=self.timeout_sec,
            )
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            return await client.post(url, params=params, headers=headers, json=json_body)

    async def _call_gemini(
        self,
        system_prompt: str,
        user_prompt: str,
    ) -> ProviderResult | None:
        api_key = self.settings.gemini_api_key
        if not api_key:
            return None
        model_name = (self.settings.gemini_model or "").strip()
        if not _MODEL_NAME_RE.match(model_name):
            return None

        url = _GEMINI_ENDPOINT_TMPL.format(model=model_name)
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 350,
                "responseMimeType": "application/json",
            },
        }

        try:
            response = await self._post_json(
                url,
                body,
                headers={"x-goog-api-key": api_key},
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                return None
            raw_text = self._extract_gemini_text(data)
            parsed = parse_json_safe(raw_text)
            if parsed is None:
                return None
            tokens = self._extract_gemini_tokens(data, system_prompt, user_prompt, raw_text)
        except Exception:
            return None

        return ProviderResult(
            model_used=model_name,
            raw_text=raw_text,
            parsed_json=parsed,
            estimated_tokens=tokens,
            used_fallback=False,
        )

    async def _call_ollama(
        self,
        system_prompt: str,
        user_prompt: str,
    ) -> ProviderResult | None:
        base_url = self.settings.ollama_base_url.rstrip("/")
        url = f"{base_url}/api/generate"
        combined_prompt = f"{system_prompt}\n\n{user_prompt}"
        body: dict[str, Any] = {
            "model": self.settings.ollama_model,
            "prompt": combined_prompt,
            "format": "json",
            "stream": False,
        }

        try:
            response = await self._post_json(url, body)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                return None
            raw_text = str(data.get("response", "") or "")
            parsed = parse_json_safe(raw_text)
            if parsed is None:
                return None
            prompt_tokens = data.get("prompt_eval_count")
            eval_tokens = data.get("eval_count")
            if isinstance(prompt_tokens, int) and isinstance(eval_tokens, int):
                tokens = max(0, prompt_tokens + eval_tokens)
            else:
                tokens = estimate_tokens(combined_prompt, raw_text)
        except Exception:
            return None

        return ProviderResult(
            model_used=f"ollama:{self.settings.ollama_model}",
            raw_text=raw_text,
            parsed_json=parsed,
            estimated_tokens=tokens,
            used_fallback=False,
        )

    @staticmethod
    def _extract_gemini_text(data: dict[str, Any]) -> str:
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            return ""
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        if not isinstance(content, dict):
            return ""
        parts = content.get("parts")
        if not isinstance(parts, list):
            return ""
        texts = [
            str(part.get("text", ""))
            for part in parts
            if isinstance(part, dict) and part.get("text")
        ]
        return "\n".join(texts).strip()

    @staticmethod
    def _extract_gemini_tokens(
        data: dict[str, Any],
        system_prompt: str,
        user_prompt: str,
        raw_text: str,
    ) -> int:
        usage = data.get("usageMetadata")
        if isinstance(usage, dict):
            total = usage.get("totalTokenCount")
            if isinstance(total, int) and total > 0:
                return total
        return estimate_tokens(system_prompt, user_prompt, raw_text)
