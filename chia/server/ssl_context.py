from __future__ import annotations

from pathlib import Path
from typing import Any

from chia.util.default_root import ssl_path


def public_ssl_paths(path: Path, config: dict[str, Any]) -> tuple[Path, Path]:
    return (
        ssl_path(path, config["ssl"]["public_crt"]),
        ssl_path(path, config["ssl"]["public_key"]),
    )


def private_ssl_paths(path: Path, config: dict[str, Any]) -> tuple[Path, Path]:
    return (
        ssl_path(path, config["ssl"]["private_crt"]),
        ssl_path(path, config["ssl"]["private_key"]),
    )


def private_ssl_ca_paths(path: Path, config: dict[str, Any]) -> tuple[Path, Path]:
    return (
        ssl_path(path, config["private_ssl_ca"]["crt"]),
        ssl_path(path, config["private_ssl_ca"]["key"]),
    )


def chia_ssl_ca_paths(path: Path, config: dict[str, Any]) -> tuple[Path, Path]:
    return (
        ssl_path(path, config["chia_ssl_ca"]["crt"]),
        ssl_path(path, config["chia_ssl_ca"]["key"]),
    )
