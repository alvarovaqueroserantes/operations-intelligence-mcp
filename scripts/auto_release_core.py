"""Check (default) or apply a tightly gated local pilot-core update.

This script is intended for the owner's logged-in Windows session. It never
deploys Cloudflare code, expands OAuth permissions or promotes evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "alvarovaqueroserantes/operations-intelligence-mcp"
ORIGIN = f"https://github.com/{REPO}.git"
IMAGE_PATTERN = re.compile(r"^operations-intelligence-core:([0-9a-f]{12})$")

sys.path.insert(0, str(ROOT / "src"))
from operations_brain.release_gate import Change, assess_release  # noqa: E402


def command(*args: str, check: bool = True) -> str:
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
    if check and result.returncode:
        raise RuntimeError(f"Command failed: {Path(args[0]).name} (exit {result.returncode})")
    return result.stdout.strip()


def git(*args: str, check: bool = True) -> str:
    return command("git", "-C", str(ROOT), *args, check=check)


def ancestor(older: str, newer: str) -> bool:
    result = subprocess.run(
        ("git", "-C", str(ROOT), "merge-base", "--is-ancestor", older, newer),
        cwd=ROOT, capture_output=True, check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError("Could not verify git ancestry.")
    return result.returncode == 0


def changes_since(live_sha: str, remote_sha: str) -> list[Change]:
    raw = subprocess.run(
        ("git", "-C", str(ROOT), "diff", "--name-status", "-z", "--no-renames", live_sha, remote_sha),
        cwd=ROOT, capture_output=True, check=False,
    )
    if raw.returncode:
        raise RuntimeError("Could not inspect changes since the running image.")
    fields = raw.stdout.decode("utf-8").split("\x00")
    if fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        raise RuntimeError("Git returned an unexpected change list.")
    return [Change(fields[index], fields[index + 1]) for index in range(0, len(fields), 2)]


@contextmanager
def update_lock():
    lock_path = ROOT / "work" / "auto-release.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def inspect() -> tuple[dict, str]:
    if git("remote", "get-url", "origin") != ORIGIN:
        raise RuntimeError("Origin is not the approved private repository.")
    branch = git("branch", "--show-current")
    clean = not git("status", "--porcelain=v1", "--untracked-files=all")
    git("fetch", "--no-tags", "origin", "main")
    local_sha = git("rev-parse", "HEAD")
    remote_sha = git("rev-parse", "refs/remotes/origin/main")
    image = command("docker", "inspect", "--type", "container", "--format", "{{.Config.Image}}", "operations-intelligence-core")
    match = IMAGE_PATTERN.fullmatch(image)
    if not match:
        raise RuntimeError("The running core has an unexpected image tag.")
    live_sha = git("rev-parse", f"{match.group(1)}^{{commit}}")
    ci_runs = json.loads(command(
        "gh", "run", "list", "-R", REPO, "-c", remote_sha,
        "-w", "ci.yml", "-e", "push", "-L", "10", "--json",
        "headSha,headBranch,event,status,conclusion,databaseId,attempt,workflowName",
    ))
    assessment = assess_release(
        local_sha=local_sha, remote_sha=remote_sha, live_sha=live_sha,
        branch=branch, clean=clean, local_is_ancestor=ancestor(local_sha, remote_sha),
        live_is_ancestor=ancestor(live_sha, remote_sha),
        changes=changes_since(live_sha, remote_sha), ci_runs=ci_runs,
    )
    return asdict(assessment), remote_sha


def report(result: dict, *, error: bool = False) -> None:
    """Leave a small local status record because Task Scheduler drops stdout."""

    record = {"checked_at": datetime.now(timezone.utc).isoformat(), **result}
    status_path = ROOT / "work" / "auto-release-status.json"
    status_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = status_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, status_path)
    print(json.dumps(record, sort_keys=True), file=sys.stderr if error else sys.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Fast-forward and release only when the gate is ready.")
    args = parser.parse_args()
    try:
        with update_lock():
            result, remote_sha = inspect()
            if not args.apply or result["status"] not in {"ready", "sync_only"}:
                report(result)
                return 0 if result["status"] in {"ready", "sync_only", "up_to_date"} else 2

            # A changing remote must not bypass the exact SHA/CI decision.
            git("fetch", "--no-tags", "origin", "main")
            if git("rev-parse", "refs/remotes/origin/main") != remote_sha:
                raise RuntimeError("Remote main changed during the release gate; retry later.")
            if git("status", "--porcelain=v1", "--untracked-files=all"):
                raise RuntimeError("Checkout became dirty during the release gate.")
            git("merge", "--ff-only", "refs/remotes/origin/main")
            if result["status"] == "ready":
                subprocess.run(
                    ("pwsh", "-NoProfile", "-File", str(ROOT / "scripts" / "release_local_core.ps1")),
                    cwd=ROOT, check=True,
                )
            result["applied"] = True
            report(result)
            return 0
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        report({"status": "error", "reason": str(exc)}, error=True)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
