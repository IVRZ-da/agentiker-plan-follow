"""auto_verify_task: Gateway-PATH erbt keine User-Bin-Verzeichnisse -> PATH ergaenzen.

Befund Stage-Gate-Pilot P0 (m1-verify-path): Der Gateway-Prozess (systemd) hat kein
~/.cargo/bin in PATH; 'verify: cargo ...' endete dort mit exit 127, obwohl der Befehl
in der Login-Shell laeuft.
"""
from __future__ import annotations

import os

from plan_follow.tools import auto


def _fake_home(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    cargo = fake_home / ".cargo" / "bin"
    cargo.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    return cargo


def test_verify_env_ergaenzt_user_bin(tmp_path, monkeypatch):
    cargo = _fake_home(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    parts = auto._verify_env()["PATH"].split(os.pathsep)

    assert parts[:2] == ["/usr/bin", "/bin"], "bestehende PATH muss vorn stehen bleiben"
    assert str(cargo) in parts


def test_verify_env_kein_duplikat(tmp_path, monkeypatch):
    cargo = _fake_home(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", f"/usr/bin:/bin{os.pathsep}{cargo}")

    parts = auto._verify_env()["PATH"].split(os.pathsep)

    assert parts.count(str(cargo)) == 1


def test_auto_verify_task_findet_tool_in_user_bin(tmp_path, monkeypatch):
    cargo = _fake_home(tmp_path, monkeypatch)
    tool = cargo / "p0pilot-cargo"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    result = auto.auto_verify_task("p0pilot-cargo")

    assert result["status"] == "passed", result
    assert result["exit_code"] == 0
