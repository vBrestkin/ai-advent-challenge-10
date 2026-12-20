import gzip
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/career-week7.yml"
SHA = "b" * 40


@pytest.fixture
def workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def step(job, step_id):
    return next(candidate for candidate in job["steps"] if candidate.get("id") == step_id)


def write_executable(path, content):
    path.write_text(f"#!{sys.executable}\n{content}", encoding="utf-8")
    path.chmod(0o700)


def run_step(run, cwd, **env):
    return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", run], cwd=cwd,
                          env={**os.environ, **env}, capture_output=True, text=True, timeout=15)


def test_given_a_pull_request_only_unprivileged_checks_are_eligible(workflow):
    # PyYAML uses YAML 1.1, so an unquoted on key is parsed as a boolean.
    events = workflow.get("on", workflow.get(True))
    assert events["pull_request"]["branches"] == ["main"]
    assert events["push"]["branches"] == ["main"]
    assert "pull_request_target" not in events
    assert workflow["permissions"] == {"contents": "read"}
    deploy = workflow["jobs"]["deploy"]
    assert set(deploy["needs"]) == {"api", "web", "android"}
    assert "github.ref == 'refs/heads/main'" in deploy["if"]
    assert "github.event_name == 'push'" in deploy["if"]
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert "github.ref" in workflow["concurrency"]["group"]
    for name in deploy["needs"]:
        assert "secrets." not in json.dumps(workflow["jobs"][name])


@pytest.mark.parametrize("origin, backend", [("http://192.0.2.4", "emulator"), ("", "emulator"),
                                               ("https://career.example/", "https")])
def test_android_uses_https_or_an_installable_emulator_build(workflow, tmp_path, origin, backend):
    build = step(workflow["jobs"]["android"], "apk")
    args_file = tmp_path / "gradle-argv.json"
    output = tmp_path / "output"
    write_executable(tmp_path / "gradlew", f"import json,sys\nopen({str(args_file)!r}, 'w').write(json.dumps(sys.argv[1:]))\n")
    result = run_step(build["run"], tmp_path, APP_URL=origin, GITHUB_OUTPUT=str(output))
    assert result.returncode == 0, result.stderr
    args = json.loads(args_file.read_text())
    assert ":core:test" in args and ":app:assembleDebug" in args
    backend_args = [arg for arg in args if arg.startswith("-PcareerDebugBackend=")]
    assert backend_args == (["-PcareerDebugBackend=https://career.example"] if backend == "https" else [])
    assert output.read_text().strip() == f"backend={backend}"
    artifact = next(candidate for candidate in workflow["jobs"]["android"]["steps"]
                    if candidate.get("uses", "").startswith("actions/upload-artifact@"))
    assert artifact["with"]["path"].endswith("app-debug.apk")
    assert artifact["with"]["if-no-files-found"] == "error"


@pytest.fixture
def deployment_commands(tmp_path):
    binary = tmp_path / "bin"
    binary.mkdir()
    runner = tmp_path / "runner"
    runner.mkdir()
    docker_log = tmp_path / "docker.json"
    ssh_log = tmp_path / "ssh.jsonl"
    write_executable(binary / "docker", f'''
import json, sys
from pathlib import Path
Path({str(docker_log)!r}).write_text(json.dumps(sys.argv[1:]))
sys.stdout.buffer.write(b"test image archive")
''')
    write_executable(binary / "ssh", f'''
import json, os, stat, sys
from pathlib import Path

args = sys.argv[1:]
key = Path(args[args.index("-i") + 1])
hosts = Path(next(arg.split("=", 1)[1] for arg in args if arg.startswith("UserKnownHostsFile=")))
with Path({str(ssh_log)!r}).open("a") as log:
    log.write(json.dumps({{"args": args, "key_mode": stat.S_IMODE(key.stat().st_mode),
                           "known_hosts": hosts.read_text(), "stdin": sys.stdin.buffer.read().hex(),
                           "secret_in_env": "VPS_SSH_PRIVATE_KEY" in os.environ}}) + "\\n")
''')
    return runner, docker_log, ssh_log, {
        "RUNNER_TEMP": str(runner), "PATH": str(binary) + os.pathsep + os.environ["PATH"],
        "VPS_HOST": "192.0.2.4", "VPS_PORT": "2222", "VPS_USER": "career-deploy",
        "VPS_KNOWN_HOSTS": "[192.0.2.4]:2222 ssh-ed25519 test-record", "VPS_SSH_PRIVATE_KEY": "test-key-fixture",
        "GITHUB_SHA": SHA,
    }


def test_release_streams_both_images_over_pinned_ssh(workflow, tmp_path, deployment_commands):
    runner, docker_log, ssh_log, env = deployment_commands
    deploy = step(workflow["jobs"]["deploy"], "transfer")
    result = run_step(deploy["run"], tmp_path, **env)
    assert result.returncode == 0, result.stderr
    assert json.loads(docker_log.read_text()) == ["image", "save", f"career-api:{SHA}", f"career-web:{SHA}"]
    check, transfer = [json.loads(line) for line in ssh_log.read_text().splitlines()]
    assert check["args"][-2:] == ["192.0.2.4", "check"] and check["stdin"] == ""
    assert transfer["args"][-2:] == ["192.0.2.4", f"deploy {SHA}"]
    assert gzip.decompress(bytes.fromhex(transfer["stdin"])) == b"test image archive"
    for command in (check, transfer):
        assert "StrictHostKeyChecking=yes" in command["args"]
        assert command["key_mode"] == 0o600 and command["known_hosts"].strip() == env["VPS_KNOWN_HOSTS"]
        assert not command["secret_in_env"]
    assert list(runner.iterdir()) == []


@pytest.mark.parametrize("variable, value", [("GITHUB_SHA", "wrong"), ("VPS_PORT", "65536"),
                                              ("VPS_HOST", "-invalid"), ("VPS_KNOWN_HOSTS", "")])
def test_bad_release_configuration_stops_before_ssh(workflow, tmp_path, deployment_commands, variable, value):
    _, docker_log, ssh_log, env = deployment_commands
    result = run_step(step(workflow["jobs"]["deploy"], "transfer")["run"], tmp_path, **{**env, variable: value})
    assert result.returncode != 0
    assert not ssh_log.exists() and not docker_log.exists()


@pytest.mark.parametrize("live_version, success", [(SHA, True), ("a" * 40, False)])
def test_public_smoke_requires_the_deployed_sha(workflow, tmp_path, live_version, success):
    smoke = step(workflow["jobs"]["deploy"], "smoke")
    # Supply the just-deployed response to the shell step without contacting a host.
    write_executable(tmp_path / "curl", f"print({json.dumps({'status': 'ok', 'version': live_version})!r})\n")
    write_executable(tmp_path / "sleep", "pass\n")
    result = run_step(smoke["run"], tmp_path, APP_URL="http://192.0.2.4/", GITHUB_SHA=SHA,
                      PATH=str(tmp_path) + os.pathsep + os.environ["PATH"])
    assert (result.returncode == 0) is success
