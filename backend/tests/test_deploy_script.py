"""Runs the deploy/vps scripts against stubbed docker and curl commands."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOMAIN = "api.example.com"

# The fake host proxy serves whatever slot was last copied into $PROXY_CONF.
CURL_STUB = """#!/bin/sh
for arg in "$@"; do url="$arg"; done
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--dump-header" ]; then headers="$2"; fi
  shift
done
echo "$url" >> "$CALLS"
{
  echo "HTTP/2 200"
  echo "equitylens-version: $STUB_API_VERSION"
  case "$url" in
    https://*)
      awk -F'"' '/^add_header/ {print "x-equitylens-slot: " $2}' "$PROXY_CONF"
      ;;
  esac
} > "$headers"
"""


@pytest.fixture
def vps(tmp_path):
    """Builds a throwaway checkout whose docker, curl and sleep are stubs."""
    repo = tmp_path / "repo"
    (repo / "deploy").mkdir(parents=True)
    shutil.copytree(ROOT / "deploy" / "vps", repo / "deploy" / "vps")
    for leftover in ("active-slot", "previous-slot", "upstream.conf"):
        (repo / "deploy" / "vps" / "state" / leftover).unlink(missing_ok=True)
    (repo / "contracts").mkdir()
    shutil.copy(ROOT / "contracts" / "openapi.json", repo / "contracts")

    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in {
        "docker": '#!/bin/sh\necho "docker $*" >> "$CALLS"\n',
        "curl": CURL_STUB,
        "sleep": "#!/bin/sh\n",
    }.items():
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)

    proxy_conf = tmp_path / "proxy.conf"
    proxy_conf.write_text("")
    calls = tmp_path / "calls"
    calls.write_text("")
    version = subprocess.run(
        ["sed", "-n", 's/.*"x-api-version": "\\([^"]*\\)".*/\\1/p', "openapi.json"],
        cwd=repo / "contracts",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()[0]

    class Vps:
        state = repo / "deploy" / "vps" / "state"

        def configure(self, reload_cmd):
            (repo / "deploy" / "vps" / ".env").write_text(
                f"API_DOMAIN={DOMAIN}\n"
                "REVERSE_PROXY_MODE=external\n"
                "POSTGRES_DB=equitylens\n"
                "POSTGRES_USER=equitylens\n"
                f"EXTERNAL_RELOAD_CMD={reload_cmd}\n"
            )

        def deploy(self, *args):
            return self.run("deploy.sh", *args)

        def run(self, script, *args):
            return subprocess.run(
                ["sh", str(repo / "deploy" / "vps" / script), *args],
                env={
                    **os.environ,
                    "PATH": f"{stubs}:{os.environ['PATH']}",
                    "CALLS": str(calls),
                    "PROXY_CONF": str(proxy_conf),
                    "STUB_API_VERSION": version,
                    "BACKUP_DIR": str(tmp_path / "backups"),
                },
                capture_output=True,
                text=True,
                check=False,
            )

        def calls(self):
            return calls.read_text()

    host = Vps()
    host.configure(f"cp {host.state / 'upstream.conf'} {proxy_conf}")
    host.install_cmd = f"cp {host.state / 'upstream.conf'} {proxy_conf}"
    host.proxy_conf = proxy_conf
    return host


def test_external_mode_requires_a_reload_command(vps) -> None:
    vps.configure("")

    result = vps.deploy()

    assert result.returncode == 1
    assert "EXTERNAL_RELOAD_CMD is required" in result.stderr
    assert vps.calls() == ""


def test_external_switch_is_verified_through_the_public_domain(vps) -> None:
    result = vps.deploy()

    assert result.returncode == 0, result.stderr
    assert f"https://{DOMAIN}/api/v1/health/ready" in vps.calls()
    assert (vps.state / "active-slot").read_text().strip() == "blue"


def test_unchanged_host_proxy_fails_instead_of_reporting_success(vps) -> None:
    vps.configure("true")

    result = vps.deploy()

    assert result.returncode == 1
    assert "Public verification failed" in result.stderr
    assert not (vps.state / "active-slot").exists()


@pytest.mark.parametrize("failure", ["exit 1", "true"])
def test_failed_switch_restores_the_previous_slot(vps, failure) -> None:
    assert vps.deploy().returncode == 0
    # Installing green fails (or silently does nothing); installing blue works.
    vps.configure(
        f"if grep -q green {vps.state / 'upstream.conf'}; then {failure}; "
        f"else {vps.install_cmd}; fi"
    )

    result = vps.deploy()

    assert result.returncode == 1
    assert "rolling traffic back to blue" in result.stderr
    assert (vps.state / "active-slot").read_text().strip() == "blue"
    assert '"blue"' in vps.proxy_conf.read_text()
    assert "stop api-blue" not in vps.calls()


def test_rollback_returns_to_the_previous_slot(vps) -> None:
    assert vps.deploy().returncode == 0
    assert vps.deploy().returncode == 0
    assert (vps.state / "active-slot").read_text().strip() == "green"

    result = vps.deploy("--rollback")

    assert result.returncode == 0, result.stderr
    assert (vps.state / "active-slot").read_text().strip() == "blue"
    assert '"blue"' in vps.proxy_conf.read_text()


def test_backup_uploads_through_the_active_slot(vps) -> None:
    before_first_deploy = vps.run("backup-postgres.sh")
    assert before_first_deploy.returncode == 1
    assert "no active slot" in before_first_deploy.stderr

    assert vps.deploy().returncode == 0
    result = vps.run("backup-postgres.sh")

    assert result.returncode == 0, result.stderr
    assert "exec -T api-blue python -m app.maintenance.database_backup" in vps.calls()
