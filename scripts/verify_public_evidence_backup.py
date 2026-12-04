"""Run a no-network, isolated restore check against one release backup."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.operations_brain.backup_verification import verify_public_evidence_backup


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify hashes and exercise an isolated restore of a public-evidence backup"
    )
    parser.add_argument("backup_dir", type=Path, help="One release-backups subdirectory containing manifest.json")
    args = parser.parse_args()
    try:
        result = verify_public_evidence_backup(args.backup_dir)
    except (OSError, ValueError, sqlite3.DatabaseError) as error:
        print(json.dumps({"status": "failed", "reason": str(error)}, sort_keys=True))
        raise SystemExit(1) from error
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
