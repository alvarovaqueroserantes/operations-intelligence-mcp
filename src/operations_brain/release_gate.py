"""Fail-closed policy for the computer-hosted pilot's automatic core release.

This module evaluates metadata only. It never pulls code, touches Docker, or
interprets source contents. The local updater executes a release only after
this policy, the exact-commit CI check, and a second remote-ref check pass.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


# Deliberately narrow: changes to identity, MCP exposure, persistence, source
# adapters, release scripts, dependencies, CI or the Cloudflare Worker need a
# controlled manual release. New runtime files are not automatically trusted.
AUTO_RELEASE_RUNTIME_FILES = frozenset({
    "src/operations_brain/compiler.py",
    "src/operations_brain/daily_brief.py",
    "src/operations_brain/decision_brief.py",
    "src/operations_brain/decision_kernels.py",
    "src/operations_brain/engine.py",
    "src/operations_brain/operations_kernels.py",
    "src/operations_brain/planner.py",
    "src/operations_brain/reconciliation.py",
    "src/operations_brain/research_planning.py",
    "src/operations_brain/shipment_triage.py",
    "src/operations_brain/workbench.py",
})
NON_RUNTIME_PREFIXES = ("docs/", "tests/", "eval/")
NON_RUNTIME_FILES = frozenset({"README.md", "site/index.html"})


@dataclass(frozen=True)
class Change:
    status: str
    path: str


@dataclass(frozen=True)
class ReleaseGate:
    status: str
    reason: str
    runtime_files: tuple[str, ...] = ()
    manual_files: tuple[str, ...] = ()
    ci_run_id: int | None = None

    @property
    def may_apply(self) -> bool:
        return self.status in {"ready", "sync_only"}


def assess_release(
    *,
    local_sha: str,
    remote_sha: str,
    live_sha: str,
    branch: str,
    clean: bool,
    local_is_ancestor: bool,
    live_is_ancestor: bool,
    changes: Iterable[Change],
    ci_runs: Iterable[dict[str, Any]],
) -> ReleaseGate:
    """Require an exact green main/push run and a bounded, reviewable diff."""

    if branch != "main" or not clean:
        return ReleaseGate("blocked_checkout", "Local main must be clean and checked out.")
    if not local_is_ancestor or not live_is_ancestor:
        return ReleaseGate("blocked_history", "Local and live commits must precede remote main.")
    if not all(_is_sha(value) for value in (local_sha, remote_sha, live_sha)):
        return ReleaseGate("blocked_history", "A commit identifier is invalid.")

    relevant = [
        run for run in ci_runs
        if run.get("headSha") == remote_sha
        and run.get("headBranch") == "main"
        and run.get("event") == "push"
        and run.get("workflowName") == "test"
    ]
    if not relevant:
        return ReleaseGate("ci_pending", "No exact-commit main/push CI run is available.")
    latest = max(relevant, key=lambda run: (int(run.get("databaseId") or 0), int(run.get("attempt") or 0)))
    run_id = int(latest["databaseId"])
    if latest.get("status") != "completed":
        return ReleaseGate("ci_pending", "The exact-commit CI run has not completed.", ci_run_id=run_id)
    if latest.get("conclusion") != "success":
        return ReleaseGate("ci_failed", "The exact-commit CI run did not succeed.", ci_run_id=run_id)

    if live_sha == remote_sha:
        return ReleaseGate("up_to_date", "The running core matches remote main.", ci_run_id=run_id)

    runtime: set[str] = set()
    manual: set[str] = set()
    for change in changes:
        path = change.path.replace("\\", "/")
        if change.status not in {"M", "A"} or path.startswith("/") or ".." in path.split("/"):
            manual.add(path)
        elif path in AUTO_RELEASE_RUNTIME_FILES and change.status == "M":
            runtime.add(path)
        elif path in NON_RUNTIME_FILES or path.startswith(NON_RUNTIME_PREFIXES):
            continue
        else:
            manual.add(path)

    if manual:
        return ReleaseGate(
            "manual_review", "Security-sensitive or unclassified files changed.",
            tuple(sorted(runtime)), tuple(sorted(manual)), run_id,
        )
    if not runtime:
        return ReleaseGate("sync_only", "Only documentation, tests or evaluations changed.", ci_run_id=run_id)
    return ReleaseGate("ready", "Exact-commit CI passed and only approved core files changed.",
                       tuple(sorted(runtime)), ci_run_id=run_id)


def _is_sha(value: str) -> bool:
    return len(value) == 40 and all(char in "0123456789abcdef" for char in value)
