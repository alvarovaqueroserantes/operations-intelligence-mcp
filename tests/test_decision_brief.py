import tempfile
import unittest
from pathlib import Path

from src.operations_brain.compiler import DecisionCompiler
from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.decision_brief import build_decision_brief
from src.operations_brain.reconciliation import EvidenceReconciler


class DecisionBriefTests(unittest.TestCase):
    def test_empty_question_result_is_explicitly_needs_evidence(self):
        brief = build_decision_brief("Should we source in Country B?")
        self.assertEqual(brief.status.value, "needs_evidence")
        self.assertTrue(brief.kill_criteria)
        self.assertTrue(brief.actions)

    def test_private_flow_boolean_blocking_flag_keeps_missing_data_gate(self):
        brief = build_decision_brief(
            "Which purchase order should I follow up?",
            plan={"missing_inputs": ["confirmed delivery date"], "blocking_missing_inputs": True},
            calculations=[{"method": "po_exception_triage", "candidate_count": 1}],
            data_boundary="tenant_private_only",
        )
        self.assertEqual(brief.status.value, "needs_evidence")
        self.assertIn("confirmed delivery date", brief.data_gaps)

    def test_official_claim_is_separated_from_a_corporate_claim(self):
        brief = build_decision_brief(
            "Compare options",
            claims=[
                {
                    "claim_id": "official-1", "entity_key": "country:vn", "field": "trade",
                    "value": 1, "source_id": "un_comtrade", "source_url": "https://example.org/official",
                    "source_type": "official_statistic", "observed_at": "2026-09-22T00:00:00+00:00",
                },
                {
                    "claim_id": "claim-1", "entity_key": "company:one", "field": "saving",
                    "value": "20%", "source_id": "company", "source_url": "https://example.org/company",
                    "source_type": "company_claim", "observed_at": "2026-09-22T00:00:00+00:00",
                },
            ],
        )
        self.assertEqual(len(brief.facts), 1)
        self.assertEqual(len(brief.corporate_claims), 1)
        self.assertEqual(brief.status.value, "human_review_required")

    def test_compiler_exposes_stable_decision_brief(self):
        with tempfile.TemporaryDirectory() as directory:
            result = DecisionCompiler(EvidenceStore(Path(directory) / "evidence.sqlite3")).compile(
                "Compare China and Country B landed cost"
            )
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertIn("what_would_have_to_be_true", result["decision_brief"])

    def test_only_current_conflicting_field_blocks_a_decision(self):
        base = {
            "entity_key": "supplier:one", "source_url": "https://example.org/public",
            "source_type": "official_registry", "review_status": "promoted",
            "observed_at": "2026-09-22T00:00:00+00:00", "confidence": 0.9,
        }
        claims = [
            {**base, "claim_id": "one", "field": "country", "value": "CN", "source_id": "registry-one"},
            {**base, "claim_id": "two", "field": "country", "value": "VN", "source_id": "registry-two"},
            {**base, "claim_id": "three", "field": "lei", "value": "TEST", "source_id": "registry-one"},
        ]
        brief = build_decision_brief(
            "Can this supplier be approved?", claims=claims,
            reconciliation=EvidenceReconciler().reconcile(claims),
        )
        self.assertEqual(brief.status.value, "needs_evidence")
        self.assertEqual(len(brief.conflicts), 1)
        self.assertEqual(brief.conflicts[0]["field"], "country")
        self.assertIn("supplier:one / country", " ".join(brief.data_gaps))
        self.assertEqual([claim.field for claim in brief.facts], ["lei"])
        self.assertEqual(len(brief.weak_signals), 2)
        self.assertTrue(all("conflict_needs_review" in claim.review_flags for claim in brief.weak_signals))
        self.assertTrue(any("contradictorias" in item for item in brief.kill_criteria))

    def test_compiler_refuses_unplanned_or_unbounded_research(self):
        with tempfile.TemporaryDirectory() as directory:
            compiler = DecisionCompiler(EvidenceStore(Path(directory) / "evidence.sqlite3"))
            with self.assertRaises(ValueError):
                compiler.compile(
                    "Compare China and Country B landed cost",
                    research_requests=[{"source_id": "sec_edgar", "parameters": {"cik": "1"}}],
                )


if __name__ == "__main__":
    unittest.main()
