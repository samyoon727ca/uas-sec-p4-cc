"""Check VE-10 evidence capture and the artifact summary without PX4."""

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from textwrap import dedent

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "ve10"
SUMMARY = ROOT / "tools" / "ve10_summary.py"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
COMMAND_LOG_TEST = "tests/sitl/test_command_log.py::test_proxied_commands_logged"


def run_summary(artifact, *args):
    # -S verifies the tool can run without any installed dependencies.
    return subprocess.run(
        [sys.executable, "-S", str(SUMMARY), str(artifact), *args],
        capture_output=True, text=True, timeout=10,
    )


def test_all_pass_summary():
    result = run_summary(FIXTURES / "all-pass")
    assert result.returncode == 0, result.stderr
    assert f"| Commit | `{COMMIT}` |" in result.stdout
    assert "| GitHub run ID | 12345 |" in result.stdout
    assert "px4_tag: v1.18.0-rc2" in result.stdout
    assert f"| `{COMMAND_LOG_TEST}` | passed | 0.770 |" in result.stdout
    assert "test_flood_is_rate_limited_and_forwarded_requests_answered` | passed" in result.stdout
    assert "Sent 200 frames in 4.000 s" in result.stdout
    assert "Forwarded 60 against a bound of 65.000" in result.stdout
    assert "within the bound" in result.stdout
    assert "Rate limited 140 frames" in result.stdout
    assert "PX4 answered 58 of 60 forwarded requests" in result.stdout
    assert "1 `forward` lines" in result.stdout
    assert "1 `drop` lines" in result.stdout
    assert "All forward lines have `ts` and `peer`? Yes" in result.stdout


def test_failed_test_summary_can_be_written_to_file(tmp_path):
    output = tmp_path / "summary.md"
    result = run_summary(FIXTURES / "failed-test" / "ve10", "--out", str(output))
    assert result.returncode == 1
    assert result.stderr == ""
    summary = output.read_text(encoding="utf-8")
    assert f"| `{COMMAND_LOG_TEST}` | failed |" in summary
    assert "All forward lines have `ts` and `peer`? No" in summary
    assert "Line 1 missing ts, peer" in summary


def test_missing_flood_file_fails():
    result = run_summary(FIXTURES / "missing-flood")
    assert result.returncode == 1
    assert "missing evidence files" in result.stderr
    assert "flood.json" in result.stderr


def test_skipped_test_fails(tmp_path):
    artifact = shutil.copytree(FIXTURES / "all-pass", tmp_path / "artifact")
    results = artifact / "ve10" / "sitl-results.jsonl"
    first, second = results.read_text(encoding="utf-8").splitlines()
    skipped = json.loads(first)
    skipped["outcome"] = "skipped"
    results.write_text(json.dumps(skipped) + "\n" + second + "\n", encoding="utf-8")

    result = run_summary(artifact)
    assert result.returncode == 1
    assert result.stderr == ""
    assert f"| `{COMMAND_LOG_TEST}` | skipped |" in result.stdout


def test_flood_above_bound_fails(tmp_path):
    artifact = shutil.copytree(FIXTURES / "all-pass", tmp_path / "artifact")
    flood_path = artifact / "ve10" / "flood.json"
    flood = json.loads(flood_path.read_text(encoding="utf-8"))
    flood["forwarded"] = 66
    flood_path.write_text(json.dumps(flood), encoding="utf-8")

    result = run_summary(artifact)
    assert result.returncode == 1
    assert "Forwarded 66 against a bound of 65.000" in result.stdout
    assert "EXCEEDS the bound" in result.stdout


def test_forward_line_without_peer_fails(tmp_path):
    artifact = shutil.copytree(FIXTURES / "all-pass", tmp_path / "artifact")
    log = artifact / "ve10" / "command-log.jsonl"
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    del entries[0]["peer"]
    log.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")

    result = run_summary(artifact)
    assert result.returncode == 1
    assert "Line 1 missing peer" in result.stdout


