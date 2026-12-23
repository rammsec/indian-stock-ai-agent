"""CLI to fetch read-only pre-open India + Global macro brief (NIFTY, BANKNIFTY, SENSEX, VIX, STI, US/Asia)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from trader.intelligence.global_macro_brief import fetch_global_macro_brief


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch read-only pre-open India + Global macro brief")
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "data" / "phase6" / "preopen_macro_brief.json",
    )
    args = parser.parse_args()
    brief = fetch_global_macro_brief(output_path=args.output)
    print(json.dumps(brief.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
