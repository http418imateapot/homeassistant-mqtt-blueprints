"""Regression checks for evidence collection without a Docker dependency."""
import subprocess
import sys
from unittest.mock import Mock

import pytest

import docker_e2e as e2e


def test_broker_startup_race(monkeypatch):
    publish = Mock(side_effect=[subprocess.CalledProcessError(1, "docker"),
                                subprocess.TimeoutExpired("docker", 4), ""])
    monkeypatch.setattr(e2e, "docker", publish)
    monkeypatch.setattr(e2e.time, "sleep", Mock())
    e2e.wait_for_broker("broker")
    assert publish.call_count == 3
    for call in publish.call_args_list:
        assert call.args[:3] == ("exec", "broker", "mosquitto_pub")
        assert call.args[call.args.index("-q") + 1] == "1"
        assert call.args[call.args.index("-t") + 1] == "lab/ready"


def test_broker_startup_timeout(monkeypatch):
    error = subprocess.CalledProcessError(1, "docker")
    monkeypatch.setattr(e2e, "docker", Mock(side_effect=error))
    with pytest.raises(TimeoutError, match="Mosquitto") as failure:
        e2e.wait_for_broker("broker", timeout=0)
    assert failure.value.__cause__ is error


@pytest.mark.parametrize("failure", ["test", "broker-start", "interrupt", "log"])
def test_logs_precede_removal(tmp_path, monkeypatch, failure):
    logs = tmp_path / "logs"
    monkeypatch.setattr(sys, "argv", ["docker_e2e.py", "--log-dir", str(logs)])
    calls = []

    def docker(*args, timeout=60):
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
