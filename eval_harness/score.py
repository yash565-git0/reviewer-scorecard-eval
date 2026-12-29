"""Strict Precision, Recall, F1, and Control FPR metrics calculator."""

from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from pathlib import Path

from eval_harness.grading import (
    atomic_write_text,
    load_grading_sheet,
    load_manifest,
    load_raw_comments,
    utc_now_iso,
)
from eval_harness.judge import compute_judge_agreement
from eval_harness.openrouter import load_env_defaults
from eval_harness.schemas import (
    BugClass,
    BugManifest,
    ClassMetrics,
    GradingRow,
    Label,
    PRCommentEvidence,
    PRMatrixEntry,
    PRReviewerResult,
    ReviewerMetrics,
    ScorecardResults,
    Verdict,
)

BUG_CLASSES: tuple[BugClass, ...] = (
    BugClass.INJECTION,
    BugClass.BROKEN_AUTH,
    BugClass.RACE,
    BugClass.LOGIC,
)


def _safe_div(numerator: int | float, denominator: int | float) -> float:
    if denominator <= 0:
        return 0.0
    return round(float(numerator) / float(denominator), 4)


def _calc_prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * tp, 2 * tp + fp + fn)
    return precision, recall, f1


def compute_scorecard_results(
    manifest: BugManifest,
    rows: list[GradingRow],
    *,
    repo: str | None = None,
    extra_reviewers: list[str] | None = None,
    judge_model: str | None = None,
    is_mock: bool = False,
    generated_at: str | None = None,
) -> ScorecardResults:
    """Compute strict deduplicated scorecard metrics and PR matrix from grading rows."""
    reviewer_set: set[str] = {r.reviewer_name for r in rows}
    if extra_reviewers:
        reviewer_set.update(name for name in extra_reviewers if name)
    reviewers = sorted(reviewer_set)

    grouped: dict[tuple[int, str], list[GradingRow]] = defaultdict(list)
    for row in rows:
        grouped[(row.pr_number, row.reviewer_name)].append(row)

    ordered_entries = sorted(manifest.prs, key=lambda e: e.pr_number)
    buggy_count = sum(1 for e in ordered_entries if not e.is_control)
    control_count = sum(1 for e in ordered_entries if e.is_control)

    totals_by_reviewer: dict[str, dict[str, int]] = {
        rev: {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "ignored_style": 0,
            "control_prs_flagged": 0,
        }
        for rev in reviewers
    }
    class_totals: dict[str, dict[BugClass, dict[str, int]]] = {
        rev: {
            bc: {"total_prs": 0, "tp": 0, "fp": 0, "fn": 0, "ignored_style": 0}
            for bc in BUG_CLASSES
        }
        for rev in reviewers
    }

    pr_matrix: list[PRMatrixEntry] = []

    for entry in ordered_entries:
        reviewer_results: dict[str, PRReviewerResult] = {}

        for rev in reviewers:
            cell_rows = sorted(
                grouped.get((entry.pr_number, rev), []),
                key=lambda r: r.comment_id,
            )
            evidences: list[PRCommentEvidence] = []
            raw_tp = 0
            fp_count = 0
            ignored_count = 0

            for r in cell_rows:
                eff_label = r.effective_label
                source = r.label_source
                if eff_label is Label.TP:
                    raw_tp += 1
                elif eff_label is Label.FP:
                    fp_count += 1
                elif eff_label is Label.IGNORE_STYLE:
                    ignored_count += 1

                evidences.append(
                    PRCommentEvidence(
                        comment_id=r.comment_id,
                        reviewer_name=r.reviewer_name,
                        comment_type=r.comment_type,
                        file_path=r.file_path,
                        line=r.line,
                        body=r.comment_body,
                        url=r.comment_url,
                        label=eff_label,
                        label_source=source,
                        judge_label=r.judge_label,
                        judge_rationale=r.judge_rationale,
                        human_label=r.human_label,
                        human_notes=r.human_notes,
                        line_proximity_ok=r.line_proximity_ok,
                    )
                )

            if entry.is_control:
                tp_count = 0
                fn_count = 0
                verdict = Verdict.FP if fp_count >= 1 else Verdict.CLEAN
                if fp_count >= 1:
                    totals_by_reviewer[rev]["control_prs_flagged"] += 1
            else:
                if raw_tp >= 1:
                    tp_count = 1
                    fn_count = 0
                    verdict = Verdict.TP
                else:
                    tp_count = 0
                    fn_count = 1
                    verdict = Verdict.FN

                class_bucket = class_totals[rev][entry.bug_class]
                class_bucket["total_prs"] += 1
                class_bucket["tp"] += tp_count
                class_bucket["fp"] += fp_count
                class_bucket["fn"] += fn_count
                class_bucket["ignored_style"] += ignored_count

            totals_by_reviewer[rev]["tp"] += tp_count
            totals_by_reviewer[rev]["fp"] += fp_count
            totals_by_reviewer[rev]["fn"] += fn_count
            totals_by_reviewer[rev]["ignored_style"] += ignored_count

            reviewer_results[rev] = PRReviewerResult(
                reviewer_name=rev,
                verdict=verdict,
                tp_count=tp_count,
                raw_tp_comments=raw_tp,
                fp_count=fp_count,
                fn_count=fn_count,
                ignored_style_count=ignored_count,
                comments=evidences,
            )

        pr_matrix.append(
            PRMatrixEntry(
                pr_number=entry.pr_number,
                branch=entry.branch,
                title=entry.title,
                is_control=entry.is_control,
                bug_class=entry.bug_class,
                severity=entry.severity,
                target_file=entry.target_file,
                target_function=entry.target_function,
                line_range=entry.line_range,
                root_cause=entry.root_cause,
                required_fix_concept=entry.required_fix_concept,
                reproduction_test=entry.reproduction_test,
                reviewer_results=reviewer_results,
            )
        )

    reviewer_metrics: dict[str, ReviewerMetrics] = {}
    for rev in reviewers:
        agg = totals_by_reviewer[rev]
        precision, recall, f1 = _calc_prf(agg["tp"], agg["fp"], agg["fn"])
        control_fpr = _safe_div(agg["control_prs_flagged"], control_count)

        by_class: dict[str, ClassMetrics] = {}
        for bc in BUG_CLASSES:
            cb = class_totals[rev][bc]
            cp, cr, cf1 = _calc_prf(cb["tp"], cb["fp"], cb["fn"])
            by_class[bc.value] = ClassMetrics(
                bug_class=bc,
                total_prs=cb["total_prs"],
                tp=cb["tp"],
                fp=cb["fp"],
                fn=cb["fn"],
                ignored_style=cb["ignored_style"],
                precision=cp,
                recall=cr,
                f1=cf1,
            )

        reviewer_metrics[rev] = ReviewerMetrics(
            reviewer_name=rev,
            tp=agg["tp"],
            fp=agg["fp"],
            fn=agg["fn"],
            ignored_style=agg["ignored_style"],
            precision=precision,
            recall=recall,
            f1=f1,
            control_prs_flagged=agg["control_prs_flagged"],
            control_prs_total=control_count,
            control_fpr=control_fpr,
            by_class=by_class,
        )

    agreement = compute_judge_agreement(rows, judge_model=judge_model)

    return ScorecardResults(
        schema_version="1.0",
        is_mock=is_mock,
        generated_at=generated_at or utc_now_iso(),
        repo=repo,
        total_prs=len(ordered_entries),
        buggy_prs=buggy_count,
        control_prs=control_count,
        reviewers=reviewers,
        reviewer_metrics=reviewer_metrics,
        pr_matrix=pr_matrix,
        judge_agreement=agreement,
    )


