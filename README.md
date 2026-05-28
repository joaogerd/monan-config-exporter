# MONAN Config Exporter

Generic YAML-to-shell exporter for MONAN-JEDI site configurations.

The goal is to keep files such as `config/sites/jaci.yaml` simple and friendly
for users, while moving the technical mapping between YAML paths and environment
variables to `config/schemas/env-map.yaml`.

## Layout

```text
scripts/
  read_config.py              # Generic exporter
config/
  sites/
    jaci.yaml                 # User-facing JACI example
  schemas/
    env-map.yaml              # Technical env mapping
tests/
  test_read_config.py         # Pytest test suite
```

## Usage

From Bash:

```bash
eval "$(python3 scripts/read_config.py config/sites/jaci.yaml \
  --env-map config/schemas/env-map.yaml)"
```

By default, an already exported environment variable takes precedence over the
YAML value:

```bash
export MONAN_JEDI_BUILD_JOBS=32
eval "$(python3 scripts/read_config.py config/sites/jaci.yaml \
  --env-map config/schemas/env-map.yaml)"
```

To force YAML values to be used instead:

```bash
eval "$(python3 scripts/read_config.py config/sites/jaci.yaml \
  --env-map config/schemas/env-map.yaml \
  --no-env-override)"
```

## Run tests

```bash
python3 -m pip install -e '.[test]'
pytest -q
```

## Design

`jaci.yaml` describes domain concepts:

- `project`
- `stack`
- `build`
- `model`
- `compilers`
- `mpi`
- `ctest`
- `pbs`

`env-map.yaml` describes how those concepts become shell variables.

This avoids hardcoding `PROJECT_ROOT`, `STACK_ROOT`, `MONAN_JEDI_CC`, and similar
variables directly inside the Python code.
