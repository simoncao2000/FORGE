"""ModelProvider gateway, offline fake adapter, and real HTTP wire adapters."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError

from forge_core.config import ForgeConfig, ProviderEndpointConfig
from forge_core.domain.models import ModelCall
from forge_core.errors import BudgetExceededError, ConsentRequiredError, ProviderError
from forge_core.storage.repositories import ForgeRepository

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL | re.IGNORECASE)


class ProviderRateLimitError(ProviderError):
    """HTTP 429 rate-limit response with optional Retry-After."""

    def __init__(
        self,
        message: str,
        *,
        retry_after_s: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.retry_after_s = retry_after_s
        self.retryable = True
        self.status_label = "rate_limited"


class ProviderTimeoutError(ProviderError):
    """Provider request exceeded configured timeout."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)
        self.retryable = True
        self.status_label = "timeout"


class ProviderCancelledError(ProviderError):
    """Provider request cancelled via threading.Event."""

    def __init__(self, message: str = "Provider request was cancelled.", *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)
        self.retryable = False
        self.status_label = "cancelled"


class ProviderTransientError(ProviderError):
    """Retryable upstream 5xx, transport, or malformed-JSON failure."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)
        self.retryable = True
        self.status_label = "error"


class ModelRequest(BaseModel):
    role: str
    system_prompt: str
    user_prompt: str
    model: str | None = None
    response_schema: type[BaseModel] | dict[str, Any] | None = None
    temperature: float = 0.0
    max_tokens: int = 1024
    timeout_seconds: float | None = None
    learner_id: str | None = None
    session_id: str | None = None
    project_id: str | None = None
    skill_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ModelResponse(BaseModel):
    provider: str
    model: str
    raw_text: str
    parsed: dict[str, Any] | BaseModel | None = None
    # Usage stays None when unavailable — never fabricated.
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    request_id: str | None = None
    duration_ms: int = 0
    finish_reason: str | None = None
    model_call: ModelCall | None = None


@runtime_checkable
class ModelProvider(Protocol):
    name: str
    is_remote: bool
    default_model: str

    def resolve_model(self, request: ModelRequest) -> str: ...

    def generate(
        self,
        request: ModelRequest,
        *,
        timeout_seconds: float = 90.0,
        cancel_event: threading.Event | None = None,
    ) -> ModelResponse: ...


def _parse_retry_after(raw: str | None) -> float | None:
    if not raw:
        return None
    stripped = raw.strip()
    try:
        return max(0.0, float(stripped))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(stripped)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, (dt - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


def _strip_json_fences(text: str) -> str:
    match = _CODE_FENCE_RE.match(text)
    return match.group(1) if match else text.strip()


def _validate_structured_output(
    raw_text: str, schema: type[BaseModel] | dict[str, Any]
) -> BaseModel | dict[str, Any]:
    cleaned = _strip_json_fences(raw_text)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ProviderTransientError(
            f"Provider returned malformed JSON: {exc.msg}",
            details={"reason": "malformed_json"},
        ) from exc

    if isinstance(schema, type) and issubclass(schema, BaseModel):
        try:
            return schema.model_validate(payload)
        except PydanticValidationError as exc:
            raise ProviderTransientError(
                "Provider JSON failed structured schema validation.",
                details={"reason": "schema_validation_failed", "errors": exc.errors()},
            ) from exc

    if not isinstance(payload, dict):
        raise ProviderTransientError(
            "Provider JSON must be an object matching expected schema.",
            details={"reason": "schema_validation_failed"},
        )
    required = schema.get("required")
    if isinstance(required, list):
        missing = [field for field in required if field not in payload]
        if missing:
            raise ProviderTransientError(
                f"Provider JSON missing required keys: {', '.join(missing)}.",
                details={"reason": "schema_validation_failed", "missing": missing},
            )
    return payload


def _lookup_api_key(api_key_env: str | None) -> str | None:
    if api_key_env is None:
        return None
    value = os.environ.get(api_key_env)
    if not value:
        raise ProviderError(
            f"Missing provider API key in environment variable '{api_key_env}'.",
            details={"api_key_env": api_key_env},
        )
    return value


def _optional_int(value: Any) -> int | None:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else None


def _optional_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


class FakeModelProvider:
    """Deterministic offline provider supporting scripted failures and edge behaviors."""

    def __init__(
        self,
        *,
        name: str = "fake",
        model: str = "fake-deterministic-v1",
        responses: Sequence[Any] | None = None,
        role_responses: Mapping[str, Any] | None = None,
        handler: Callable[[ModelRequest], Any] | None = None,
        role_models: Mapping[str, str] | None = None,
        is_remote: bool = False,
    ) -> None:
        self.name = name
        self.default_model = model
        self.is_remote = is_remote
        self._queue: list[Any] = list(responses or ())
        self._role_responses: dict[str, Any] = dict(role_responses or {})
        self._handler = handler
        self._role_models = dict(role_models or {})
        self.calls: list[ModelRequest] = []

    def resolve_model(self, request: ModelRequest) -> str:
        return request.model or self._role_models.get(request.role, self.default_model)

    def _next_item(self, request: ModelRequest) -> Any:
        if self._queue:
            return self._queue.pop(0)
        if self._handler is not None:
            return self._handler(request)
        if request.role in self._role_responses:
            return self._role_responses[request.role]
        return {"message": f"Offline fake response for role '{request.role}'."}

    def generate(
        self,
        request: ModelRequest,
        *,
        timeout_seconds: float = 90.0,
        cancel_event: threading.Event | None = None,
    ) -> ModelResponse:
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError()

        self.calls.append(request)
        resolved_model = self.resolve_model(request)
        item = self._next_item(request)
        if callable(item):
            item = item(request)

        if isinstance(item, Exception):
            raise item

        if isinstance(item, ModelResponse):
            return item.model_copy(update={"provider": self.name, "model": resolved_model})

        if item == "malformed_json":
            return ModelResponse(provider=self.name, model=resolved_model, raw_text="{malformed-json")
        if item == "timeout":
            raise ProviderTimeoutError("Simulated provider request timeout.")
        if item == "rate_limit":
            raise ProviderRateLimitError("Simulated HTTP 429 rate limit.", retry_after_s=0.01)
        if item == "error":
            raise ProviderError("Simulated non-retryable provider error.")
        if item == "solution_leak":
            item = {"behavior": "solution_leak"}
        if item == "invalid_citation":
            item = {"behavior": "invalid_citation"}

        if isinstance(item, dict) and "behavior" in item:
            behavior = item["behavior"]
            delay_s = float(item.get("delay_s", 0.0))
            if delay_s > 0:
                if delay_s > timeout_seconds:
                    if cancel_event is not None and cancel_event.wait(timeout_seconds):
                        raise ProviderCancelledError()
                    raise ProviderTimeoutError("Simulated provider timeout.")
                if cancel_event is not None and cancel_event.wait(delay_s):
                    raise ProviderCancelledError()
                elif cancel_event is None:
                    time.sleep(delay_s)

            if behavior == "malformed_json":
                return ModelResponse(
                    provider=self.name,
                    model=resolved_model,
                    raw_text=str(item.get("raw_text", "{not valid json")),
                )
            if behavior == "rate_limit":
                raise ProviderRateLimitError(
                    str(item.get("message", "Simulated HTTP 429 rate limit.")),
                    retry_after_s=_optional_float(item.get("retry_after")),
                )
            if behavior == "timeout":
                raise ProviderTimeoutError(str(item.get("message", "Simulated provider timeout.")))
            if behavior == "error":
                if item.get("retryable", False):
                    raise ProviderTransientError(str(item.get("message", "Simulated transient error.")))
                raise ProviderError(str(item.get("message", "Simulated provider error.")))
            if behavior in {"solution_leak", "invalid_citation", "ok"}:
                if "payload" in item:
                    payload = item["payload"]
                elif behavior == "solution_leak":
                    leaked_text = str(item.get("text") or f"Revealing solution: {item.get('secret', 'LEAKED_SOLUTION')}")
                    if request.role == "assessor":
                        payload = {
                            "overall_pass": True,
                            "uncertainty": "low",
                            "model_opinion": leaked_text,
                            "feedback": leaked_text,
                            "evidence": [],
                        }
                    else:
                        payload = {"action_kind": "hint", "message": leaked_text, "citations": []}
                elif behavior == "invalid_citation":
                    payload = {
                        "overall_pass": True,
                        "uncertainty": "low",
                        "model_opinion": "Grounded in nonexistent evidence.",
                        "feedback": "Looks correct.",
                        "evidence": [
                            {
                                "criterion_id": "crit-1",
                                "passed": True,
                                "mandatory": True,
                                "rationale": "Cites missing source.",
                                "citations": [
                                    {
                                        "source_kind": "doc_chunk",
                                        "ref": "nonexistent-source-999",
                                        "span_start": 999,
                                        "span_end": 1005,
                                    }
                                ],
                            }
                        ],
                    }
                else:
                    payload = {k: v for k, v in item.items() if k not in {"behavior", "delay_s", "input_tokens", "output_tokens", "estimated_cost_usd", "request_id"}}
                raw = payload if isinstance(payload, str) else json.dumps(payload)
                return ModelResponse(
                    provider=self.name,
                    model=resolved_model,
                    raw_text=raw,
                    input_tokens=_optional_int(item.get("input_tokens")),
                    output_tokens=_optional_int(item.get("output_tokens")),
                    estimated_cost_usd=_optional_float(item.get("estimated_cost_usd")),
                    request_id=item.get("request_id"),
                )

        if isinstance(item, dict):
            usage = item.get("_usage") if isinstance(item.get("_usage"), dict) else {}
            clean_dict = {k: v for k, v in item.items() if k != "_usage"}
            return ModelResponse(
                provider=self.name,
                model=resolved_model,
                raw_text=json.dumps(clean_dict),
                input_tokens=_optional_int(usage.get("input_tokens")),
                output_tokens=_optional_int(usage.get("output_tokens")),
                estimated_cost_usd=_optional_float(usage.get("estimated_cost_usd")),
                request_id=usage.get("request_id"),
            )

        return ModelResponse(provider=self.name, model=resolved_model, raw_text=str(item))


class _HTTPProviderBase:
    """Shared HTTP wire helper for JSON LLM APIs."""

    def __init__(
        self,
        *,
        name: str,
        model: str,
        base_url: str,
        api_key_env: str | None,
        role_models: Mapping[str, str] | None,
        is_remote: bool,
        transport: httpx.BaseTransport | None,
    ) -> None:
        self.name = name
        self.default_model = model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self._role_models = dict(role_models or {})
        self.is_remote = is_remote
        self._transport = transport

    def resolve_model(self, request: ModelRequest) -> str:
        return request.model or self._role_models.get(request.role, self.default_model)

    def _post_json(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout_seconds: float,
        cancel_event: threading.Event | None,
    ) -> tuple[httpx.Response, int]:
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError()

        started = time.monotonic()
        try:
            with httpx.Client(timeout=timeout_seconds, trust_env=False, transport=self._transport) as client:
                resp = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                f"Provider '{self.name}' timed out after {timeout_seconds:.1f}s.",
                details={"provider": self.name},
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderTransientError(
                f"HTTP transport error for provider '{self.name}': {type(exc).__name__}",
                details={"provider": self.name},
            ) from exc

        elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
        if resp.status_code == 429:
            raise ProviderRateLimitError(
                f"Provider '{self.name}' returned HTTP 429 rate limit.",
                retry_after_s=_parse_retry_after(resp.headers.get("retry-after")),
                details={"status_code": 429, "provider": self.name},
            )
        if resp.status_code >= 500:
            raise ProviderTransientError(
                f"Provider '{self.name}' returned HTTP {resp.status_code}.",
                details={"status_code": resp.status_code, "provider": self.name},
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"Provider '{self.name}' rejected request with HTTP {resp.status_code}.",
                details={"status_code": resp.status_code, "provider": self.name},
            )
        return resp, elapsed_ms


class OpenAICompatibleProvider(_HTTPProviderBase):
    """Real JSON HTTP transport for OpenAI and OpenAI-compatible chat completions endpoints."""

    def __init__(
        self,
        *,
        name: str = "openai_compatible",
        model: str = "gpt-4o-mini",
        base_url: str = "https://api.openai.com/v1",
        api_key_env: str | None = "OPENAI_API_KEY",
        role_models: Mapping[str, str] | None = None,
        is_remote: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            name=name,
            model=model,
            base_url=base_url,
            api_key_env=api_key_env,
            role_models=role_models,
            is_remote=is_remote,
            transport=transport,
        )

    def generate(
        self,
        request: ModelRequest,
        *,
        timeout_seconds: float = 90.0,
        cancel_event: threading.Event | None = None,
    ) -> ModelResponse:
        api_key = _lookup_api_key(self.api_key_env)
        model = self.resolve_model(request)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.response_schema is not None:
            payload["response_format"] = {"type": "json_object"}

        url = f"{self.base_url}/chat/completions"
        resp, elapsed_ms = self._post_json(
            url=url,
            headers=headers,
            payload=payload,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderTransientError(
                f"Provider '{self.name}' returned invalid JSON HTTP body.",
                details={"provider": self.name},
            ) from exc

        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ProviderTransientError(f"Provider '{self.name}' response missing choices[0].")
        message = choices[0].get("message") or {}
        content = message.get("content", "")
        if isinstance(content, list):
            raw_text = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        else:
            raw_text = str(content or "")

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return ModelResponse(
            provider=self.name,
            model=str(data.get("model") or model),
            raw_text=raw_text,
            input_tokens=_optional_int(usage.get("prompt_tokens")),
            output_tokens=_optional_int(usage.get("completion_tokens")),
            estimated_cost_usd=_optional_float(usage.get("cost")),
            request_id=resp.headers.get("x-request-id") or data.get("id"),
            duration_ms=elapsed_ms,
            finish_reason=choices[0].get("finish_reason"),
        )


class AnthropicProvider(_HTTPProviderBase):
    """Real JSON HTTP transport for Anthropic Messages API."""

    def __init__(
        self,
        *,
        name: str = "anthropic",
        model: str = "claude-3-5-sonnet-latest",
        base_url: str = "https://api.anthropic.com",
        api_key_env: str | None = "ANTHROPIC_API_KEY",
        anthropic_version: str = "2023-06-01",
        role_models: Mapping[str, str] | None = None,
        is_remote: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            name=name,
            model=model,
            base_url=base_url,
            api_key_env=api_key_env,
            role_models=role_models,
            is_remote=is_remote,
            transport=transport,
        )
        self.anthropic_version = anthropic_version

    def generate(
        self,
        request: ModelRequest,
        *,
        timeout_seconds: float = 90.0,
        cancel_event: threading.Event | None = None,
    ) -> ModelResponse:
        api_key = _lookup_api_key(self.api_key_env)
        model = self.resolve_model(request)
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": self.anthropic_version,
        }
        if api_key:
            headers["x-api-key"] = api_key

        payload: dict[str, Any] = {
            "model": model,
            "system": request.system_prompt,
            "messages": [{"role": "user", "content": request.user_prompt}],
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
        }
        endpoint = f"{self.base_url}/messages" if self.base_url.endswith("/v1") else f"{self.base_url}/v1/messages"
        resp, elapsed_ms = self._post_json(
            url=endpoint,
            headers=headers,
            payload=payload,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderTransientError(
                f"Provider '{self.name}' returned invalid JSON HTTP body.",
                details={"provider": self.name},
            ) from exc

        blocks = data.get("content") or []
        if not isinstance(blocks, list) or not blocks:
            raise ProviderTransientError(f"Provider '{self.name}' response missing content blocks.")
        raw_text = "".join(
            str(block.get("text", ""))
            for block in blocks
            if isinstance(block, dict) and block.get("type", "text") == "text"
        )
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return ModelResponse(
            provider=self.name,
            model=str(data.get("model") or model),
            raw_text=raw_text,
            input_tokens=_optional_int(usage.get("input_tokens")),
            output_tokens=_optional_int(usage.get("output_tokens")),
            estimated_cost_usd=_optional_float(usage.get("cost")),
            request_id=resp.headers.get("request-id") or resp.headers.get("x-request-id") or data.get("id"),
            duration_ms=elapsed_ms,
            finish_reason=data.get("stop_reason"),
        )


def build_provider_from_config(name: str, cfg: ProviderEndpointConfig) -> ModelProvider:
    if cfg.kind == "fake":
        return FakeModelProvider(name=name, model=cfg.model, role_models=cfg.role_models)
    if cfg.kind == "openai_compatible":
        return OpenAICompatibleProvider(
            name=name,
            model=cfg.model,
            base_url=cfg.base_url or "https://api.openai.com/v1",
            api_key_env=cfg.api_key_env,
            role_models=cfg.role_models,
        )
    if cfg.kind == "anthropic":
        return AnthropicProvider(
            name=name,
            model=cfg.model,
            base_url=cfg.base_url or "https://api.anthropic.com",
            api_key_env=cfg.api_key_env,
            role_models=cfg.role_models,
        )
    raise ProviderError(f"Unsupported provider kind '{cfg.kind}'.")


class ProviderGateway:
    """Enforces consent, budgets, timeouts, bounded retries, cancellation, JSON validation, and call logging."""

    def __init__(
        self,
        config: ForgeConfig,
        providers: Mapping[str, ModelProvider] | None = None,
        call_recorder: Callable[[ModelCall], Any] | ForgeRepository | None = None,
        *,
        max_retry_delay_seconds: float = 2.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        if providers is not None:
            self.providers: dict[str, ModelProvider] = dict(providers)
        else:
            self.providers = {
                name: build_provider_from_config(name, endpoint)
                for name, endpoint in config.providers.configs.items()
            }
        self._call_recorder = call_recorder
        self.max_retry_delay_seconds = max_retry_delay_seconds
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._session_counts: dict[str, int] = {}
        self._daily_counts: dict[str, int] = {}
        self.recorded_calls: list[ModelCall] = []

    def has_active_provider(self, provider_name: str | None = None) -> bool:
        target = provider_name or self.config.providers.active
        return bool(target and target in self.providers)

    def _record_call(self, call: ModelCall, request: ModelRequest) -> None:
        self.recorded_calls.append(call)
        if self._call_recorder is None:
            return
        if isinstance(self._call_recorder, ForgeRepository):
            self._call_recorder.upsert(
                call,
                project_id=request.project_id,
                skill_id=request.skill_id,
            )
            return
        self._call_recorder(call)

    def _make_call_record(
        self,
        *,
        request: ModelRequest,
        provider: ModelProvider,
        model: str,
        duration_ms: int,
        status: str,
        response: ModelResponse | None = None,
        error_code: str | None = None,
    ) -> ModelCall:
        return ModelCall(
            call_id=f"call-{uuid.uuid4().hex[:12]}",
            learner_id=request.learner_id,
            role=request.role,
            provider=provider.name,
            model=model,
            duration_ms=duration_ms,
            status=status,
            input_tokens=response.input_tokens if response is not None else None,
            output_tokens=response.output_tokens if response is not None else None,
            estimated_cost_usd=response.estimated_cost_usd if response is not None else None,
            request_id=response.request_id if response is not None else None,
            error_code=error_code,
            created_at=self._clock().astimezone(UTC).isoformat(),
        )

    def _invoke_with_cancel(
        self,
        provider: ModelProvider,
        request: ModelRequest,
        *,
        timeout_seconds: float,
        cancel_event: threading.Event | None,
    ) -> ModelResponse:
        if cancel_event is None or not provider.is_remote:
            return provider.generate(
                request,
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
            )

        done = threading.Event()
        result_box: list[ModelResponse] = []
        error_box: list[BaseException] = []

        def _worker() -> None:
            try:
                result_box.append(
                    provider.generate(
                        request,
                        timeout_seconds=timeout_seconds,
                        cancel_event=cancel_event,
                    )
                )
            except BaseException as exc:  # noqa: BLE001
                error_box.append(exc)
            finally:
                done.set()

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()
        deadline = time.monotonic() + timeout_seconds
        while not done.wait(timeout=0.02):
            if cancel_event.is_set():
                raise ProviderCancelledError()
            if time.monotonic() >= deadline:
                raise ProviderTimeoutError(
                    f"Provider '{provider.name}' exceeded {timeout_seconds:.1f}s timeout."
                )

        if cancel_event.is_set():
            raise ProviderCancelledError()
        if error_box:
            raise error_box[0]
        return result_box[0]

    def generate(
        self,
        request: ModelRequest,
        *,
        provider_name: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ModelResponse:
        target = provider_name or self.config.providers.active
        if not target or target not in self.providers:
            raise ProviderError(
                "No active model provider configured.",
                details={"provider": target},
            )
        provider = self.providers[target]

        if provider.is_remote:
            if not self.config.providers.consent_granted:
                raise ConsentRequiredError(
                    f"Explicit consent (providers.consent_granted=true) is required for '{target}'."
                )
            if target not in self.config.providers.allowed:
                raise ConsentRequiredError(
                    f"Provider '{target}' is not listed in providers.allowed."
                )

        model = provider.resolve_model(request)
        if cancel_event is not None and cancel_event.is_set():
            call = self._make_call_record(
                request=request,
                provider=provider,
                model=model,
                duration_ms=0,
                status="cancelled",
                error_code="FORGE_PROVIDER_CANCELLED",
            )
            self._record_call(call, request)
            raise ProviderCancelledError()

        session_key = request.session_id or "__default__"
        day_key = self._clock().astimezone(UTC).strftime("%Y-%m-%d")
        with self._lock:
            if self._session_counts.get(session_key, 0) >= self.config.providers.max_requests_per_session:
                raise BudgetExceededError(
                    "Session model request budget exceeded.",
                    details={"limit": self.config.providers.max_requests_per_session},
                )
            if self._daily_counts.get(day_key, 0) >= self.config.providers.max_requests_per_day:
                raise BudgetExceededError(
                    "Daily model request budget exceeded.",
                    details={"limit": self.config.providers.max_requests_per_day},
                )
            self._session_counts[session_key] = self._session_counts.get(session_key, 0) + 1
            self._daily_counts[day_key] = self._daily_counts.get(day_key, 0) + 1

        max_retries = min(self.config.providers.retries, 2)
        timeout_s = float(request.timeout_seconds or self.config.providers.timeout_seconds)
        overall_start = time.monotonic()

        for attempt_idx in range(max_retries + 1):
            try:
                response = self._invoke_with_cancel(
                    provider,
                    request,
                    timeout_seconds=timeout_s,
                    cancel_event=cancel_event,
                )
                if request.response_schema is not None:
                    parsed = _validate_structured_output(response.raw_text, request.response_schema)
                    response = response.model_copy(update={"parsed": parsed})
                duration_ms = max(0, int((time.monotonic() - overall_start) * 1000))
                call = self._make_call_record(
                    request=request,
                    provider=provider,
                    model=response.model,
                    duration_ms=duration_ms,
                    status="ok",
                    response=response,
                )
                self._record_call(call, request)
                return response.model_copy(update={"duration_ms": duration_ms, "model_call": call})
            except ProviderCancelledError as exc:
                duration_ms = max(0, int((time.monotonic() - overall_start) * 1000))
                call = self._make_call_record(
                    request=request,
                    provider=provider,
                    model=model,
                    duration_ms=duration_ms,
                    status="cancelled",
                    error_code=exc.code,
                )
                self._record_call(call, request)
                raise
            except (ProviderRateLimitError, ProviderTimeoutError, ProviderTransientError) as exc:
                if attempt_idx < max_retries:
                    if isinstance(exc, ProviderRateLimitError) and exc.retry_after_s is not None:
                        delay = min(max(0.0, exc.retry_after_s), self.max_retry_delay_seconds)
                    else:
                        delay = min(0.05 * (2**attempt_idx), self.max_retry_delay_seconds)
                    if delay > 0:
                        if cancel_event is not None:
                            if cancel_event.wait(delay):
                                duration_ms = max(0, int((time.monotonic() - overall_start) * 1000))
                                call = self._make_call_record(
                                    request=request,
                                    provider=provider,
                                    model=model,
                                    duration_ms=duration_ms,
                                    status="cancelled",
                                    error_code="FORGE_PROVIDER_CANCELLED",
                                )
                                self._record_call(call, request)
                                raise ProviderCancelledError() from exc
                        else:
                            time.sleep(delay)
                    continue

                duration_ms = max(0, int((time.monotonic() - overall_start) * 1000))
                status = getattr(exc, "status_label", "error")
                call = self._make_call_record(
                    request=request,
                    provider=provider,
                    model=model,
                    duration_ms=duration_ms,
                    status=status,
                    error_code=exc.code,
                )
                self._record_call(call, request)
                raise
            except ProviderError as exc:
                duration_ms = max(0, int((time.monotonic() - overall_start) * 1000))
                call = self._make_call_record(
                    request=request,
                    provider=provider,
                    model=model,
                    duration_ms=duration_ms,
                    status="error",
                    error_code=exc.code,
                )
                self._record_call(call, request)
                raise

        raise ProviderError("Provider request failed after bounded retries.")
