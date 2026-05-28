"""Tests for the generic YAML-to-shell exporter."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = PROJECT_ROOT / "scripts" / "read_config.py"
ENV_MAP_PATH = PROJECT_ROOT / "config" / "schemas" / "env-map.yaml"
JACI_CONFIG_PATH = PROJECT_ROOT / "config" / "sites" / "jaci.yaml"


def load_module() -> Any:
    """Load read_config.py as a Python module for unit testing."""
    spec = importlib.util.spec_from_file_location("read_config", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["read_config"] = module
    spec.loader.exec_module(module)
    return module


def test_cli_exports_expected_values() -> None:
    """The CLI should export values from YAML and derived defaults."""
    env = os.environ.copy()
    env["USER"] = "test.user"
    env.pop("STACK_ROOT", None)
    env.pop("PROJECT_ROOT", None)

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            str(JACI_CONFIG_PATH),
            "--env-map",
            str(ENV_MAP_PATH),
        ],
        check=True,
        text=True,
        capture_output=True,
        env=env,
    )

    output = result.stdout

    assert "export PROJECT_ROOT=/p/projetos/monan_das/test.user" in output
    assert "export STACK_OWNER=joao.gerd" in output
    assert (
        "export STACK_WORK_ROOT="
        "/p/projetos/monan_das/joao.gerd/work/"
        "spack-stack-inpe-overlay-20260515T181917Z"
    ) in output
    assert "export STACK_ROOT=" in output
    assert "export ALLOW_LOGIN_NODE_MPI_TESTS=0" in output
    assert "export MONAN_JEDI_SUBMIT_JOB=1" in output


def test_environment_variable_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    """Existing environment variables should override YAML by default."""
    module = load_module()
    site_config = module.load_yaml(JACI_CONFIG_PATH)
    env_map = module.load_yaml(ENV_MAP_PATH)

    monkeypatch.setenv("MONAN_JEDI_BUILD_JOBS", "32")

    exports = module.build_exports(site_config, env_map, override_env=True)

    assert "export MONAN_JEDI_BUILD_JOBS=32" in exports


def test_no_environment_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """The override behavior can be disabled when strict YAML values are needed."""
    module = load_module()
    site_config = module.load_yaml(JACI_CONFIG_PATH)
    env_map = module.load_yaml(ENV_MAP_PATH)

    monkeypatch.setenv("MONAN_JEDI_BUILD_JOBS", "32")

    exports = module.build_exports(site_config, env_map, override_env=False)

    assert "export MONAN_JEDI_BUILD_JOBS=8" in exports


def test_missing_required_value_raises_error() -> None:
    """Required variables should fail loudly when they cannot be resolved."""
    module = load_module()

    site_config = {
        "project": {},
        "stack": {
            "owner": "joao.gerd",
            "instance": "example-stack",
            "env_name": "example-env",
            "env_module": "example-module",
        },
    }
    env_map = module.load_yaml(ENV_MAP_PATH)

    with pytest.raises(module.ConfigError, match="PROJECT_ROOT"):
        module.build_exports(site_config, env_map, override_env=False)