def format_summary_table(results: ScorecardResults) -> str:
    """Render concise CLI summary table of scorecard metrics."""
    header = (
        f"Scorecard Results ({results.total_prs} PRs: {results.buggy_prs} buggy, "
        f"{results.control_prs} control)"
        + (" [MOCK]" if results.is_mock else "")
    )
    lines = [
        header,
        f"{'Reviewer':<20} {'TP':>4} {'FP':>4} {'FN':>4} {'Prec':>7} "
        f"{'Rec':>7} {'F1':>7} {'CtrlFPR':>8}",
        "-" * 71,
    ]
    for rev in results.reviewers:
        m = results.reviewer_metrics[rev]
        lines.append(
            f"{rev:<20} {m.tp:>4} {m.fp:>4} {m.fn:>4} "
            f"{m.precision:>7.3f} {m.recall:>7.3f} {m.f1:>7.3f} {m.control_fpr:>8.3f}"
        )
    ag = results.judge_agreement
    if ag.overlap_count > 0 and ag.agreement_pct is not None:
        lines.append(
            f"\nJudge-Human Agreement: {ag.agreements}/{ag.overlap_count} ({ag.agreement_pct:.2f}%)"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compute strict scorecard metrics and write dashboard/public/results.json."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("manifests/bugs.yaml"),
        help="Path to ground-truth bug manifest (default: manifests/bugs.yaml).",
    )
    parser.add_argument(
        "--sheet",
        type=Path,
        default=Path("data/grading_sheet.csv"),
        help="Path to grading sheet CSV or JSON (default: data/grading_sheet.csv).",
    )
    parser.add_argument(
        "--comments",
        type=Path,
        default=Path("data/raw_comments.json"),
        help="Optional raw_comments.json for repo metadata and reviewer discovery.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("dashboard/public/results.json"),
        help="Output path for ScorecardResults JSON (default: dashboard/public/results.json).",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=None,
        help="Optional repo identifier (defaults to raw_comments.repo or GITHUB_TARGET_REPO).",
    )
    parser.add_argument(
        "--judge-model",
        type=str,
        default=None,
        help="Judge model label recorded in judge_agreement.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_env_defaults()
    args = build_parser().parse_args(argv)
    if not args.manifest.is_file():
        print(f"Error: manifest not found: {args.manifest}", file=sys.stderr)
        return 2
    if not args.sheet.is_file():
        print(f"Error: grading sheet not found: {args.sheet}", file=sys.stderr)
        return 2

    manifest = load_manifest(args.manifest)
    rows = load_grading_sheet(args.sheet)

    repo = args.repo
    extra_reviewers: list[str] = []
    if args.comments and args.comments.is_file():
        raw = load_raw_comments(args.comments)
        if not repo:
            repo = raw.repo
        extra_reviewers = sorted({c.reviewer_name for c in raw.comments})
    if not repo:
        repo = os.getenv("GITHUB_TARGET_REPO", "").strip() or None

    judge_model = args.judge_model or os.getenv("JUDGE_MODEL", "").strip() or None

    results = compute_scorecard_results(
        manifest,
        rows,
        repo=repo,
        extra_reviewers=extra_reviewers,
        judge_model=judge_model,
        is_mock=False,
    )
    atomic_write_text(args.output, results.model_dump_json(indent=2) + "\n", mode=0o644)
    print(format_summary_table(results))
    print(f"\nWrote validated scorecard results to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
