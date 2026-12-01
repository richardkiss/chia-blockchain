from __future__ import annotations

import os
from pathlib import Path


def resolve_root_path(*, override: Path | None) -> Path:
    if override is not None:
        return override.expanduser().resolve()
    return Path(os.environ.get("CHIA_ROOT", "~/.chia/mainnet")).expanduser().resolve()


def config_dir(root_path: Path) -> Path:
    return root_path / "config"


def ssl_path(root_path: Path, path: str | Path) -> Path:
    return root_path / path


def state_root(root_path: Path) -> Path:
    return root_path


def runtime_dir(root_path: Path) -> Path:
    return root_path / "run"


def cache_dir(root_path: Path) -> Path:
    return root_path.resolve() / "cache"


def child_environment(root_path: Path) -> dict[str, str]:
    return {**os.environ, "CHIA_ROOT": os.fspath(root_path)}


DEFAULT_ROOT_PATH = resolve_root_path(override=None)

DEFAULT_KEYS_ROOT_PATH = Path(os.path.expanduser(os.getenv("CHIA_KEYS_ROOT", "~/.chia_keys"))).resolve()

SIMULATOR_ROOT_PATH = Path(os.path.expanduser(os.getenv("CHIA_SIMULATOR_ROOT", "~/.chia/simulator"))).resolve()
