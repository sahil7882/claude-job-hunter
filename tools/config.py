#!/usr/bin/env python3
"""Load jobflow settings: config/settings.toml, an optional local override, then env.

Precedence, highest first:
  1. environment variables named in ENV_OVERRIDES (e.g. JOBFLOW_AUTO_SUBMIT=true)
  2. config/settings.local.toml (gitignored, per machine)
  3. config/settings.toml (committed defaults)

Values are typed by the committed default: an override for a boolean must be a
recognised boolean word, an override for an integer must parse as one. Anything
else is an error, never a silent fallback - a typo must not flip auto_submit on.

CLI:
  python tools/config.py get submit.auto_submit     -> prints true / false / value
  python tools/config.py show                       -> prints the merged settings as JSON

Exit codes: 0 ok, 2 bad key, bad value or unreadable file.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = ROOT / "config" / "settings.toml"
LOCAL = ROOT / "config" / "settings.local.toml"

# env var -> (section, key). Add an entry here to make a setting overridable per run.
ENV_OVERRIDES = {
    "JOBFLOW_AUTO_SUBMIT": ("submit", "auto_submit"),
    "JOBFLOW_SUBMIT_BROWSER": ("submit", "browser"),
}

# String settings limited to a fixed set of values; checked after every layer is merged,
# the committed defaults included.
CHOICES = {
    ("submit", "browser"): {"auto", "playwright", "chrome"},
    ("watcher", "mail_provider"): {"gmail"},
}

TRUE_WORDS = {"true", "1", "yes", "on"}
FALSE_WORDS = {"false", "0", "no", "off"}


class ConfigError(Exception):
    pass


def _read_toml(path: Path) -> dict:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML: {exc}") from exc


def _coerce(raw, default, where: str):
    """Convert an override to the type of its committed default, or raise."""
    if isinstance(default, bool):
        if isinstance(raw, bool):
            return raw
        word = str(raw).strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
        raise ConfigError(f"{where}: expected true/false, got {raw!r}")
    if isinstance(default, int):
        if isinstance(raw, bool):
            raise ConfigError(f"{where}: expected an integer, got {raw!r}")
        try:
            return int(str(raw).strip())
        except ValueError:
            raise ConfigError(f"{where}: expected an integer, got {raw!r}") from None
    if isinstance(default, list):
        if not isinstance(raw, list):
            raise ConfigError(f"{where}: expected a list, got {raw!r}")
        return raw
    return (raw if isinstance(raw, str) else str(raw)).strip()


def load(defaults: Path = DEFAULTS, local: Path = LOCAL, env=None) -> dict:
    env = os.environ if env is None else env
    if not defaults.is_file():
        raise ConfigError(f"{defaults}: missing")
    cfg = _read_toml(defaults)

    if local.is_file():
        for section, values in _read_toml(local).items():
            if section not in cfg or not isinstance(values, dict):
                raise ConfigError(f"{local}: unknown section [{section}]")
            for key, raw in values.items():
                if key not in cfg[section]:
                    raise ConfigError(f"{local}: unknown key {section}.{key}")
                cfg[section][key] = _coerce(raw, cfg[section][key], f"{local} {section}.{key}")

    for var, (section, key) in ENV_OVERRIDES.items():
        if var in env:
            cfg[section][key] = _coerce(env[var], cfg[section][key], var)

    for (section, key), allowed in CHOICES.items():
        value = cfg.get(section, {}).get(key)
        if value is not None and value not in allowed:
            raise ConfigError(f"{section}.{key}: expected one of {sorted(allowed)}, got {value!r}")
    return cfg


def get(cfg: dict, dotted: str):
    section, _, key = dotted.partition(".")
    if not key or section not in cfg or key not in cfg[section]:
        raise ConfigError(f"unknown setting {dotted!r}")
    return cfg[section][key]


def _render(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return str(value)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get", help="print one setting, e.g. submit.auto_submit")
    g.add_argument("key")
    sub.add_parser("show", help="print all merged settings as JSON")
    args = parser.parse_args(argv)
    try:
        cfg = load()
        if args.cmd == "get":
            print(_render(get(cfg, args.key)))
        else:
            print(json.dumps(cfg, indent=2))
    except ConfigError as exc:
        print(f"config: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
