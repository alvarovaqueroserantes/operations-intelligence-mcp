import unittest
from datetime import datetime, timezone

from src.operations_brain.local_monitor import build_health_report


class LocalHealthReportTests(unittest.TestCase):
    def setUp(self):
        self.checked_at = datetime(2026, 9, 23, 7, 30, tzinfo=timezone.utc)

    def test_all_checks_pass_is_healthy(self):
        report = build_health_report(
            [{"name": "core", "status": "ok", "severity": "critical", "summary": "running"}],
            retention={"backup_count": 1}, runtime_storage={"total_bytes": 12}, checked_at=self.checked_at,
        )
        self.assertEqual(report["overall"], "healthy")
        self.assertEqual(report["checked_at"], "2026-09-23T07:30:00+00:00")
        self.assertEqual(report["scope"], "local_pilot_health_only_no_customer_content_read")

    def test_advisory_failure_degrades_without_claiming_outage(self):
        report = build_health_report(
            [{"name": "retention", "status": "failed", "severity": "warning", "summary": "review"}],
            retention={}, runtime_storage=None, checked_at=self.checked_at,
        )
        self.assertEqual(report["overall"], "degraded")

    def test_critical_failure_marks_service_unavailable(self):
        report = build_health_report(
            [{"name": "core", "status": "failed", "severity": "critical", "summary": "down"}],
            retention={}, runtime_storage=None, checked_at=self.checked_at,
        )
        self.assertEqual(report["overall"], "unavailable")

    def test_naive_timestamp_is_normalized_as_utc(self):
        report = build_health_report(
            [], retention={}, runtime_storage=None, checked_at=datetime(2026, 9, 23, 7, 30),
        )
        self.assertEqual(report["checked_at"], "2026-09-23T07:30:00+00:00")


if __name__ == "__main__":
    unittest.main()
