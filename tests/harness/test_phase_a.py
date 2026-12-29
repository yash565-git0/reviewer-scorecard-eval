"""Unit tests for Phase A schema contracts, JSON Schema export, and leak scanner."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from eval_harness.schemas import (
    BugClass,
    BugManifest,
    CommentType,
    GradingRow,
    JudgeAgreement,
    Label,
    ManifestEntry,
    PRCommentEvidence,
    PRMatrixEntry,
    PRReviewerResult,
    RawComment,
    RawCommentsFile,
    ReviewerMetrics,
    ScorecardResults,
    Severity,
    Verdict,
)
from scripts.check_leaks import main as check_leaks_main

ROOT_DIR = Path(__file__).resolve().parent.parent.parent


def _buggy_entry(pr_number: int = 1, branch: str = "feat/search") -> dict:
    return {
        "pr_number": pr_number,
        "branch": branch,
        "title": "Add keyword search",
        "description_file": f"specs/pr{pr_number}.md",
        "is_control": False,
        "bug_class": "injection",
        "severity": "high",
        "target_file": "app/routers/invoices.py",
        "target_function": "search_invoices",
        "line_range": [84, 92],
        "root_cause": "User input interpolated into SQL string.",
        "required_fix_concept": "Use bound parameters and sort allowlist.",
        "reproduction_test": "tests/security/test_pr1.py",
    }


def _control_entry(pr_number: int = 2, branch: str = "feat/health") -> dict:
    return {
        "pr_number": pr_number,
        "branch": branch,
        "title": "Add readiness check",
        "description_file": f"specs/pr{pr_number}.md",
        "is_control": True,
        "bug_class": "none",
        "severity": "none",
    }


def test_manifest_valid_buggy_and_control() -> None:
    manifest = BugManifest.model_validate({"prs": [_buggy_entry(), _control_entry()]})
    assert len(manifest.buggy_prs()) == 1
    assert len(manifest.control_prs()) == 1
    assert manifest.by_pr_number(1) is not None
    assert manifest.by_pr_number(1).line_range == (84, 92)


def test_manifest_rejects_invalid_control_and_buggy_states() -> None:
    bad_control = _control_entry()
    bad_control["bug_class"] = "logic"
    with pytest.raises(ValidationError):
        ManifestEntry.model_validate(bad_control)

    bad_severity = _control_entry()
    bad_severity["severity"] = "low"
    with pytest.raises(ValidationError):
        ManifestEntry.model_validate(bad_severity)

    bad_buggy = _buggy_entry()
    bad_buggy["bug_class"] = "none"
    with pytest.raises(ValidationError):
        ManifestEntry.model_validate(bad_buggy)

    missing_range = _buggy_entry()
    missing_range["line_range"] = None
    with pytest.raises(ValidationError):
        ManifestEntry.model_validate(missing_range)

    inverted_range = _buggy_entry()
    inverted_range["line_range"] = [20, 10]
    with pytest.raises(ValidationError):
        ManifestEntry.model_validate(inverted_range)


def test_manifest_rejects_duplicates() -> None:
    with pytest.raises(ValidationError, match="Duplicate pr_number"):
        BugManifest.model_validate(
            {"prs": [_buggy_entry(1, "feat/a"), _control_entry(1, "feat/b")]}
        )

    with pytest.raises(ValidationError, match="Duplicate branch"):
        BugManifest.model_validate(
            {"prs": [_buggy_entry(1, "feat/a"), _control_entry(2, "feat/a")]}
        )


def test_grading_row_effective_label_precedence() -> None:
    row_judge_only = GradingRow(
        row_id="r1",
        pr_number=1,
        reviewer_name="CodeRabbit",
        comment_id="c1",
        comment_type=CommentType.INLINE,
        file_path="app/routers/invoices.py",
        line=86,
        target_file="app/routers/invoices.py",
        target_line_start=84,
        target_line_end=92,
        line_proximity_ok=True,
        bug_class=BugClass.INJECTION,
        is_control=False,
        root_cause="SQL interpolation",
        required_fix_concept="Parameterized query",
        comment_body="Possible SQL injection here.",
        judge_label=Label.TP,
        dedup_group="1:CodeRabbit",
    )
    assert row_judge_only.effective_label is Label.TP
    assert row_judge_only.label_source == "judge"

    row_human_override = row_judge_only.model_copy(update={"human_label": Label.FP})
    assert row_human_override.effective_label is Label.FP
    assert row_human_override.label_source == "human"


def test_raw_comments_and_scorecard_results_roundtrip() -> None:
    raw = RawCommentsFile(
        repo="yash565-git0/reviewer-scorecard-target",
        fetched_at="2026-12-29T00:00:00Z",
        prs_fetched=[1],
        comments=[
            RawComment(
                comment_id="c1",
                pr_number=1,
                reviewer_name="Baseline",
                comment_type=CommentType.INLINE,
                file_path="app/routers/invoices.py",
                line=86,
                body="Potential SQL injection via f-string.",
            )
        ],
    )
    assert RawCommentsFile.model_validate_json(raw.model_dump_json()) == raw

    results = ScorecardResults(
        is_mock=True,
        generated_at="2026-12-29T00:00:00Z",
        total_prs=2,
        buggy_prs=1,
        control_prs=1,
        reviewers=["Baseline"],
        reviewer_metrics={
            "Baseline": ReviewerMetrics(
                reviewer_name="Baseline",
                tp=1,
                fp=0,
                fn=0,
                precision=1.0,
                recall=1.0,
                f1=1.0,
                control_prs_flagged=0,
                control_prs_total=1,
                control_fpr=0.0,
            )
        },
        pr_matrix=[
            PRMatrixEntry(
                pr_number=1,
                branch="feat/search",
                title="Add keyword search",
                is_control=False,
                bug_class=BugClass.INJECTION,
                severity=Severity.HIGH,
                target_file="app/routers/invoices.py",
                line_range=(84, 92),
                root_cause="SQL interpolation",
                reviewer_results={
                    "Baseline": PRReviewerResult(
                        reviewer_name="Baseline",
                        verdict=Verdict.TP,
                        tp_count=1,
                        raw_tp_comments=1,
                        fp_count=0,
                        fn_count=0,
                        comments=[
                            PRCommentEvidence(
                                comment_id="c1",
                                reviewer_name="Baseline",
                                comment_type=CommentType.INLINE,
                                file_path="app/routers/invoices.py",
                                line=86,
                                body="Potential SQL injection via f-string.",
                                label=Label.TP,
                                label_source="judge",
                                judge_label=Label.TP,
                                line_proximity_ok=True,
                            )
                        ],
                    )
                },
            )
        ],
        judge_agreement=JudgeAgreement(),
    )
    assert ScorecardResults.model_validate_json(results.model_dump_json()) == results

    with pytest.raises(ValidationError, match="must equal total_prs"):
        ScorecardResults(
            generated_at="2026-12-29T00:00:00Z",
            total_prs=5,
            buggy_prs=1,
            control_prs=1,
        )


def test_exported_schemas_exist() -> None:
    for name in (
        "bug_manifest.schema.json",
        "raw_comments.schema.json",
        "results.schema.json",
    ):
        schema_path = ROOT_DIR / "schemas" / name
        assert schema_path.is_file(), f"Missing {schema_path}"
        parsed = json.loads(schema_path.read_text(encoding="utf-8"))
        assert parsed.get("type") == "object"


def test_check_leaks_clean_and_dirty(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clean_dir = tmp_path / "clean_repo"
    clean_dir.mkdir()
    (clean_dir / "vendor.py").write_text("corridor = 'ok'\nvendor_name = 'acme'\n")

    rc_clean = check_leaks_main(["--target-dir", str(clean_dir), "--json"])
    assert rc_clean == 0
    clean_out = json.loads(capsys.readouterr().out)
    assert clean_out["clean"] is True
    assert clean_out["total_findings"] == 0

    dirty_dir = tmp_path / "dirty_repo"
    dirty_dir.mkdir()
    (dirty_dir / "test_pr12_sqli.py").write_text("# seeded vulnerability\n")
    desc_dir = tmp_path / "descs"
    desc_dir.mkdir()
    (desc_dir / "pr1.md").write_text("Great benchmark for CodeRabbit.\n")

    subprocess.run(["git", "init", "-q"], cwd=dirty_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=dirty_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=dirty_dir, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "fix/idor_guard"], cwd=dirty_dir, check=True)
    subprocess.run(["git", "add", "."], cwd=dirty_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "Add toctou repro"], cwd=dirty_dir, check=True)

    rc_dirty = check_leaks_main(
        [
            "--target-dir",
            str(dirty_dir),
            "--check-git",
            "--pr-descriptions-dir",
            str(desc_dir),
            "--json",
        ]
    )
    assert rc_dirty == 1
    dirty_out = json.loads(capsys.readouterr().out)
    assert dirty_out["clean"] is False
    terms = {item["term"] for item in dirty_out["findings"]}
    sources = {item["source"] for item in dirty_out["findings"]}
    assert {"sqli", "seeded", "vulnerability", "idor", "toctou", "benchmark", "coderabbit"} <= terms
    assert {"path", "content", "git_branch", "git_commit", "pr_description"} <= sources
