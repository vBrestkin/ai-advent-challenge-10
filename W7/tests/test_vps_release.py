import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


HELPER = Path(__file__).resolve().parents[1] / "ops" / "profession-trial-release"
OLD = "a" * 40
NEW = "b" * 40
ARCHIVE = b"\x1f\x8btest docker save archive\x00"


@pytest.fixture
def vps(tmp_path):
    # Install the executable under a temporary root and replace only its Linux tool paths.
    root = tmp_path / "server"
    root.mkdir()
    (root / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (root / ".env").write_text("APP_VERSION=from-file\n", encoding="utf-8")
    options = root / "fake-options.json"
    log = root / "docker.jsonl"
    docker = tmp_path / "docker"
    docker.write_text(f"#!{sys.executable}\n" + f'''
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
version = os.environ.get("APP_VERSION")
actual_stdin = sys.stdin.buffer.read().hex() if args == ["load"] else None
with Path({str(log)!r}).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps({{"args": args, "version": version, "stdin": actual_stdin,
                             "docker_host": os.environ.get("DOCKER_HOST")}}) + "\\n")

options = json.loads(Path({str(options)!r}).read_text())
if args == ["--version"]:
    print("Docker version test")
if args == ["compose", "version"]:
    print("Docker Compose version test")
if args == ["load"] and options.get("load_fails"):
    sys.exit(1)
if args[:2] == ["image", "inspect"] and options.get("inspect_fails"):
    sys.exit(1)
if args[:3] == ["image", "inspect", "--format"]:
    print("1" if version in options.get("monitoring_versions", []) else "")
if args[0] == "compose" and "up" in args and version in options.get("up_fails", []):
    sys.exit(1)
''', encoding="utf-8")
    docker.chmod(0o700)
    flock = tmp_path / "flock"
    flock.write_text(f"#!{sys.executable}\n" + f'''
import fcntl, json, sys
from pathlib import Path

assert sys.argv[1:] == ["--exclusive", "--timeout", "120", "9"]
if json.loads(Path({str(options)!r}).read_text()).get("lock_fails"):
    sys.exit(1)
fcntl.flock(9, fcntl.LOCK_EX)
''', encoding="utf-8")
    flock.chmod(0o700)
    executable = tmp_path / HELPER.name
    script = HELPER.read_text(encoding="utf-8")
    script = (script.replace("/opt/profession-trial", str(root))
              .replace("/usr/bin/docker", str(docker)).replace("/usr/bin/flock", str(flock)))
    executable.write_text(script, encoding="utf-8")
    executable.chmod(0o700)
    marker = root / "current-release"

    def run(command, *, settings=None, extra=()):
        options.write_text(json.dumps(settings or {}), encoding="utf-8")
        return subprocess.run([str(executable), *extra], input=ARCHIVE, capture_output=True, timeout=15,
                              env={**os.environ, "SSH_ORIGINAL_COMMAND": command,
                                   "APP_VERSION": "outside", "DOCKER_HOST": "untrusted-environment"})

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return run, calls, marker


def test_check_reports_docker_and_compose_versions(vps):
    run, calls, marker = vps
    result = run("check")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [b"Docker version test", b"Docker Compose version test"]
    assert [call["args"] for call in calls()] == [["--version"], ["compose", "version"]]
    assert all(call["docker_host"] is None for call in calls())
    assert not marker.exists()


@pytest.mark.parametrize("command, extra", [
    ("", ()), ("status", ()), ("check\n", ()), ("check", ("debug",)),
    (f"deploy {NEW.upper()}", ()), (f"deploy {NEW}\n", ()),
    (f"deploy  {NEW}", ()), (f"deploy {NEW} other", ()), (f"deploy {NEW[:-1]}", ()),
])
def test_an_unknown_command_or_extra_argument_never_calls_docker(vps, command, extra):
    run, calls, marker = vps
    result = run(command, extra=extra)
    assert result.returncode != 0
    assert calls() == []
    assert not marker.exists()


def test_a_healthy_new_release_replaces_the_previous_success_marker(vps):
    run, calls, marker = vps
    marker.write_text(OLD + "\n")
    result = run(f"deploy {NEW}")
    assert result.returncode == 0, result.stderr
    assert marker.read_text() == NEW + "\n"
    load, inspect, capability, up = calls()
    assert load["args"] == ["load"] and load["stdin"] == ARCHIVE.hex()
    assert inspect["args"] == ["image", "inspect", f"career-api:{NEW}", f"career-web:{NEW}"]
    assert capability["args"][:3] == ["image", "inspect", "--format"]
    assert up["args"] == ["compose", "--project-directory", str(marker.parent),
                          "--env-file", str(marker.parent / ".env"), "--file", str(marker.parent / "compose.yaml"),
                          "up", "--detach", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "60"]
    assert up["version"] == NEW and up["docker_host"] is None
    assert list(marker.parent.glob(".release.*")) == []


@pytest.mark.parametrize("stage", ["load_fails", "inspect_fails", "lock_fails"])
def test_failure_before_start_preserves_live_release(vps, stage):
    run, calls, marker = vps
    marker.write_text(OLD + "\n")
    result = run(f"deploy {NEW}", settings={stage: True})
    assert result.returncode != 0
    assert marker.read_text() == OLD + "\n"
    assert not any(call["args"][0] == "compose" for call in calls())
    if stage == "lock_fails":
        assert calls() == []


def test_failed_readiness_attempts_previous_release_and_preserves_marker(vps):
    run, calls, marker = vps
    marker.write_text(OLD + "\n")
    result = run(f"deploy {NEW}", settings={"up_fails": [NEW]})
    assert result.returncode != 0
    assert marker.read_text() == OLD + "\n"
    assert [call["version"] for call in calls() if call["args"][0] == "compose"] == [NEW, OLD]
    assert list(marker.parent.glob(".release.*")) == []


def test_failed_first_release_is_never_marked_successful(vps):
    run, calls, marker = vps
    result = run(f"deploy {NEW}", settings={"up_fails": [NEW]})
    assert result.returncode != 0
    assert [call["version"] for call in calls() if call["args"][0] == "compose"] == [NEW]
    assert not marker.exists()


def test_a_monitoring_release_requires_the_preinstalled_overlay(vps):
    run, calls, marker = vps
    marker.write_text(OLD + "\n")
    result = run(f"deploy {NEW}", settings={"monitoring_versions": [NEW]})
    assert result.returncode != 0
    assert b"compose.monitoring.yaml" in result.stderr
    assert marker.read_text() == OLD + "\n"
    assert not any(call["args"][0] == "compose" for call in calls())


def test_a_healthy_monitoring_release_starts_the_full_stack(vps):
    run, calls, marker = vps
    overlay = marker.parent / "compose.monitoring.yaml"
    overlay.write_text("services: {}\n", encoding="utf-8")
    marker.write_text(OLD + "\n")
    result = run(f"deploy {NEW}", settings={"monitoring_versions": [NEW]})
    assert result.returncode == 0, result.stderr
    assert marker.read_text() == NEW + "\n"
    steps = [call["args"] for call in calls() if call["args"][0] == "compose"]
    assert len(steps) == 1
    assert str(overlay) in steps[0] and "up" in steps[0]


def test_rollback_to_a_legacy_release_stops_only_monitoring_services(vps):
    run, calls, marker = vps
    overlay = marker.parent / "compose.monitoring.yaml"
    overlay.write_text("services: {}\n", encoding="utf-8")
    marker.write_text(OLD + "\n")
    result = run(f"deploy {NEW}", settings={"monitoring_versions": [NEW], "up_fails": [NEW]})
    assert result.returncode != 0
    assert marker.read_text() == OLD + "\n"
    steps = [call for call in calls() if call["args"][0] == "compose"]
    assert [call["version"] for call in steps] == [NEW, OLD, OLD]
    assert str(overlay) in steps[0]["args"] and "up" in steps[0]["args"]
    assert steps[1]["args"][-4:] == ["stop", "observer", "prometheus", "grafana"]
    assert str(overlay) not in steps[2]["args"] and "up" in steps[2]["args"]
