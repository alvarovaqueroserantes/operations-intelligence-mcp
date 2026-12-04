import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.operations_brain.evidence_store import EvidenceStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the global evidence store with synthetic demo claims.")
    parser.add_argument("--db", default="work/global_evidence.sqlite3")
    parser.add_argument("--graph", default="data/demo_graph.json")
    args = parser.parse_args()
    graph = json.loads((ROOT / args.graph).read_text(encoding="utf-8")) if not Path(args.graph).is_absolute() else json.loads(Path(args.graph).read_text(encoding="utf-8"))
    evidence = {item["evidence_id"]: item for item in graph.get("evidence", [])}
    store = EvidenceStore(args.db)
    inserted = 0
    for node in graph.get("nodes", []):
        evidence_ids = node.get("evidence_ids", [])
        source = evidence.get(evidence_ids[0]) if evidence_ids else None
        if not source:
            continue
        for field, value in node.get("attributes", {}).items():
            store.add_claim({
                "claim_id": f"demo:{node['node_id']}:{field}",
                "entity_key": f"{node['node_type']}:{node['node_id']}",
                "field": field,
                "value": value,
                "source_id": source["evidence_id"],
                "source_url": source["source_url"],
                "source_type": source["source_type"],
                "confidence": source.get("confidence", 0.5),
                "observed_at": source["retrieved_at"],
            })
            inserted += 1
    print(json.dumps({"claims_inserted": inserted, "health": store.health()}, indent=2))


if __name__ == "__main__":
    main()
