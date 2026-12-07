"""Versioned local configuration and cross-platform home resolution."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import warnings
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from forge_core.errors import ConfigError

FORBIDDEN_SECRET_KEYS = {"api_key", "apikey", "token", "secret", "password", "auth_header"}


def get_forge_home() -> Path:
    """Resolve OS-appropriate local FORGE data directory."""
    env_home = os.environ.get("FORGE_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return (Path(local_app_data) / "forge").resolve()
        return (Path.home() / "AppData" / "Local" / "forge").resolve()
    return (Path.home() / ".forge").resolve()


def resolve_repo_root() -> Path:
    """Locate workspace root containing content/ and pyproject.toml."""
    env_root = os.environ.get("FORGE_REPO_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "SPEC.md").is_file():
            return parent
    return Path.cwd().resolve()


def package_root() -> Path:
    """Return the installed forge_core package directory."""
    return Path(__file__).resolve().parent


def resolve_bundled_dir() -> Path:
    """Return the directory holding bundled non-Python assets inside the wheel."""
    return package_root() / "bundled"


def resolve_web_dist_dir(repo_root: Path | None = None) -> Path | None:
    """Locate the built web dashboard, checking repo checkout first, then packaged assets."""
    root = repo_root or resolve_repo_root()
    repo_dist = (root / "apps" / "web" / "dist").resolve()
    if (repo_dist / "index.html").is_file():
        return repo_dist
    pkg_dist = (package_root() / "web_dist").resolve()
    if (pkg_dist / "index.html").is_file():
        return pkg_dist
    return None


def resolve_fixtures_dir(repo_root: Path | None = None) -> Path:
    """Locate fixture files, checking repo checkout first, then packaged assets."""
    root = repo_root or resolve_repo_root()
    repo_fixtures = (root / "content" / "fixtures").resolve()
    if repo_fixtures.is_dir():
        return repo_fixtures
    return (resolve_bundled_dir() / "fixtures").resolve()


def resolve_skill_path(repo_root: Path | None = None) -> Path | None:
    """Locate the portable SKILL.md, checking repo checkout first, then packaged assets."""
    root = repo_root or resolve_repo_root()
    repo_skill = (root / "skills" / "forge" / "SKILL.md").resolve()
    if repo_skill.is_file():
        return repo_skill
    pkg_skill = (resolve_bundled_dir() / "SKILL.md").resolve()
    if pkg_skill.is_file():
        return pkg_skill
    return None


def resolve_docker_dir(repo_root: Path | None = None) -> Path | None:
    """Locate runner Dockerfiles, checking repo checkout first, then packaged assets."""
    root = repo_root or resolve_repo_root()
    repo_docker = (root / "docker").resolve()
    if (repo_docker / "Dockerfile.polyglot").is_file():
        return repo_docker
    pkg_docker = (resolve_bundled_dir() / "docker").resolve()
    if (pkg_docker / "Dockerfile.polyglot").is_file():
        return pkg_docker
    return None


def _check_no_embedded_secrets(data: Any, prefix: str = "") -> None:
    if isinstance(data, dict):
        for key, value in data.items():
            key_lower = str(key).lower()
            full_key = f"{prefix}.{key}" if prefix else str(key)
            if key_lower in FORBIDDEN_SECRET_KEYS and value not in (None, "", []):
                raise ConfigError(
                    f"Secrets must never be stored in config files (found non-empty '{full_key}'). "
                    "Set credentials via environment variables instead."
                )
            _check_no_embedded_secrets(value, full_key)
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            _check_no_embedded_secrets(item, f"{prefix}[{idx}]")


class LearnerConfig(BaseModel):
    timezone: str = "America/Chicago"
    locale: Literal["en", "vi"] = "en"
    explanation_locale: Literal["en", "vi"] = "en"
    daily_minutes: int = Field(default=60, ge=5, le=480)
    goals: list[str] = Field(default_factory=list)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown IANA timezone: {v}") from exc
        return v


class BKTConfig(BaseModel):
    initial: float = Field(default=0.25, gt=0.0, lt=1.0)
    transition: float = Field(default=0.12, ge=0.0, lt=1.0)
    guess: float = Field(default=0.20, gt=0.0, lt=1.0)
    slip: float = Field(default=0.10, gt=0.0, lt=1.0)

    @model_validator(mode="after")
    def validate_guess_plus_slip(self) -> BKTConfig:
        if self.guess + self.slip >= 1.0:
            raise ValueError(f"Invalid BKT parameters: guess ({self.guess}) + slip ({self.slip}) must be < 1.0")
        return self


class LearningConfig(BaseModel):
    mastery_threshold: float = Field(default=0.85, ge=0.5, le=0.99)
    bkt: BKTConfig = Field(default_factory=BKTConfig)
    review_days: list[int] = Field(default_factory=lambda: [1, 3, 7, 14, 30])
    due_review_budget_fraction: float = Field(default=0.40, ge=0.0, le=1.0)
    require_delayed_transfer: bool = True
    delayed_hours: int = Field(default=24, ge=1, le=720)

    @field_validator("review_days")
    @classmethod
    def validate_review_days(cls, v: list[int]) -> list[int]:
        if not v:
            raise ValueError("review_days must not be empty")
        if any(d <= 0 for d in v):
            raise ValueError("review_days must contain positive integers")
        if v != sorted(set(v)):
            raise ValueError("review_days must be strictly increasing")
        return v


class RunnerConfig(BaseModel):
    mode: Literal["isolated", "manual_only"] = "isolated"
    network: bool = False
    wall_seconds: int = Field(default=60, ge=1, le=600)
    memory_mib: int = Field(default=512, ge=64, le=8192)
    rust_wall_seconds: int = Field(default=120, ge=5, le=600)
    rust_memory_mib: int = Field(default=2048, ge=256, le=8192)
    max_output_kib: int = Field(default=64, ge=4, le=1024)
    pids_limit: int = Field(default=64, ge=8, le=512)
    polyglot_image: str = "forge-runner-polyglot:v1"
    rust_image: str = "forge-runner-rust:v1"
    postgres_image: str = "postgres:16"

    @model_validator(mode="after")
    def enforce_network_disabled(self) -> RunnerConfig:
        if self.network:
            raise ValueError("Runner network must remain disabled (false) in FORGE v1.")
        return self


class PrivacyConfig(BaseModel):
    telemetry: bool = False
    remote_source_transmission: bool = False
    exclusions: list[str] = Field(
        default_factory=lambda: [
            ".env*",
            "*.pem",
            "*.key",
            ".git",
            "node_modules",
            ".venv",
            "__pycache__",
            "target",
            "dist",
            "build",
        ]
    )


class ForgeConfig(BaseModel):
    version: int = 1
    learner: LearnerConfig = Field(default_factory=LearnerConfig)
    learning: LearningConfig = Field(default_factory=LearningConfig)
    runner: RunnerConfig = Field(default_factory=RunnerConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)

    @field_validator("version")
    @classmethod
    def validate_version(cls, v: int) -> int:
        if v != 1:
            raise ValueError(f"Unsupported config version: {v}. Expected version 1.")
        return v

    def policy_version(self) -> str:
        """Deterministic hash of assessment-affecting policy configuration."""
        payload = {
            "version": self.version,
            "learning": self.learning.model_dump(mode="json"),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return f"policy-v1-{hashlib.sha256(encoded).hexdigest()[:12]}"


def default_config_path(forge_home: Path | None = None) -> Path:
    home = forge_home or get_forge_home()
    return home / "config.yaml"


def load_config(path: Path | None = None, *, forge_home: Path | None = None) -> ForgeConfig:
    target = path or default_config_path(forge_home)
    if not target.exists():
        return ForgeConfig()
    try:
        raw_text = target.read_text(encoding="utf-8")
        raw = yaml.safe_load(raw_text) or {}
    except Exception as exc:
        raise ConfigError(f"Failed to parse config at {target}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"Config at {target} must be a YAML mapping.")
    _check_no_embedded_secrets(raw)
    if "providers" in raw:
        warnings.warn(
            f"Ignoring deprecated 'providers' section in {target}: FORGE no longer calls LLM providers.",
            stacklevel=2,
        )
    try:
        return ForgeConfig.model_validate(raw)
    except Exception as exc:
        raise ConfigError(f"Invalid configuration at {target}: {exc}") from exc


def save_config(config: ForgeConfig, path: Path | None = None, *, forge_home: Path | None = None) -> Path:
    target = path or default_config_path(forge_home)
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = yaml.safe_dump(config.model_dump(mode="json"), sort_keys=False)
    tmp_path = target.with_suffix(".yaml.tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    os.replace(tmp_path, target)
    return target
