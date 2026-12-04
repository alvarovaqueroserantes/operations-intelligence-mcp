import unittest

from operations_brain.release_gate import Change, assess_release


LOCAL = "a" * 40
LIVE = "b" * 40
REMOTE = "c" * 40
SUCCESS = {
    "databaseId": 42, "headSha": REMOTE, "headBranch": "main",
    "event": "push", "workflowName": "test",
    "status": "completed", "conclusion": "success",
}


def gate(changes=(), runs=(SUCCESS,), **overrides):
    arguments = dict(
        local_sha=LOCAL, remote_sha=REMOTE, live_sha=LIVE,
        branch="main", clean=True, local_is_ancestor=True,
        live_is_ancestor=True, changes=changes, ci_runs=runs,
    )
    arguments.update(overrides)
    return assess_release(**arguments)


class ReleaseGateTests(unittest.TestCase):
    def test_approved_runtime_edit_is_ready(self):
        result = gate([Change("M", "src/operations_brain/compiler.py"), Change("M", "tests/test_compiler.py")])
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.ci_run_id, 42)
        self.assertEqual(result.runtime_files, ("src/operations_brain/compiler.py",))

    def test_docs_only_syncs_without_redeploying(self):
        self.assertEqual(gate([Change("M", "docs/release-and-refresh.md")]).status, "sync_only")

    def test_static_product_landing_syncs_without_redeploying_core(self):
        result = gate([Change("A", "site/index.html")])
        self.assertEqual(result.status, "sync_only")
        self.assertEqual(result.runtime_files, ())

    def test_auth_gateway_dependencies_release_script_and_unknown_module_require_manual_review(self):
        risky = (
            "cloudflare/gateway/src/index.ts", "src/operations_brain/mcp_server.py",
            "src/operations_brain/new_module.py", "uv.lock", "Dockerfile",
            ".github/workflows/ci.yml", "scripts/release_local_core.ps1",
        )
        for path in risky:
            with self.subTest(path=path):
                self.assertEqual(gate([Change("M", path)]).status, "manual_review")

    def test_deletion_and_path_escape_require_manual_review(self):
        self.assertEqual(gate([Change("D", "src/operations_brain/compiler.py")]).status, "manual_review")
        self.assertEqual(gate([Change("M", "docs/../src/operations_brain/compiler.py")]).status, "manual_review")

    def test_dirty_or_divergent_checkout_blocks(self):
        self.assertEqual(gate(clean=False).status, "blocked_checkout")
        self.assertEqual(gate(branch="feature").status, "blocked_checkout")
        self.assertEqual(gate(local_is_ancestor=False).status, "blocked_history")
        self.assertEqual(gate(live_is_ancestor=False).status, "blocked_history")

    def test_exact_sha_and_main_push_are_required(self):
        for change in ({"headSha": LOCAL}, {"headBranch": "feature"}, {"event": "pull_request"}, {"workflowName": "other"}):
            with self.subTest(change=change):
                self.assertEqual(gate(runs=({**SUCCESS, **change},)).status, "ci_pending")

    def test_pending_and_failed_ci_block(self):
        self.assertEqual(gate(runs=({**SUCCESS, "status": "in_progress"},)).status, "ci_pending")
        self.assertEqual(gate(runs=({**SUCCESS, "conclusion": "failure"},)).status, "ci_failed")

    def test_latest_matching_run_wins(self):
        failed = {**SUCCESS, "databaseId": 43, "conclusion": "failure"}
        self.assertEqual(gate(runs=(SUCCESS, failed)).status, "ci_failed")

    def test_running_image_matching_remote_needs_no_release(self):
        self.assertEqual(gate(live_sha=REMOTE).status, "up_to_date")


if __name__ == "__main__":
    unittest.main()
