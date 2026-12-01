from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from chia.cmds.chia import cli
from chia.daemon.server import pid_path_for_service
from chia.init.init_funcs import chia_init
from chia.server.ssl_context import private_ssl_ca_paths
from chia.util.config import load_config
from chia.util.default_root import (
    cache_dir,
    child_environment,
    config_dir,
    resolve_root_path,
    runtime_dir,
    ssl_path,
    state_root,
)


@pytest.fixture
def xdg_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if sys.platform in {"win32", "darwin"}:
        pytest.skip("Linux/Unix XDG layout")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CHIA_PATH_LAYOUT", "platform")
    monkeypatch.delenv("CHIA_ROOT", raising=False)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    for variable, name in (
        ("XDG_CONFIG_HOME", "configuration"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
        ("XDG_CACHE_HOME", "cache"),
    ):
        monkeypatch.setenv(variable, str(tmp_path / name))
    return tmp_path


def test_platform_roots(xdg_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_base = xdg_home / "runtime"
    runtime_base.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_base))

    instance = Path("chia/mainnet")
    root = resolve_root_path(override=None)
    assert root == xdg_home / "data" / instance
    assert config_dir(root) == xdg_home / "configuration" / instance
    assert state_root(root) == xdg_home / "state" / instance
    assert cache_dir(root) == xdg_home / "cache" / instance
    assert pid_path_for_service(root, "chia_daemon") == runtime_base / instance / "chia_daemon.pid"
    assert "CHIA_ROOT" not in child_environment(root)
    assert child_environment(root)["CHIA_PATH_LAYOUT"] == "platform"
    assert child_environment(xdg_home / "simulator")["CHIA_ROOT"] == str(xdg_home / "simulator")

    runtime_base.chmod(0o755)
    assert runtime_dir(root) == state_root(root) / "run"
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")
    monkeypatch.setenv("XDG_CACHE_HOME", "")
    assert config_dir(root) == xdg_home / ".config" / instance
    assert cache_dir(root) == xdg_home / ".cache" / instance


def test_explicit_roots_take_precedence(xdg_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = resolve_root_path(override=None)

    runner = CliRunner()
    platform = runner.invoke(cli, ["paths"], catch_exceptions=False)
    assert platform.exit_code == 0
    assert f"Config:  {config_dir(root)}" in platform.output
    explicit = runner.invoke(
        cli,
        ["--root-path", str(root), "--keys-root-path", str(xdg_home / "keys"), "paths"],
        catch_exceptions=False,
    )
    assert explicit.exit_code == 0
    assert f"Config:  {root / 'config'}" in explicit.output
    assert f"Keys:    {xdg_home / 'keys'}" in explicit.output
    assert not list(xdg_home.iterdir())

    monkeypatch.setenv("CHIA_ROOT", str(root))
    assert resolve_root_path(override=None) == root
    assert config_dir(root) == root / "config"
    assert child_environment(root)["CHIA_ROOT"] == str(root)


def test_platform_child_cli(xdg_home: Path) -> None:
    root = resolve_root_path(override=None)
    process = subprocess.run(
        [sys.executable, "-m", "chia.cmds.chia", "paths"],
        env=child_environment(root),
        capture_output=True,
        text=True,
        check=True,
    )
    assert f"Config:  {config_dir(root)}" in process.stdout
    assert f"Data:    {root}" in process.stdout
    assert not list(xdg_home.iterdir())


def test_init_platform_install(xdg_home: Path) -> None:
    root = resolve_root_path(override=None)
    assert chia_init(root, should_check_keys=False) == 0
    config = load_config(root, "config.yaml")
    assert (config_dir(root) / "config.yaml").is_file()

    ca_cert, ca_key = private_ssl_ca_paths(root, config)
    assert ca_cert == config_dir(root) / "ssl" / "ca" / "private_ca.crt"
    assert ca_key == config_dir(root) / "ssl" / "ca" / "private_ca.key"
    assert ca_cert.is_file()
    assert ca_key.is_file()
    assert ssl_path(root, xdg_home / "external.crt") == xdg_home / "external.crt"
    assert ssl_path(root, "custom/file.crt") == root / "custom" / "file.crt"
    assert (root / "db" / "blockchain_v2_mainnet.sqlite").is_file()
    assert not (root / "config").exists()
    assert not (xdg_home / ".chia").exists()
    assert chia_init(root, should_check_keys=False) == -1
