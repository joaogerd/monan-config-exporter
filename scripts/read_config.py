#!/usr/bin/env python3
"""Read a YAML site configuration and emit POSIX shell exports.

This module keeps the user-facing site configuration simple while moving the
technical mapping between YAML paths and environment variables to a separate
``env-map.yaml`` file.

Typical usage from Bash::

    eval "$(python3 scripts/read_config.py config/sites/jaci.yaml \
        --env-map config/schemas/env-map.yaml)"

Environment precedence
----------------------
By default, existing environment variables take precedence over values resolved
from YAML. This makes it possible to override selected values from the shell or
from a scheduler without editing the site configuration file.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover - depends on runtime environment
    raise SystemExit("ERROR: PyYAML is required. Install it with: pip install pyyaml") from exc


_TEMPLATE_PATTERN = re.compile(r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class EnvSpec:
    """Specification describing how one environment variable is resolved.

    Attributes:
        name: Environment variable name to export.
        path: Dot-separated path inside the site YAML file.
        default: Static fallback value used when ``path`` is missing or empty.
        default_from_env: Environment variable used as fallback.
        default_template: Template fallback with ``${VAR}`` placeholders resolved
            from already computed variables or from the current process
            environment.
        required: Whether the value must be present after fallback resolution.
        value_type: Optional type conversion. Currently supports ``bool`` and
            ``path_list``.
    """

    name: str
    path: str
    default: Any = None
    default_from_env: str | None = None
    default_template: str | None = None
    required: bool = False
    value_type: str | None = None


class ConfigError(ValueError):
    """Raised when the configuration or environment mapping is invalid."""


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML file and ensure the root document is a mapping.

    Args:
        path: Path to the YAML file.

    Returns:
        Parsed YAML content. Empty YAML files are returned as an empty dict.

    Raises:
        ConfigError: If the YAML root is not a mapping.
    """
    with path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)

    if data is None:
        return {}

    if not isinstance(data, dict):
        raise ConfigError(f"YAML root must be a mapping: {path}")

    return data


def get_nested_value(data: Mapping[str, Any], dotted_path: str) -> Any:
    """Return a nested YAML value addressed by a dot-separated path.

    Args:
        data: Parsed YAML mapping.
        dotted_path: Path such as ``stack.root`` or ``pbs.queue``.

    Returns:
        The resolved value, or ``None`` when any path component is missing.
    """
    current: Any = data

    for key in dotted_path.split("."):
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]

    return current


def is_empty(value: Any) -> bool:
    """Return whether a YAML value should be treated as unset.

    Empty strings and explicit ``null`` values are considered unset. Numeric
    zero and boolean ``False`` are valid values and must not be treated as empty.
    """
    return value is None or value == ""


def expand_template(template: str, resolved: Mapping[str, str]) -> str:
    """Expand ``${VAR}`` placeholders using resolved values and ``os.environ``.

    Args:
        template: Template string containing optional ``${VAR}`` placeholders.
        resolved: Environment values resolved earlier in the current run.

    Returns:
        Template with placeholders replaced when known. Unknown placeholders are
        left unchanged and may still be expanded later by ``os.path.expandvars``.
    """

    def replace(match: re.Match[str]) -> str:
        name = match.group("name")
        if name in resolved:
            return resolved[name]
        return os.environ.get(name, match.group(0))

    return _TEMPLATE_PATTERN.sub(replace, template)


def normalize_value(value: Any, value_type: str | None = None) -> str:
    """Convert a YAML/Python value into a shell-friendly string.

    Args:
        value: Input value read from YAML or from fallback rules.
        value_type: Optional conversion type. Supported values are ``bool`` and
            ``path_list``.

    Returns:
        String suitable for safe shell quoting.

    Raises:
        ConfigError: If ``value_type`` is unknown.
    """
    if value_type == "bool":
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "on"}:
                return "1"
            if normalized in {"0", "false", "no", "off"}:
                return "0"
        return "1" if bool(value) else "0"

    if value_type == "path_list":
        if isinstance(value, list):
            return ":".join(os.path.expandvars(str(item)) for item in value)
        return os.path.expandvars(str(value))

    if value_type not in {None, "str"}:
        raise ConfigError(f"Unsupported value type: {value_type}")

    if isinstance(value, bool):
        return "1" if value else "0"

    if isinstance(value, list):
        return ":".join(os.path.expandvars(str(item)) for item in value)

    return os.path.expandvars(str(value))


