"""Выгрузить записи индекса в workspace/index_export.jsonl."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp_elastic.server import export_index  # noqa: E402


def main() -> None:
    destination = ROOT / "workspace" / "index_export.jsonl"
    records = export_index()
    lines = [json.dumps(record, ensure_ascii=False) for record in records]
    destination.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"{len(records)} записей → {destination}")


if __name__ == "__main__":
    main()
