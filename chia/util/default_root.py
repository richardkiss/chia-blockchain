from __future__ import annotations

import os
import stat
import sys
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

_legacy_layout = ContextVar("chia_legacy_layout", default=False)


@contextmanager
def use_legacy_layout() -> Generator[None, None, None]:
    token = _legacy_layout.set(True)
    try:
        yield
    finally:
        _legacy_layout.reset(token)


@dataclass(frozen=True)
class _PlatformDirs:
    config: Path
    data: Path
    state: Path
    cache: Path
    runtime: Path


def _absolute_env_path(variable: str) -> Path | None:
    value = os.environ.get(variable)
    if value is not None:
        path = Path(value)
        if path.is_absolute():
            return path
    return None


def _xdg_runtime_base() -> Path | None:
    base = _absolute_env_path("XDG_RUNTIME_DIR")
    if base is not None:
        try:
            info = base.stat()
        except OSError:
            return None
        if stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.getuid():
            return base
    return None


def _platform_dirs() -> _PlatformDirs:
    home = Path.home()
    profile = Path("chia") / "mainnet"
    if sys.platform == "darwin":
        support = home / "Library" / "Application Support" / profile
        return _PlatformDirs(
            config=support / "config",
            data=support,
            state=home / "Library" / "Logs" / profile,
            cache=home / "Library" / "Caches" / profile,
            runtime=support / "run",
        )
    if sys.platform == "win32":
        local_app_data = _absolute_env_path("LOCALAPPDATA") or home / "AppData" / "Local"
        support = local_app_data / profile
        return _PlatformDirs(
            config=support / "config",
            data=support,
            state=support / "state",
            cache=support / "cache",
            runtime=support / "run",
        )

    state = (_absolute_env_path("XDG_STATE_HOME") or home / ".local" / "state") / profile
    return _PlatformDirs(
        config=(_absolute_env_path("XDG_CONFIG_HOME") or home / ".config") / profile,
        data=(_absolute_env_path("XDG_DATA_HOME") or home / ".local" / "share") / profile,
        state=state,
        cache=(_absolute_env_path("XDG_CACHE_HOME") or home / ".cache") / profile,
        runtime=state / "run",
    )


def _platform_layout_enabled() -> bool:
    return (
        os.environ.get("CHIA_PATH_LAYOUT") == "platform" and "CHIA_ROOT" not in os.environ and not _legacy_layout.get()
    )


def _selected_platform_dirs(root_path: Path) -> _PlatformDirs | None:
    if _platform_layout_enabled():
        dirs = _platform_dirs()
        if root_path == dirs.data or root_path == dirs.data.resolve():
            return dirs
    return None


def resolve_root_path(*, override: Path | None) -> Path:
    if override is not None:
        return Path(override).expanduser().resolve()
    if _platform_layout_enabled():
        return _platform_dirs().data.resolve()
    return Path(os.environ.get("CHIA_ROOT", "~/.chia/mainnet")).expanduser().resolve()


def config_dir(root_path: Path) -> Path:
    dirs = _selected_platform_dirs(root_path)
    return root_path / "config" if dirs is None else dirs.config


def ssl_path(root_path: Path, path: str | Path) -> Path:
    path = Path(path)
    dirs = _selected_platform_dirs(root_path)
    if dirs is not None and path.parts[:1] == ("config",):
        return dirs.config.joinpath(*path.parts[1:])
    return root_path / path


def state_root(root_path: Path) -> Path:
    dirs = _selected_platform_dirs(root_path)
    return root_path if dirs is None else dirs.state


def runtime_dir(root_path: Path) -> Path:
    dirs = _selected_platform_dirs(root_path)
    if dirs is None:
        return root_path / "run"
    if sys.platform not in {"darwin", "win32"}:
        runtime_base = _xdg_runtime_base()
        if runtime_base is not None:
            return runtime_base / "chia" / "mainnet"
    return dirs.runtime


def cache_dir(root_path: Path) -> Path:
    dirs = _selected_platform_dirs(root_path)
    return root_path.resolve() / "cache" if dirs is None else dirs.cache


def child_environment(root_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    if _selected_platform_dirs(root_path) is None:
        env["CHIA_ROOT"] = os.fspath(root_path)
    return env


DEFAULT_ROOT_PATH = resolve_root_path(override=None)

DEFAULT_KEYS_ROOT_PATH = Path(os.path.expanduser(os.getenv("CHIA_KEYS_ROOT", "~/.chia_keys"))).resolve()

SIMULATOR_ROOT_PATH = Path(os.path.expanduser(os.getenv("CHIA_SIMULATOR_ROOT", "~/.chia/simulator"))).resolve()
