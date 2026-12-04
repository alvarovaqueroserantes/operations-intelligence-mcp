import json
import unittest
from pathlib import Path
from unittest.mock import patch

from src.operations_brain.evaluation import evaluate_operational_cases, evaluate_public_evidence_cases


class OperationalEvaluationTests(unittest.TestCase):
    def test_curated_synthetic_cases_pass(self):
        path = Path(__file__).resolve().parents[1] / "eval" / "operational_cases.json"
        cases = json.loads(path.read_text(encoding="utf-8"))
        result = evaluate_operational_cases(cases)
        self.assertGreaterEqual(result["cases"], 10)
        self.assertEqual(result["passed"], result["cases"], result["results"])

    def test_case_without_assertion_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no assertion"):
            evaluate_operational_cases([{"case_id": "empty", "operation": "landed_cost", "inputs": {"scenario": {"purchase": 1}}}])

    def test_wrong_answer_fails_without_exposing_payload(self):
        result = evaluate_operational_cases([{
            "case_id": "wrong-total",
            "operation": "landed_cost",
            "inputs": {"scenario": {"purchase": 10}},
            "expected_fields": {"total": 999},
        }])
        self.assertEqual(result["passed"], 0)
        self.assertEqual(result["results"][0]["mismatched_fields"], ["total"])

    def test_curated_public_evidence_cases_pass(self):
        path = Path(__file__).resolve().parents[1] / "eval" / "public_evidence_cases.json"
        cases = json.loads(path.read_text(encoding="utf-8"))
        with patch("src.operations_brain.public_sources.PublicSourceService.query", side_effect=AssertionError("Network access in offline evaluation")):
            result = evaluate_public_evidence_cases(cases)
        self.assertGreaterEqual(result["cases"], 3)
        self.assertEqual(result["passed"], result["cases"], result["results"])

    def test_public_evidence_case_without_assertion_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no assertion"):
            evaluate_public_evidence_cases([{"case_id": "empty", "question": "Find a supplier"}])


if __name__ == "__main__":
    unittest.main()