def parse_env_specs(env_map: Mapping[str, Any]) -> list[EnvSpec]:
    """Parse the technical environment mapping file.

    Args:
        env_map: Parsed content of ``env-map.yaml``.

    Returns:
        Ordered list of environment specifications.

    Raises:
        ConfigError: If the mapping is malformed.
    """
    variables = env_map.get("variables")
    if not isinstance(variables, Mapping):
        raise ConfigError("env-map.yaml must contain a 'variables' mapping.")

    specs: list[EnvSpec] = []
    for name, raw_spec in variables.items():
        if not isinstance(name, str):
            raise ConfigError("Environment variable names must be strings.")
        if not isinstance(raw_spec, Mapping):
            raise ConfigError(f"Invalid specification for {name!r}.")
        if "path" not in raw_spec:
            raise ConfigError(f"Missing 'path' for {name!r}.")

        specs.append(
            EnvSpec(
                name=name,
                path=str(raw_spec["path"]),
                default=raw_spec.get("default"),
                default_from_env=raw_spec.get("default_from_env"),
                default_template=raw_spec.get("default_template"),
                required=bool(raw_spec.get("required", False)),
                value_type=raw_spec.get("type"),
            )
        )

    return specs


def resolve_value(
    *,
    spec: EnvSpec,
    site_config: Mapping[str, Any],
    resolved: Mapping[str, str],
    override_env: bool,
) -> str:
    """Resolve one environment variable according to its ``EnvSpec``.

    Args:
        spec: Variable resolution specification.
        site_config: Parsed user-facing site configuration.
        resolved: Values already resolved in the current run.
        override_env: Whether existing process environment variables have
            precedence over YAML and fallback values.

    Returns:
        Normalized string value.

    Raises:
        ConfigError: If a required value cannot be resolved.
    """
    if override_env and spec.name in os.environ:
        return os.environ[spec.name]

    value = get_nested_value(site_config, spec.path)

    if is_empty(value):
        if spec.default_from_env:
            value = os.environ.get(spec.default_from_env)
        elif spec.default_template is not None:
            value = expand_template(spec.default_template, resolved)
        elif spec.default is not None:
            value = spec.default

    if is_empty(value) and spec.required:
        raise ConfigError(
            f"Missing required value for {spec.name!r}. "
            f"Expected YAML path: {spec.path!r}."
        )

    return normalize_value("" if value is None else value, spec.value_type)


def emit_export(name: str, value: str) -> str:
    """Create one POSIX-safe shell export statement.

    Args:
        name: Environment variable name.
        value: Environment variable value.

    Returns:
        Shell statement such as ``export NAME='value'``.
    """
    return f"export {name}={shlex.quote(value)}"


def build_exports(
    site_config: Mapping[str, Any],
    env_map: Mapping[str, Any],
    *,
    override_env: bool = True,
) -> list[str]:
    """Build all shell export statements from configuration files.

    Args:
        site_config: Parsed user-facing site configuration.
        env_map: Parsed technical mapping configuration.
        override_env: Whether existing environment variables take precedence.

    Returns:
        List of shell export statements, preserving the order from
        ``env-map.yaml``.
    """
    resolved: dict[str, str] = {}
    exports: list[str] = []

    for spec in parse_env_specs(env_map):
        value = resolve_value(
            spec=spec,
            site_config=site_config,
            resolved=resolved,
            override_env=override_env,
        )
        resolved[spec.name] = value
        exports.append(emit_export(spec.name, value))

    return exports


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Read a YAML site configuration and emit shell exports."
    )
    parser.add_argument("config", type=Path, help="Path to the site YAML file.")
    parser.add_argument(
        "--env-map",
        type=Path,
        required=True,
        help="Path to the environment mapping YAML file.",
    )
    parser.add_argument(
        "--no-env-override",
        action="store_true",
        help="Do not let existing environment variables override YAML values.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the command-line interface."""
    args = parse_args(argv)
    site_config = load_yaml(args.config)
    env_map = load_yaml(args.env_map)

    exports = build_exports(
        site_config,
        env_map,
        override_env=not args.no_env_override,
    )

    for line in exports:
        print(line)

    return 0


if __name__ == "__main__":  # pragma: no cover
    try:
        raise SystemExit(main())
    except ConfigError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
