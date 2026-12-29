"""Build, read, and atomically persist grading sheets linking raw comments to ground truth."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from eval_harness.schemas import (
    BugManifest,
    CommentType,
    GradingRow,
    Label,
    ManifestEntry,
    RawComment,
    RawCommentsFile,
)

GRADING_CSV_COLUMNS: tuple[str, ...] = (
    "row_id",
    "pr_number",
    "reviewer_name",
    "comment_id",
    "comment_type",
    "file_path",
    "line",
    "target_file",
    "target_line_start",
    "target_line_end",
    "line_proximity_ok",
    "bug_class",
    "is_control",
    "root_cause",
    "required_fix_concept",
    "comment_body",
    "comment_url",
    "judge_label",
    "judge_rationale",
    "human_label",
    "human_notes",
    "dedup_group",
)

LINE_PROXIMITY_TOLERANCE = 5


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with trailing `Z`."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def atomic_write_text(
    path: Path,
    content: str,
    *,
    encoding: str = "utf-8",
    mode: int | None = None,
) -> None:
    """Write text atomically via a temporary file in the target directory and `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    """Serialize JSON cleanly and write atomically."""
    atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def load_manifest(path: Path) -> BugManifest:
    """Load and validate `manifests/bugs.yaml` (or JSON equivalent)."""
    raw_text = path.read_text(encoding="utf-8")
    data = (
        json.loads(raw_text) if path.suffix.lower() == ".json" else yaml.safe_load(raw_text)
    )
    return BugManifest.model_validate(data)


def load_raw_comments(path: Path) -> RawCommentsFile:
    """Load and validate `data/raw_comments.json`."""
    return RawCommentsFile.model_validate_json(path.read_text(encoding="utf-8"))


def save_raw_comments(path: Path, raw_comments: RawCommentsFile) -> None:
    """Atomically write validated `RawCommentsFile` JSON."""
    atomic_write_text(path, raw_comments.model_dump_json(indent=2) + "\n")


def _normalize_path(path_value: str | None) -> str:
    if not path_value:
        return ""
    cleaned = path_value.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _paths_match(comment_path: str | None, target_path: str | None) -> bool:
    c_norm = _normalize_path(comment_path)
    t_norm = _normalize_path(target_path)
    if not c_norm or not t_norm:
        return False
    return c_norm == t_norm or c_norm.endswith(f"/{t_norm}") or t_norm.endswith(f"/{c_norm}")


def _mentions_identifier(text: str, identifier: str | None) -> bool:
    if not text or not identifier:
        return False
    candidate = identifier.strip()
    if not candidate:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(candidate)}(?![A-Za-z0-9_])", re.IGNORECASE)
    return bool(pattern.search(text))


def _summary_mentions_target(body: str, entry: ManifestEntry) -> bool:
    if not body:
        return False
    target_norm = _normalize_path(entry.target_file)
    if target_norm:
        if target_norm.lower() in body.lower():
            return True
        basename = PurePosixPath(target_norm).name
        if (
            basename
            and basename not in {"__init__.py", "main.py", "utils.py"}
            and _mentions_identifier(body, basename)
        ):
            return True
    return bool(entry.target_function and _mentions_identifier(body, entry.target_function))


def compute_line_proximity_ok(
    comment: RawComment,
    entry: ManifestEntry,
    *,
    tolerance: int = LINE_PROXIMITY_TOLERANCE,
) -> bool:
    """Return True if comment falls within ±tolerance lines of target or names target in summary."""
    if entry.is_control or entry.line_range is None:
        return False

    start, end = entry.line_range
    low = start - tolerance
    high = end + tolerance

    if comment.comment_type is CommentType.INLINE and comment.line is not None:
        if not _paths_match(comment.file_path, entry.target_file):
            return False
        c_end = comment.line
        c_start = comment.start_line if comment.start_line is not None else c_end
        if c_start > c_end:
            c_start, c_end = c_end, c_start
        return c_end >= low and c_start <= high

    if comment.comment_type in (CommentType.SUMMARY, CommentType.REVIEW) or comment.line is None:
        return _summary_mentions_target(comment.body, entry)

    return False


def make_row_id(pr_number: int, reviewer_name: str, comment_id: str) -> str:
    """Build deterministic unique row ID for a grading row."""
    return f"pr{pr_number}:{reviewer_name}:{comment_id}"


def make_dedup_group(pr_number: int, reviewer_name: str) -> str:
    """Build deterministic deduplication key `(PR, reviewer)`."""
    return f"pr{pr_number}:{reviewer_name}"


def _coerce_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _coerce_optional_int(value: Any) -> int | None:
    text = _coerce_optional_str(value)
    if text is None:
        return None
    return int(text)


def _coerce_optional_label(value: Any) -> Label | None:
    text = _coerce_optional_str(value)
    if text is None:
        return None
    return Label(text.upper())


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n", ""}:
        return False
    raise ValueError(f"Cannot coerce {value!r} to bool")


def grading_row_from_csv_dict(raw: dict[str, Any]) -> GradingRow:
    """Convert a CSV row dict into a strict `GradingRow`, coercing blank cells to `None`."""
    return GradingRow(
        row_id=str(raw["row_id"]).strip(),
        pr_number=int(str(raw["pr_number"]).strip()),
        reviewer_name=str(raw["reviewer_name"]).strip(),
        comment_id=str(raw["comment_id"]).strip(),
        comment_type=CommentType(str(raw["comment_type"]).strip().lower()),
        file_path=_coerce_optional_str(raw.get("file_path")),
        line=_coerce_optional_int(raw.get("line")),
        target_file=_coerce_optional_str(raw.get("target_file")),
        target_line_start=_coerce_optional_int(raw.get("target_line_start")),
        target_line_end=_coerce_optional_int(raw.get("target_line_end")),
        line_proximity_ok=_coerce_bool(raw.get("line_proximity_ok")),
        bug_class=str(raw["bug_class"]).strip().lower(),
        is_control=_coerce_bool(raw.get("is_control")),
        root_cause=str(raw.get("root_cause") or ""),
        required_fix_concept=str(raw.get("required_fix_concept") or ""),
        comment_body=str(raw.get("comment_body") or ""),
        comment_url=_coerce_optional_str(raw.get("comment_url")),
        judge_label=_coerce_optional_label(raw.get("judge_label")),
        judge_rationale=_coerce_optional_str(raw.get("judge_rationale")),
        human_label=_coerce_optional_label(raw.get("human_label")),
        human_notes=_coerce_optional_str(raw.get("human_notes")),
        dedup_group=str(raw["dedup_group"]).strip(),
    )


def grading_row_to_csv_dict(row: GradingRow) -> dict[str, str]:
    """Serialize a `GradingRow` to CSV-safe string fields."""
    return {
        "row_id": row.row_id,
        "pr_number": str(row.pr_number),
        "reviewer_name": row.reviewer_name,
        "comment_id": row.comment_id,
        "comment_type": row.comment_type.value,
        "file_path": row.file_path or "",
        "line": "" if row.line is None else str(row.line),
        "target_file": row.target_file or "",
        "target_line_start": "" if row.target_line_start is None else str(row.target_line_start),
        "target_line_end": "" if row.target_line_end is None else str(row.target_line_end),
        "line_proximity_ok": "true" if row.line_proximity_ok else "false",
        "bug_class": row.bug_class.value,
        "is_control": "true" if row.is_control else "false",
        "root_cause": row.root_cause,
        "required_fix_concept": row.required_fix_concept,
        "comment_body": row.comment_body,
        "comment_url": row.comment_url or "",
        "judge_label": "" if row.judge_label is None else row.judge_label.value,
        "judge_rationale": row.judge_rationale or "",
        "human_label": "" if row.human_label is None else row.human_label.value,
        "human_notes": row.human_notes or "",
        "dedup_group": row.dedup_group,
    }


def read_grading_sheet_csv(path: Path) -> list[GradingRow]:
    """Read and validate a grading sheet CSV, coercing blank/whitespace cells to `None`."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        rows: list[GradingRow] = []
        for raw in reader:
            if not raw or not any(str(v or "").strip() for v in raw.values()):
                continue
            rows.append(grading_row_from_csv_dict(raw))
    return rows


def write_grading_sheet_csv(path: Path, rows: list[GradingRow]) -> None:
    """Atomically write grading rows to CSV."""
    import io

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(GRADING_CSV_COLUMNS), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(grading_row_to_csv_dict(row))
    atomic_write_text(path, buf.getvalue())


def read_grading_sheet_json(path: Path) -> list[GradingRow]:
    """Read and validate a grading sheet JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "rows" in data:
        items = data["rows"]
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError(f"Unsupported grading JSON format in {path}")
    rows: list[GradingRow] = []
    for item in items:
        if isinstance(item, dict):
            normalized = dict(item)
            for opt_key in ("judge_label", "human_label", "judge_rationale", "human_notes"):
                if (
                    opt_key in normalized
                    and isinstance(normalized[opt_key], str)
                    and not normalized[opt_key].strip()
                ):
                    normalized[opt_key] = None
            rows.append(GradingRow.model_validate(normalized))
    return rows


def write_grading_sheet_json(path: Path, rows: list[GradingRow]) -> None:
    """Atomically write grading rows to JSON."""
    payload = {
        "schema_version": "1.0",
        "updated_at": utc_now_iso(),
        "total_rows": len(rows),
        "rows": [row.model_dump(mode="json") for row in rows],
    }
    atomic_write_json(path, payload)


def load_grading_sheet(path: Path) -> list[GradingRow]:
    """Load grading sheet from either CSV or JSON based on file suffix."""
    if path.suffix.lower() == ".json":
        return read_grading_sheet_json(path)
    return read_grading_sheet_csv(path)


def _index_existing_rows(rows: list[GradingRow]) -> dict[tuple[int, str, str], GradingRow]:
    indexed: dict[tuple[int, str, str], GradingRow] = {}
    for row in rows:
        indexed[(row.pr_number, row.reviewer_name, row.comment_id)] = row
    return indexed


def build_grading_rows(
    manifest: BugManifest,
    raw_comments: RawCommentsFile,
    *,
    existing_rows: list[GradingRow] | None = None,
) -> list[GradingRow]:
    """Join raw comments with manifest entries while preserving existing judge/human labels."""
    existing_by_key = _index_existing_rows(existing_rows or [])
    built: list[GradingRow] = []
    seen_keys: set[tuple[int, str, str]] = set()

    for comment in sorted(
        raw_comments.comments,
        key=lambda c: (c.pr_number, c.reviewer_name, c.comment_id),
    ):
        entry = manifest.by_pr_number(comment.pr_number)
        if entry is None:
            continue

        key = (comment.pr_number, comment.reviewer_name, comment.comment_id)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        prev = existing_by_key.get(key)
        target_start = entry.line_range[0] if entry.line_range else None
        target_end = entry.line_range[1] if entry.line_range else None

        row = GradingRow(
            row_id=prev.row_id if prev else make_row_id(*key),
            pr_number=comment.pr_number,
            reviewer_name=comment.reviewer_name,
            comment_id=comment.comment_id,
            comment_type=comment.comment_type,
            file_path=comment.file_path,
            line=comment.line,
            target_file=entry.target_file,
            target_line_start=target_start,
            target_line_end=target_end,
            line_proximity_ok=compute_line_proximity_ok(comment, entry),
            bug_class=entry.bug_class,
            is_control=entry.is_control,
            root_cause=entry.root_cause,
            required_fix_concept=entry.required_fix_concept,
            comment_body=comment.body,
            comment_url=comment.url,
            judge_label=prev.judge_label if prev else None,
            judge_rationale=prev.judge_rationale if prev else None,
            human_label=prev.human_label if prev else None,
            human_notes=prev.human_notes if prev else None,
            dedup_group=make_dedup_group(comment.pr_number, comment.reviewer_name),
        )
        built.append(row)

    return built


def _load_existing_for_merge(csv_path: Path, json_path: Path | None) -> list[GradingRow]:
    existing: list[GradingRow] = []
    if csv_path.is_file():
        existing = read_grading_sheet_csv(csv_path)
    elif json_path is not None and json_path.is_file():
        existing = read_grading_sheet_json(json_path)
    return existing


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Build data/grading_sheet.csv and data/grading_sheet.json from manifest + comments."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("manifests/bugs.yaml"),
        help="Path to ground-truth bug manifest YAML/JSON.",
    )
    parser.add_argument(
        "--comments",
        type=Path,
        default=Path("data/raw_comments.json"),
        help="Path to normalized raw_comments.json.",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=Path("data/grading_sheet.csv"),
        help="Output path for grading CSV sheet.",
    )
    parser.add_argument(
        "--json",
        type=Path,
        default=Path("data/grading_sheet.json"),
        help="Output path for grading JSON sheet.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.manifest.is_file():
        print(f"Error: manifest not found: {args.manifest}", file=sys.stderr)
        return 2
    if not args.comments.is_file():
        print(f"Error: raw comments file not found: {args.comments}", file=sys.stderr)
        return 2

    manifest = load_manifest(args.manifest)
    raw_comments = load_raw_comments(args.comments)
    existing = _load_existing_for_merge(args.csv, args.json)
    rows = build_grading_rows(manifest, raw_comments, existing_rows=existing)

    write_grading_sheet_csv(args.csv, rows)
    write_grading_sheet_json(args.json, rows)

    preserved_judge = sum(1 for r in rows if r.judge_label is not None)
    preserved_human = sum(1 for r in rows if r.human_label is not None)
    print(
        f"Wrote {len(rows)} grading rows to {args.csv} and {args.json} "
        f"(preserved judge={preserved_judge}, human={preserved_human})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
