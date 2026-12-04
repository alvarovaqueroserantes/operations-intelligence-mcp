import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.operations_brain.evaluation import evaluate_cases, evaluate_operational_cases, evaluate_public_evidence_cases


cases = json.loads((ROOT / "eval" / "cases.json").read_text(encoding="utf-8"))
operational_cases = json.loads((ROOT / "eval" / "operational_cases.json").read_text(encoding="utf-8"))
public_evidence_cases = json.loads((ROOT / "eval" / "public_evidence_cases.json").read_text(encoding="utf-8"))
result = {
    "planner": evaluate_cases(cases),
    "operational": evaluate_operational_cases(operational_cases),
    "public_evidence": evaluate_public_evidence_cases(public_evidence_cases),
}
print(json.dumps(result, indent=2))
if any(item["passed"] != item["cases"] for item in result.values()):
    raise SystemExit(1)
