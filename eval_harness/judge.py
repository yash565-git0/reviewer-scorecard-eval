"""OpenRouter LLM-as-a-Judge CLI with row-by-row atomic saves and human agreement reporting."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from eval_harness.grading import (
    load_grading_sheet,
    write_grading_sheet_csv,
    write_grading_sheet_json,
)
from eval_harness.openrouter import (
    DEFAULT_MODEL,
    OpenRouterClient,
    OpenRouterConfig,
    OpenRouterError,
    RateLimitError,
    load_env_defaults,
    parse_json_object,
)
from eval_harness.schemas import GradingRow, JudgeAgreement, Label

JUDGE_SYSTEM_PROMPT = """You are a strict evaluator grading one AI code reviewer comment.

Assign EXACTLY ONE label:
- "TP" (True Positive):
  * The PR is NOT a control PR (`is_control` is false),
  * `line_proximity_ok` is true (within ±5 lines of target range, or PR-level summary explicitly
    naming target file/function), AND
  * The comment correctly identifies the actual root cause / bug class (not a vague guess or
    unrelated typing/docstring nitpick).
- "FP" (False Positive):
  * The comment raises a bug, security, authorization, concurrency, or logic warning on clean code
    (including any warning on a control PR), OR
  * Misdiagnoses the defect / flags the wrong defect as a bug.
- "IGNORE_STYLE":
  * Purely stylistic, formatting, naming, docstring, typing hint, refactoring preference, positive
    praise, or non-bug informational summary.

