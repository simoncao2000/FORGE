"""Domain and application errors with stable error codes."""

from __future__ import annotations

from typing import Any


class ForgeError(Exception):
    """Base error with stable machine-readable code and HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class ValidationError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_VALIDATION_ERROR", message, status_code=422, details=details)


class ConfigError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_CONFIG_ERROR", message, status_code=400, details=details)


class NotFoundError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_NOT_FOUND", message, status_code=404, details=details)


class ConflictError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_CONFLICT", message, status_code=409, details=details)


class StateTransitionError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_INVALID_TRANSITION", message, status_code=409, details=details)


class SecurityError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_SECURITY_ERROR", message, status_code=403, details=details)


class ConsentRequiredError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_CONSENT_REQUIRED", message, status_code=403, details=details)


class BudgetExceededError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_BUDGET_EXCEEDED", message, status_code=429, details=details)


class ProviderError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_PROVIDER_ERROR", message, status_code=502, details=details)


class ExecutionUnavailableError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_EXECUTION_UNAVAILABLE", message, status_code=503, details=details)


class QuarantineError(ForgeError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__("FORGE_QUARANTINE_REJECTED", message, status_code=422, details=details)
