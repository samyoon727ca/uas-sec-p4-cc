"""Summarize an extracted sitl-results artifact as Markdown."""

import argparse
import json
import sys
from pathlib import Path

REQUIRED_EVIDENCE = (
    "run.json",
    "policy.yaml",
    "sitl-results.jsonl",
    "junit-sitl.xml",
    "flood.json",
    "command-log.jsonl",
    "proxy-stats.json",
)


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source]


def command_log_summary(entries: list[dict]) -> tuple[list[str], bool]:
    forwards = 0
    drops = 0
    missing = []
    for line, entry in enumerate(entries, start=1):
        if entry["action"] == "forward":
            forwards += 1
            fields = [field for field in ("ts", "peer") if not entry.get(field)]
            if fields:
                missing.append(f"- Line {line} missing {', '.join(fields)}")
        elif entry["action"] == "drop":
            drops += 1

    return [
        "## Command log",
        "",
        f"- {forwards} `forward` lines",
        f"- {drops} `drop` lines",
        f"- All forward lines have `ts` and `peer`? {'No' if missing else 'Yes'}",
        *missing,
    ], not missing


def summarize(artifact_dir: Path) -> tuple[str, bool]:
    artifact_dir = artifact_dir.resolve()
    evidence_dir = artifact_dir / "ve10"
    if not evidence_dir.is_dir():
        evidence_dir = artifact_dir
    build_info = artifact_dir / "px4-build-info.txt"
    if not build_info.is_file() and artifact_dir.name == "ve10":
        build_info = artifact_dir.parent / build_info.name
    required = [build_info, *(evidence_dir / name for name in REQUIRED_EVIDENCE)]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("missing evidence files: " + ", ".join(missing))

    run = json.loads((evidence_dir / "run.json").read_text(encoding="utf-8"))
    tests = read_jsonl(evidence_dir / "sitl-results.jsonl")
    flood = json.loads((evidence_dir / "flood.json").read_text(encoding="utf-8"))
    command_log = read_jsonl(evidence_dir / "command-log.jsonl")

    lines = [
        "# VE-10 SITL evidence",
        "",
        "## Run",
        "",
        "| Item | Value |",
        "| --- | --- |",
        f"| Commit | `{run['commit']}` |",
    ]
    if "pr_head_commit" in run:
        lines.append(f"| PR head commit | `{run['pr_head_commit']}` |")
    lines += [
        f"| GitHub run ID | {run.get('github_run_id', 'local run')} |",
    ]
    if "github_run_attempt" in run:
        lines.append(f"| GitHub run attempt | {run['github_run_attempt']} |")
    lines += [
        f"| Start (UTC) | {run['started_at']} |",
        f"| End (UTC) | {run['ended_at']} |",
        f"| pymavlink | {run['pymavlink_version']} |",
        "",
        "### PX4 build info",
        "",
        *(f"    {line}" for line in build_info.read_text(encoding="utf-8").splitlines()),
        "",
        "## SITL tests",
        "",
        "| Test | Outcome | Duration (s) |",
        "| --- | --- | ---: |",
    ]
    for test in tests:
        nodeid = test["nodeid"].replace("|", r"\|")
        lines.append(f"| `{nodeid}` | {test['outcome']} | {test['duration_s']:.3f} |")
    if not tests:
        lines += ["", "No SITL test outcomes were recorded."]
    log_lines, log_complete = command_log_summary(command_log)
    within_bound = flood["forwarded"] <= flood["bound"]
    lines += [
        "",
        "## Flood",
        "",
        f"- `{flood['message_type']}` from `{flood['peer']}`",
        f"- Policy status is `{flood['policy_status']}`",
        f"- Configured rate of {flood['rate']:g} messages/s with a burst of {flood['burst']}",
        f"- Sent {flood['frames_sent']} frames in {flood['duration_s']:.3f} s",
        f"- Forwarded {flood['forwarded']} against a bound of {flood['bound']:.3f} "
        f"(`rate * (duration + {flood['timing_allowance_s']:g} s) + burst`): "
        f"{'within' if within_bound else 'EXCEEDS'} the bound",
        f"- Rate limited {flood['rate_limited']} frames",
        f"- PX4 answered {flood['requests_answered']} of {flood['forwarded']} forwarded requests",
        "",
        *log_lines,
    ]
    passed = (
        bool(tests)
        and all(test["outcome"] == "passed" for test in tests)
        and within_bound
        and log_complete
    )
    return "\n".join(lines) + "\n", passed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_dir", type=Path, help="extracted sitl-results directory")
    parser.add_argument("--out", type=Path, help="write Markdown to this file")
    args = parser.parse_args()
    try:
        markdown, passed = summarize(args.artifact_dir)
        if args.out:
            args.out.write_text(markdown, encoding="utf-8")
        else:
            sys.stdout.write(markdown)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ve10_summary: {exc}", file=sys.stderr)
        return 1
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
