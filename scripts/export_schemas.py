#!/usr/bin/env python3
"""Export JSON Schema files from Pydantic models in `eval_harness.schemas`."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eval_harness.schemas import BugManifest, RawCommentsFile, ScorecardResults  # noqa: E402

SCHEMAS_DIR = ROOT_DIR / "schemas"

EXPORTS = {
    "bug_manifest.schema.json": BugManifest,
    "raw_comments.schema.json": RawCommentsFile,
    "results.schema.json": ScorecardResults,
}


def export_all(output_dir: Path = SCHEMAS_DIR) -> list[Path]:
    """Generate JSON Schema artifacts for TypeScript mirroring and validation."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, model in EXPORTS.items():
        target = output_dir / filename
        schema = model.model_json_schema()
        target.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
        written.append(target)
    return written


def main() -> int:
    written = export_all()
    for path in written:
        print(f"Exported {path.relative_to(ROOT_DIR)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
