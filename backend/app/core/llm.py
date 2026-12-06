from typing import Any

import httpx
import structlog
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.pii import redact_pii

logger = structlog.get_logger(__name__)


class LLMRequest(BaseModel):
    """Structured prompt payload passed to the local-first LLM router."""

    task: str
    system_prompt: str
    user_prompt: str
    context: dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    """Normalized LLM output with provenance and PII redaction telemetry."""

    provider: str
    model: str
    content: str
    pii_redacted: bool = False
    redactions_count: int = 0
    fallback_used: bool = False


class LLMRouter:
    """Routes bookkeeping classification requests across mock, local Ollama, and guarded Gemini."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _provider_chain(self) -> list[str]:
        chain: list[str] = [self.settings.llm_default_provider.strip().lower()]
        for candidate in self.settings.fallback_provider_list:
            if candidate not in chain:
                chain.append(candidate)
        if "mock" not in chain:
            chain.append("mock")
        return chain

    async def generate(self, request: LLMRequest) -> LLMResponse:
        """Execute an LLM request with deterministic fallback when upstream providers fail."""
        chain = self._provider_chain()
        last_error: Exception | None = None

        for idx, provider in enumerate(chain):
            fallback_used = idx > 0
            try:
                if provider == "mock":
                    response = self._call_mock(request)
                elif provider == "ollama":
                    response = await self._call_ollama(request)
                elif provider == "gemini":
                    response = await self._call_gemini(request)
                else:
                    raise ValueError(f"Unsupported LLM provider: {provider}")
                response.fallback_used = fallback_used
                return response
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning(
                    "llm_provider_failed",
                    provider=provider,
                    task=request.task,
                    error=str(exc),
                )

        raise RuntimeError(f"All LLM providers failed for task '{request.task}': {last_error}")

    async def _call_ollama(self, request: LLMRequest) -> LLMResponse:
        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
        payload = {
            "model": self.settings.ollama_default_model,
            "stream": False,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = str(data.get("message", {}).get("content", "")).strip()
        if not content:
            raise ValueError("Ollama returned an empty completion")
        return LLMResponse(
            provider="ollama",
            model=self.settings.ollama_default_model,
            content=content,
        )

    async def _call_gemini(self, request: LLMRequest) -> LLMResponse:
        if not self.settings.gemini_api_key.strip():
            raise RuntimeError("GEMINI_API_KEY is not configured")

        system_prompt = request.system_prompt
        user_prompt = request.user_prompt
        pii_redacted = False
        redactions_count = 0

        if self.settings.llm_redact_pii_for_cloud:
            sys_result = redact_pii(system_prompt)
            usr_result = redact_pii(user_prompt)
            system_prompt = sys_result.redacted_text
            user_prompt = usr_result.redacted_text
            pii_redacted = True
            redactions_count = sys_result.redactions_count + usr_result.redactions_count

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        }
        headers = {"x-goog-api-key": self.settings.gemini_api_key}
        async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
        content = "".join(str(p.get("text", "")) for p in parts).strip()
        if not content:
            raise ValueError("Gemini returned an empty completion")
        return LLMResponse(
            provider="gemini",
            model=self.settings.gemini_model,
            content=content,
            pii_redacted=pii_redacted,
            redactions_count=redactions_count,
        )

    def _call_mock(self, request: LLMRequest) -> LLMResponse:
        description = str(request.context.get("description", request.user_prompt)).lower()
        coa = "6900"
        rationale = "General operating expense fallback."
        if any(k in description for k in ("aws", "gcp", "github", "vercel", "figma", "saas")):
            coa = "6100"
            rationale = "Cloud hosting or software subscription matched."
        elif any(k in description for k in ("contractor", "freelance", "consulting", "1099")):
            coa = "6200"
            rationale = "External contractor or professional services expense."
        elif any(k in description for k in ("airline", "hotel", "uber", "lyft", "flight")):
            coa = "6300"
            rationale = "Business travel or ground transportation expense."
        elif any(k in description for k in ("dinner", "lunch", "coffee", "restaurant", "cafe")):
            coa = "6400"
            rationale = "Business meal expense (subject to 50% deductibility limit)."
        elif any(k in description for k in ("stripe", "invoice", "client payment", "retainer")):
            coa = "4000"
            rationale = "Operating revenue / client settlement inflow."

        return LLMResponse(
            provider="mock",
            model="deterministic-bookkeeper-v1",
            content=f"{coa}|{rationale}",
        )
