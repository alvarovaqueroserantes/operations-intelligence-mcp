import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.operations_brain.public_sources import PublicSourceService


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one named allowlisted public-source query.")
    parser.add_argument("source_id", choices=["gleif", "un_comtrade", "wits_wto", "wto_timeseries", "eurostat", "sec_edgar"])
    parser.add_argument("parameters_json", help="JSON object with source-specific parameters")
    args = parser.parse_args()
    result = PublicSourceService().query(args.source_id, json.loads(args.parameters_json))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
