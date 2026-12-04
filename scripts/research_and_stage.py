"""Run one allowlisted public query and stage its graph candidates.

Example:
  python scripts/research_and_stage.py --source gleif --parameters '{"name":"Example Co"}'

This script never promotes evidence by default. Promotion needs a separate,
explicit reviewer note.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.public_graph import PublicEvidenceGraph
from src.operations_brain.research_pipeline import SOURCE_POLICY, PublicResearchPipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage evidence from one allowlisted public source")
    parser.add_argument("--source", required=True, choices=sorted(SOURCE_POLICY))
    parser.add_argument("--parameters", required=True, help="JSON object accepted by the source adapter")
    parser.add_argument("--db", default=str(ROOT / "work" / "global_evidence.sqlite3"))
    parser.add_argument("--graph", default=str(ROOT / "work" / "public_evidence_graph.json"))
    parser.add_argument("--promote", action="store_true", help="Promote staged candidates after recording a review note")
    parser.add_argument("--reviewer-note", default="", help="Required with --promote")
    args = parser.parse_args()
    try:
        parameters = json.loads(args.parameters)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"--parameters must be valid JSON: {exc}") from exc
    if not isinstance(parameters, dict):
        raise SystemExit("--parameters must decode to a JSON object")

    store = EvidenceStore(args.db)
    pipeline = PublicResearchPipeline(
        store,
        PublicEvidenceGraph(store.path, legacy_json_path=args.graph),
    )
    staged = pipeline.research_and_stage(args.source, parameters)
    result: dict[str, object] = {"staged": staged}
    if args.promote:
        result["promotion"] = pipeline.promote(staged["candidate_ids"], args.reviewer_note)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