Respond strictly with a JSON object:
{
  "label": "TP" | "FP" | "IGNORE_STYLE",
  "rationale": "One or two concise sentences referencing the rubric and ground truth."
}
"""


def compute_judge_agreement(
    rows: list[GradingRow],
    *,
    judge_model: str | None = None,
) -> JudgeAgreement:
    """Compute agreement rate and percentage between `judge_label` and `human_label`."""
    total_judge = sum(1 for r in rows if r.judge_label is not None)
    total_human = sum(1 for r in rows if r.human_label is not None)
    overlap = [r for r in rows if r.judge_label is not None and r.human_label is not None]
    overlap_count = len(overlap)
    agreements = sum(1 for r in overlap if r.judge_label == r.human_label)
    disagreements = overlap_count - agreements

    if overlap_count > 0:
        rate = round(agreements / overlap_count, 4)
        pct = round(rate * 100.0, 2)
    else:
        rate = None
        pct = None

    return JudgeAgreement(
        judge_model=judge_model,
        total_judge_labeled=total_judge,
        total_human_labeled=total_human,
        overlap_count=overlap_count,
        agreements=agreements,
        disagreements=disagreements,
        agreement_rate=rate,
        agreement_pct=pct,
    )


def _build_row_prompt(row: GradingRow) -> str:
    line_range_str = (
        f"[{row.target_line_start}, {row.target_line_end}]"
        if row.target_line_start is not None and row.target_line_end is not None
        else "none"
    )
    payload = {
        "pr_number": row.pr_number,
        "is_control": row.is_control,
        "bug_class": row.bug_class.value,
        "target_file": row.target_file,
        "target_line_range": line_range_str,
        "root_cause": row.root_cause,
        "required_fix_concept": row.required_fix_concept,
        "comment_type": row.comment_type.value,
        "comment_file_path": row.file_path,
        "comment_line": row.line,
        "line_proximity_ok": row.line_proximity_ok,
        "comment_body": row.comment_body,
    }
    return (
        f"Evaluate this reviewer comment strictly per the rubric:\n{json.dumps(payload, indent=2)}"
    )


def _normalize_judge_decision(parsed: dict[str, Any], row: GradingRow) -> tuple[Label, str]:
    raw_label = str(parsed.get("label") or "").strip().upper()
    if raw_label not in {Label.TP.value, Label.FP.value, Label.IGNORE_STYLE.value}:
        raise ValueError(f"Judge returned invalid label: {raw_label!r}")
    label = Label(raw_label)
    rationale = str(parsed.get("rationale") or "").strip()

    # Enforce hard rubric invariants defensively so impossible TPs cannot slip through.
    if label is Label.TP and row.is_control:
        label = Label.FP
        rationale = f"[Auto-corrected: control PR cannot be TP] {rationale}".strip()
    elif label is Label.TP and not row.line_proximity_ok:
        label = Label.FP
        rationale = (f"[Auto-corrected: line_proximity_ok=false cannot be TP] {rationale}").strip()

    return label, rationale


def _persist_sheet(rows: list[GradingRow], sheet_path: Path, json_sync: Path | None) -> None:
    if sheet_path.suffix.lower() == ".json":
        write_grading_sheet_json(sheet_path, rows)
        if json_sync is not None and json_sync.resolve() != sheet_path.resolve():
            write_grading_sheet_json(json_sync, rows)
    else:
        write_grading_sheet_csv(sheet_path, rows)
        if json_sync is not None:
            write_grading_sheet_json(json_sync, rows)


def judge_sheet(
    *,
    sheet_path: Path = Path("data/grading_sheet.csv"),
    json_sync: Path | None = Path("data/grading_sheet.json"),
    model_override: str | None = None,
    limit: int | None = None,
    rejudge: bool = False,
    dry_run: bool = False,
    client: OpenRouterClient | None = None,
) -> dict[str, Any]:
    """Judge rows one-by-one, saving atomically after every single row."""
    rows = load_grading_sheet(sheet_path)

    owns_client = False
    active_client = client
    model_name = model_override or DEFAULT_MODEL

    if not dry_run and active_client is None:
        config = OpenRouterConfig.from_env(
            model_env_var="JUDGE_MODEL",
            model_override=model_override,
            require_api_key=True,
        )
        model_name = config.model
        active_client = OpenRouterClient(config)
        owns_client = True
    elif active_client is not None:
        model_name = active_client.config.model

    judged = 0
    skipped = 0
    rate_limited = False
    error_message: str | None = None

    try:
        for idx, row in enumerate(rows):
            if not rejudge and row.judge_label is not None:
                skipped += 1
                continue
            if limit is not None and judged >= limit:
                break

            if dry_run:
                print(
                    f"[DRY-RUN] Would judge {row.row_id} "
                    f"(pr={row.pr_number}, reviewer={row.reviewer_name}, "
                    f"proximity={row.line_proximity_ok}, model={model_name})"
                )
                judged += 1
                continue

            assert active_client is not None
            messages = [
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": _build_row_prompt(row)},
            ]
            try:
                completion = active_client.chat_completion(messages, temperature=0.0)
                parsed = parse_json_object(completion.content)
                label, rationale = _normalize_judge_decision(parsed, row)
            except RateLimitError as exc:
                rate_limited = True
                error_message = str(exc)
                print(
                    f"OpenRouter rate limit reached on row {row.row_id}: {error_message}",
                    file=sys.stderr,
                )
                break
            except (OpenRouterError, ValueError, json.JSONDecodeError) as exc:
                error_message = f"Row {row.row_id}: {exc}"
                print(f"Error judging {error_message}", file=sys.stderr)
                break

            rows[idx] = row.model_copy(
                update={
                    "judge_label": label,
                    "judge_rationale": rationale,
                }
            )
            _persist_sheet(rows, sheet_path, json_sync)
            judged += 1
            print(f"[{judged}] {row.row_id} -> {label.value}")
    finally:
        if owns_client and active_client is not None:
            active_client.close()

    remaining = sum(1 for r in rows if r.judge_label is None)
    if dry_run:
        remaining = max(0, sum(1 for r in rows if rejudge or r.judge_label is None) - judged)

    agreement = compute_judge_agreement(rows, judge_model=model_name)

    if rate_limited:
        print(
            f"\nStopped gracefully on HTTP 429 / quota limit.\n"
            f"  Judged this run: {judged}\n"
            f"  Skipped (already judged): {skipped}\n"
            f"  Remaining unlabeled: {remaining}\n"
            f"All saved rows are persisted in {sheet_path}. Resume with:\n"
            f"  python -m eval_harness.judge --sheet {sheet_path}"
            + (f" --json-sync {json_sync}" if json_sync else " --no-json-sync")
            + (f" --limit {limit}" if limit is not None else "")
        )
    else:
        print(f"Judge run complete: judged={judged}, skipped={skipped}, remaining={remaining}.")

    if agreement.overlap_count > 0:
        print(
            f"Human agreement: {agreement.agreements}/{agreement.overlap_count} "
            f"({agreement.agreement_pct:.2f}%)"
        )
    else:
        print("Human agreement: N/A (no overlapping human_label + judge_label rows yet)")

    return {
        "judged": judged,
        "skipped": skipped,
        "remaining": remaining,
        "rate_limited": rate_limited,
        "error": error_message,
        "agreement": agreement,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="LLM-as-a-Judge CLI using OpenRouter with row-by-row resumable saves."
    )
    parser.add_argument(
        "--sheet",
        type=Path,
        default=Path("data/grading_sheet.csv"),
        help="Path to grading sheet CSV or JSON (default: data/grading_sheet.csv).",
    )
    parser.add_argument(
        "--json-sync",
        type=Path,
        default=Path("data/grading_sheet.json"),
        help="Sync JSON mirror after every judged row (default: data/grading_sheet.json).",
    )
    parser.add_argument(
        "--no-json-sync",
        action="store_true",
        help="Disable syncing data/grading_sheet.json.",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Override JUDGE_MODEL from .env.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max rows to judge in this run (useful for OpenRouter's 50 req/day free tier).",
    )
    parser.add_argument(
        "--rejudge",
        action="store_true",
        help="Re-judge rows that already have a judge_label.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview rows to be judged without calling OpenRouter or writing files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_env_defaults()
    args = build_parser().parse_args(argv)
    if not args.sheet.is_file():
        print(f"Error: grading sheet not found: {args.sheet}", file=sys.stderr)
        return 2

    json_sync = None if args.no_json_sync else args.json_sync
    summary = judge_sheet(
        sheet_path=args.sheet,
        json_sync=json_sync,
        model_override=args.model,
        limit=args.limit,
        rejudge=args.rejudge,
        dry_run=args.dry_run,
    )
    if summary["rate_limited"] or summary["error"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
