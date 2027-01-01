"""Regression checks for evidence collection without a Docker dependency."""
import subprocess
import sys
from unittest.mock import Mock

import pytest

import docker_e2e as e2e


@pytest.mark.parametrize("failure", ["test", "broker-start", "interrupt", "log"])
def test_logs_precede_removal(tmp_path, monkeypatch, failure):
    logs = tmp_path / "logs"
    monkeypatch.setattr(sys, "argv", ["docker_e2e.py", "--log-dir", str(logs)])
    calls = []

    def docker(*args):
        if args[:2] == ("network", "rm"):
            calls.append("remove network")
        elif args[0] == "rm":
            calls.append("remove " + args[-1].split("-")[-1])
        elif args[0] == "start" and failure == "broker-start":
            raise RuntimeError("broker did not start")

    def collect(cmd, *, stdout, stderr, check, timeout):
        assert cmd[:3] == ["docker", "logs", "--timestamps"]
        assert stderr == subprocess.STDOUT and check and timeout > 0
        name = cmd[-1].split("-")[-1]
        calls.append("save " + name)
        if failure == "log" and name == "ha":
            raise subprocess.TimeoutExpired(cmd, timeout)
        stdout.write(b"container output")

    def subscribe(cmd, *, stdout):
        stdout.write(b"lab/output ON\n")
        return Mock()

    def exercise(*args):
        if failure == "interrupt":
            raise KeyboardInterrupt
        raise RuntimeError("test failed")

    monkeypatch.setattr(e2e, "docker", docker)
    monkeypatch.setattr(subprocess, "run", collect)
    monkeypatch.setattr(subprocess, "Popen", subscribe)
    monkeypatch.setattr(e2e, "exercise", exercise)
    expected = {"interrupt": KeyboardInterrupt, "log": subprocess.TimeoutExpired}
    with pytest.raises(expected.get(failure, RuntimeError)) as error:
        e2e.main()
    if failure == "log":
        assert isinstance(error.value.__context__, RuntimeError)
    if failure != "broker-start":
        assert calls[:2] == ["save ha", "remove ha"]
        assert (logs / "mqtt.log").read_bytes() == b"lab/output ON\n"
        if failure != "log":
            assert (logs / "home-assistant.log").read_bytes() == b"container output"
    assert calls[-3:] == ["save mq", "remove mq", "remove network"]
    assert (logs / "mosquitto.log").read_bytes() == b"container output"


def test_evidence_directory_must_be_new(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["docker_e2e.py", "--log-dir", str(tmp_path)])
    with pytest.raises(SystemExit) as error:
        e2e.main()
    assert error.value.code == 2
