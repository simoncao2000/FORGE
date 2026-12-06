"""Unit tests for FORGE configuration validation and policy versioning."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from forge_core.config import (
    ForgeConfig,
    get_forge_home,
    load_config,
    resolve_repo_root,
    save_config,
)
from forge_core.errors import ConfigError


def _write_yaml(path: Path, data: object) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_example_yaml_matches_default_config() -> None:
    example_path = resolve_repo_root() / "forge.example.yaml"
    loaded = load_config(example_path)
    assert loaded == ForgeConfig()
    assert loaded.runner.network is False
    assert loaded.providers.retries == 2
    assert loaded.privacy.telemetry is False
    assert loaded.privacy.remote_source_transmission is False


def test_missing_config_returns_defaults(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.yaml"
    assert load_config(missing) == ForgeConfig()


@pytest.mark.parametrize(
    "secret_key",
    ["api_key", "apikey", "token", "secret", "password", "auth_header", "API_KEY"],
)
def test_embedded_secrets_rejected(tmp_path: Path, secret_key: str) -> None:
    cfg_path = _write_yaml(
        tmp_path / "config.yaml",
        {
            "version": 1,
            "providers": {
                "configs": {
                    "openai": {
                        "kind": "openai_compatible",
                        "model": "gpt-4o-mini",
                        secret_key: "sk-live-secret-value",
                    }
                }
            },
        },
    )
    with pytest.raises(ConfigError, match="Secrets must never be stored"):
        load_config(cfg_path)


def test_embedded_secrets_in_list_rejected_and_empty_allowed(tmp_path: Path) -> None:
    cfg_with_list_secret = _write_yaml(
        tmp_path / "secret_list.yaml",
        {"version": 1, "extra": [{"token": "ghp_12345"}]},
    )
    with pytest.raises(ConfigError, match="Secrets must never be stored"):
        load_config(cfg_with_list_secret)

    cfg_empty_secret = _write_yaml(
        tmp_path / "empty_secret.yaml",
        {"version": 1, "providers": {"active": None, "configs": {"local": {"kind": "fake", "model": "fake", "token": ""}}}},
    )
    loaded = load_config(cfg_empty_secret)
    assert loaded.providers.configs["local"].kind == "fake"


def test_invalid_yaml_and_non_mapping_rejected(tmp_path: Path) -> None:
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("version: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="Failed to parse"):
        load_config(bad_yaml)

    list_yaml = _write_yaml(tmp_path / "list.yaml", ["not", "a", "mapping"])
    with pytest.raises(ConfigError, match="must be a YAML mapping"):
        load_config(list_yaml)


def test_timezone_validation(tmp_path: Path) -> None:
    valid_path = _write_yaml(tmp_path / "ok.yaml", {"version": 1, "learner": {"timezone": "Asia/Ho_Chi_Minh"}})
    assert load_config(valid_path).learner.timezone == "Asia/Ho_Chi_Minh"

    invalid_path = _write_yaml(tmp_path / "bad_tz.yaml", {"version": 1, "learner": {"timezone": "Mars/Olympus"}})
    with pytest.raises(ConfigError, match="Unknown IANA timezone"):
        load_config(invalid_path)


@pytest.mark.parametrize(
    "bkt_override",
    [
        {"guess": 0.6, "slip": 0.4},
        {"guess": 0.7, "slip": 0.35},
        {"initial": 0.0},
        {"initial": 1.0},
        {"transition": -0.01},
        {"transition": 1.0},
        {"guess": 0.0},
        {"slip": 0.0},
    ],
)
def test_bkt_constraints_enforced(tmp_path: Path, bkt_override: dict[str, float]) -> None:
    cfg_path = _write_yaml(tmp_path / "bad_bkt.yaml", {"version": 1, "learning": {"bkt": bkt_override}})
    with pytest.raises(ConfigError, match="Invalid configuration"):
        load_config(cfg_path)


def test_bkt_valid_boundary_accepted(tmp_path: Path) -> None:
    cfg_path = _write_yaml(
        tmp_path / "ok_bkt.yaml",
        {"version": 1, "learning": {"bkt": {"initial": 0.25, "transition": 0.0, "guess": 0.5, "slip": 0.49}}},
    )
    loaded = load_config(cfg_path)
    assert loaded.learning.bkt.guess + loaded.learning.bkt.slip == pytest.approx(0.99)


def test_retries_and_network_constraints(tmp_path: Path) -> None:
    too_many_retries = _write_yaml(tmp_path / "retries.yaml", {"version": 1, "providers": {"retries": 3}})
    with pytest.raises(ConfigError, match="Invalid configuration"):
        load_config(too_many_retries)

    negative_retries = _write_yaml(tmp_path / "neg_retries.yaml", {"version": 1, "providers": {"retries": -1}})
    with pytest.raises(ConfigError, match="Invalid configuration"):
        load_config(negative_retries)

    ok_retries = _write_yaml(tmp_path / "ok_retries.yaml", {"version": 1, "providers": {"retries": 2}})
    assert load_config(ok_retries).providers.retries == 2

    network_enabled = _write_yaml(tmp_path / "net.yaml", {"version": 1, "runner": {"network": True}})
    with pytest.raises(ConfigError, match="Runner network must remain disabled"):
        load_config(network_enabled)


@pytest.mark.parametrize("bad_days", [[], [0, 1], [-1, 3], [3, 1], [1, 1, 3]])
def test_review_days_validation(tmp_path: Path, bad_days: list[int]) -> None:
    cfg_path = _write_yaml(tmp_path / "days.yaml", {"version": 1, "learning": {"review_days": bad_days}})
    with pytest.raises(ConfigError, match="Invalid configuration"):
        load_config(cfg_path)


def test_unsupported_version_rejected(tmp_path: Path) -> None:
    cfg_path = _write_yaml(tmp_path / "v2.yaml", {"version": 2})
    with pytest.raises(ConfigError, match="Unsupported config version"):
        load_config(cfg_path)


def test_policy_version_deterministic_and_policy_sensitive() -> None:
    cfg_a = ForgeConfig()
    cfg_b = ForgeConfig()
    assert cfg_a.policy_version() == cfg_b.policy_version()
    assert cfg_a.policy_version().startswith("policy-v1-")

    # Non-policy field changes must not mutate policy_version.
    cfg_tz = cfg_a.model_copy(
        update={"learner": cfg_a.learner.model_copy(update={"timezone": "UTC"})}
    )
    assert cfg_tz.policy_version() == cfg_a.policy_version()

    # Assessment-affecting policy changes must produce a distinct policy_version.
    cfg_threshold = cfg_a.model_copy(
        update={"learning": cfg_a.learning.model_copy(update={"mastery_threshold": 0.90})}
    )
    cfg_bkt = cfg_a.model_copy(
        update={
            "learning": cfg_a.learning.model_copy(
                update={"bkt": cfg_a.learning.bkt.model_copy(update={"transition": 0.15})}
            )
        }
    )
    cfg_reviews = cfg_a.model_copy(
        update={"learning": cfg_a.learning.model_copy(update={"review_days": [1, 4, 10]})}
    )
    assert len({cfg_a.policy_version(), cfg_threshold.policy_version(), cfg_bkt.policy_version(), cfg_reviews.policy_version()}) == 4


def test_save_and_load_roundtrip_and_forge_home_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORGE_HOME", str(tmp_path / "custom-home"))
    home = get_forge_home()
    assert home == (tmp_path / "custom-home").resolve()

    cfg = ForgeConfig()
    cfg.learner.timezone = "Europe/London"
    cfg.learner.goals = ["rust", "backend"]
    saved_path = save_config(cfg, forge_home=home)
    assert saved_path == home / "config.yaml"
    assert load_config(forge_home=home) == cfg
