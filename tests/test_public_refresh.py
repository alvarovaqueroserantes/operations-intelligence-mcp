import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.public_graph import PublicEvidenceGraph
from src.operations_brain.public_refresh import due_status, load_refresh_plan, run_refresh
from src.operations_brain.research_pipeline import PublicResearchPipeline


PLAN = Path(__file__).resolve().parents[1] / "data" / "public_refresh_plan.json"


class FakeGLEIF:
    calls = 0
    fail = False

    def query(self, source_id, parameters):
        self.calls += 1
        if self.fail:
            raise RuntimeError("synthetic source failure")
        return {
            "source_id": source_id,
            "url": "https://api.gleif.org/api/v1/lei-records?synthetic=true",
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "records": [{
                "lei": "529900EXAMPLE00000001",
                "legal_name": parameters["name"],
                "legal_address": {"country": parameters["country"]},
                "status": "ISSUED",
            }],
            "metadata": {"record_count": 1},
        }


class PublicRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.store = EvidenceStore(root / "evidence.sqlite3")
        self.graph = PublicEvidenceGraph(self.store.path)
        self.source = FakeGLEIF()
        self.pipeline = PublicResearchPipeline(self.store, self.graph, self.source)
        self.queries = load_refresh_plan(PLAN)

    def tearDown(self):
        self.temp.cleanup()

    def test_plan_rejects_unknown_sources_urls_and_duplicate_queries(self):
        original = json.loads(PLAN.read_text(encoding="utf-8"))
        self.assertEqual(self.queries[0].source_id, "gleif")
        bad_cases = []
        case = json.loads(json.dumps(original))
        case["queries"][0]["source_id"] = "un_comtrade"
        bad_cases.append(case)
        case = json.loads(json.dumps(original))
        case["queries"][0]["url"] = "https://attacker.invalid"
        bad_cases.append(case)
        case = json.loads(json.dumps(original))
        case["queries"][0]["parameters"]["url"] = "https://attacker.invalid"
        bad_cases.append(case)
        case = json.loads(json.dumps(original))
        case["queries"][0]["parameters"]["limit"] = 1000
        bad_cases.append(case)
        case = json.loads(json.dumps(original))
        case["queries"].append({**case["queries"][0], "query_id": "another_id"})
        bad_cases.append(case)
        for payload in bad_cases:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                path = Path(self.temp.name) / "bad-plan.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                load_refresh_plan(path)

    def test_dry_run_is_network_free_and_apply_never_promotes(self):
        dry = run_refresh(self.queries, self.store, self.pipeline)
        self.assertEqual(dry["results"][0]["status"], "due_dry_run")
        self.assertEqual(self.source.calls, 0)
        self.assertEqual(self.store.health()["research_runs"], 0)

        applied = run_refresh(self.queries, self.store, self.pipeline, apply=True)
        self.assertEqual(applied["results"][0]["status"], "staged_for_review")
        self.assertEqual(applied["queries_executed"], 1)
        self.assertEqual(self.source.calls, 1)
        self.assertEqual(self.graph.health()["revision"], 0)
        self.assertEqual(self.store.health()["staged_evidence"].get("staged"), 1)

        second = run_refresh(self.queries, self.store, self.pipeline, apply=True)
        self.assertEqual(second["results"][0]["status"], "fresh")
        self.assertEqual(self.source.calls, 1)

    def test_failed_source_has_backoff_and_preserves_empty_graph(self):
        self.source.fail = True
        first = run_refresh(self.queries, self.store, self.pipeline, apply=True)
        self.assertEqual(first["results"][0]["status"], "failed")
        self.assertEqual(first["results"][0]["error"], "RuntimeError")
        self.assertEqual(self.graph.health()["revision"], 0)
        second = run_refresh(self.queries, self.store, self.pipeline, apply=True)
        self.assertEqual(second["results"][0]["status"], "backoff")
        self.assertEqual(self.source.calls, 1)

    def test_exact_query_due_date_and_leases(self):
        now = datetime.now(timezone.utc)
        query = self.queries[0]
        self.store.record_research_run(
            "old-success", query.source_id, query.parameters, status="staged",
            retrieved_at=(now - timedelta(days=31)).isoformat(), record_count=1,
        )
        self.assertEqual(due_status(self.store, query, now)[0], "due")
        unrelated = {**query.parameters, "name": "Another Public Company"}
        self.store.record_research_run(
            "other-success", query.source_id, unrelated, status="staged",
            retrieved_at=now.isoformat(), record_count=1,
        )
        self.assertEqual(due_status(self.store, query, now)[0], "due")
        self.assertTrue(self.store.try_acquire_refresh_lease(query.query_key, "first", now=now))
        self.assertFalse(self.store.try_acquire_refresh_lease(query.query_key, "second", now=now))
        self.store.release_refresh_lease(query.query_key, "second")
        self.assertFalse(self.store.try_acquire_refresh_lease(query.query_key, "second", now=now))
        self.store.release_refresh_lease(query.query_key, "first")
        self.assertTrue(self.store.try_acquire_refresh_lease(query.query_key, "second", now=now))

    def test_failed_partial_stage_is_not_in_review_queue(self):
        original = self.store.stage_candidate
        calls = 0

        def fail_second(candidate, *, freshness_hours):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("synthetic staging failure")
            return original(candidate, freshness_hours=freshness_hours)

        class TwoRecords(FakeGLEIF):
            def query(self, source_id, parameters):
                payload = super().query(source_id, parameters)
                payload["records"].append({
                    "lei": "529900EXAMPLE00000002", "legal_name": "Second Public Entity", "status": "ISSUED"
                })
                return payload

        self.store.stage_candidate = fail_second
        pipeline = PublicResearchPipeline(self.store, self.graph, TwoRecords())
        with self.assertRaises(RuntimeError):
            pipeline.research_and_stage(self.queries[0].source_id, self.queries[0].parameters)
        self.assertEqual(self.store.staged_candidates(), [])
        self.assertEqual(len(self.store.staged_candidates("rejected")), 1)
        self.assertEqual(self.graph.health()["revision"], 0)

    def test_interrupted_running_stage_cannot_be_reviewed_or_promoted(self):
        query = self.queries[0]
        self.store.record_research_run("interrupted", query.source_id, query.parameters, status="running")
        candidate_id = "candidate:interrupted"
        self.store.stage_candidate({
            "candidate_id": candidate_id,
            "run_id": "interrupted",
            "entity_key": "lei:529900EXAMPLE00000001",
            "source_id": "gleif",
            "source_url": "https://api.gleif.org/api/v1/lei-records",
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "fingerprint": "interrupted-example",
        }, freshness_hours=720)
        self.assertEqual(self.store.staged_candidates(), [])
        with self.assertRaises(KeyError):
            self.store.staged_by_ids([candidate_id])
        self.assertEqual(self.graph.health()["revision"], 0)


if __name__ == "__main__":
    unittest.main()