def run_sitl_case(tmp_path, source, *, capture=True, env_overrides=None, extra_args=()):
    sitl = tmp_path / "tests" / "sitl"
    sitl.mkdir(parents=True)
    shutil.copyfile(ROOT / "tests" / "sitl" / "conftest.py", sitl / "conftest.py")
    shutil.copyfile(ROOT / "policy.yaml", tmp_path / "policy.yaml")
    shutil.copyfile(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    (sitl / "test_case.py").write_text(dedent(source), encoding="utf-8")

    evidence = tmp_path / "results" / "ve10"
    env = {**os.environ, "GITHUB_SHA": COMMIT, "GITHUB_RUN_ID": "12345", "GITHUB_RUN_ATTEMPT": "2"}
    env.pop("GITHUB_EVENT_PATH", None)
    for key, value in (env_overrides or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    args = [sys.executable, "-m", "pytest", "-m", "sitl", "-q", "-p", "no:cacheprovider",
            *extra_args]
    if capture:
        env["CC_EVIDENCE_DIR"] = "results/ve10"
        args += ["--junitxml", "results/ve10/junit-sitl.xml"]
    else:
        env.pop("CC_EVIDENCE_DIR", None)
    result = subprocess.run(
        args, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30
    )
    return result, evidence


@pytest.mark.parametrize("capture", [True, False])
def test_sitl_results_cover_setup_call_and_teardown(tmp_path, capture):
    result, evidence = run_sitl_case(tmp_path, """
        import pytest

        pytestmark = pytest.mark.sitl

        @pytest.fixture
        def unavailable():
            pytest.skip("no heartbeat")

        @pytest.fixture
        def failed_setup():
            pytest.fail("setup failed")

        @pytest.fixture
        def failed_teardown():
            yield
            pytest.fail("teardown failed")

        def test_setup_skip(unavailable):
            pass

        def test_setup_failure(failed_setup):
            pass

        def test_teardown_failure(failed_teardown):
            pass

        def test_pass():
            pass
        """, capture=capture)
    assert result.returncode == 1, result.stdout + result.stderr
    if not capture:
        assert not evidence.exists()
        return

    results = (evidence / "sitl-results.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in results.splitlines()]
    assert len(rows) == 4
    assert {row["nodeid"].split("::")[-1]: row["outcome"] for row in rows} == {
        "test_setup_skip": "skipped",
        "test_setup_failure": "failed",
        "test_teardown_failure": "failed",
        "test_pass": "passed",
    }
    assert all(row["duration_s"] >= 0 for row in rows)
    assert (evidence / "junit-sitl.xml").is_file()
    assert (evidence / "policy.yaml").read_bytes() == (ROOT / "policy.yaml").read_bytes()

    run = json.loads((evidence / "run.json").read_text(encoding="utf-8"))
    assert run["commit"] == COMMIT
    assert run["github_run_id"] == "12345"
    assert run["github_run_attempt"] == "2"
    assert run["pymavlink_version"] == version("pymavlink")
    started, ended = (
        datetime.fromisoformat(run[key].replace("Z", "+00:00"))
        for key in ("started_at", "ended_at")
    )
    assert started.utcoffset() == ended.utcoffset() == timedelta(0)
    assert started <= ended


def test_sitl_evidence_captures_real_loopback_proxy(tmp_path):
    result, evidence = run_sitl_case(tmp_path, """
        import socket

        import pytest
        from pymavlink.dialects.v20 import common as mav2

        pytestmark = pytest.mark.sitl

        @pytest.fixture(scope="session")
        def direct():
            # The proxy fixture depends on PX4 being ready. A local UDP socket is the FC here.
            pass

        @pytest.fixture(scope="session")
        def fc():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(("127.0.0.1", 0))
                sock.settimeout(2)
                yield sock

        @pytest.fixture(scope="session")
        def fc_address(fc):
            return fc.getsockname()

        def test_forward_command(proxy, fc, evidence_dir):
            mav = mav2.MAVLink(None, srcSystem=255, srcComponent=190)
            command = mav2.MAVLink_command_long_message(
                1, 1, mav2.MAV_CMD_REQUEST_MESSAGE, 0,
                mav2.MAVLINK_MSG_ID_AUTOPILOT_VERSION, 0, 0, 0, 0, 0, 0,
            ).pack(mav)
            ftp = mav2.MAVLink_file_transfer_protocol_message(0, 1, 1, [0] * 251).pack(mav)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as gcs:
                gcs.sendto(ftp + command, proxy.listen_address)
                assert fc.recvfrom(65535)[0] == command
            assert not (evidence_dir / "command-log.jsonl").exists()
            assert not (evidence_dir / "proxy-stats.json").exists()
        """)
    assert result.returncode == 0, result.stdout + result.stderr

    lines = (evidence / "command-log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    command = json.loads(lines[0])
    assert command["action"] == "forward"
    assert command["peer"] == "cc-local"
    assert command["ts"].endswith("Z")
    assert command["msg"] == "COMMAND_LONG"
    assert command["command"]["name"] == "MAV_CMD_REQUEST_MESSAGE"
    stats = json.loads((evidence / "proxy-stats.json").read_text(encoding="utf-8"))
    drop_reason = "excluded message FILE_TRANSFER_PROTOCOL (SR-011)"
    assert stats["forwarded"] == {"COMMAND_LONG": 1}
    assert stats["dropped"] == {"FILE_TRANSFER_PROTOCOL": {drop_reason: 1}}
    assert stats["peer_forwarded"] == {"cc-local": 1}
    assert stats["peer_dropped"] == {"cc-local": {drop_reason: 1}}
    assert stats["local_peer"] == "cc-local"


def test_sitl_results_mark_unrun_tests(tmp_path):
    result, evidence = run_sitl_case(tmp_path, """
        import pytest

        pytestmark = pytest.mark.sitl

        def test_a_fails():
            assert False

        def test_b_never_runs():
            pass
        """, extra_args=("-x",))
    assert result.returncode == 1, result.stdout + result.stderr
    rows = [json.loads(line) for line in
            (evidence / "sitl-results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {row["nodeid"].split("::")[-1]: row["outcome"] for row in rows} == {
        "test_a_fails": "failed",
        "test_b_never_runs": "not_run",
    }


def test_run_commit_without_github_sha_or_git(tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"head": {"sha": "f" * 40}}}), encoding="utf-8")
    result, evidence = run_sitl_case(tmp_path, """
        import pytest

        pytestmark = pytest.mark.sitl

        def test_pass():
            pass
        """, env_overrides={
            "GITHUB_SHA": None,
            "GITHUB_EVENT_PATH": str(event),
            # No git on PATH, as in a container without it.
            "PATH": str(tmp_path / "no-bin"),
        })
    assert result.returncode == 0, result.stdout + result.stderr
    run = json.loads((evidence / "run.json").read_text(encoding="utf-8"))
    assert run["commit"] == "unknown"
    assert run["pr_head_commit"] == "f" * 40
