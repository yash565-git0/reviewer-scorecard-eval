"""Pydantic v2 schema contracts for manifests, comments, grading sheets, and scorecard results."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class BugClass(StrEnum):
    """Supported bug categories plus `none` for clean control PRs."""

    INJECTION = "injection"
    BROKEN_AUTH = "broken_auth"
    RACE = "race"
    LOGIC = "logic"
    NONE = "none"


class Severity(StrEnum):
    """Defect severity levels plus `none` for clean control PRs."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class CommentType(StrEnum):
    """Normalized GitHub PR comment placement type."""

    INLINE = "inline"
    SUMMARY = "summary"
    REVIEW = "review"


class Label(StrEnum):
    """Per-comment grading label assigned by LLM-as-a-Judge and/or human spot-check."""

    TP = "TP"
    FP = "FP"
    IGNORE_STYLE = "IGNORE_STYLE"


class Verdict(StrEnum):
    """Per-(PR, reviewer) matrix cell verdict after deduplication."""

    TP = "TP"
    FN = "FN"
    FP = "FP"
    CLEAN = "CLEAN"


def _validate_line_range(value: tuple[int, int] | None) -> tuple[int, int] | None:
    if value is None:
        return None
    start, end = value
    if start < 1 or end < start:
        raise ValueError(f"line_range must satisfy 1 <= start <= end, got {value!r}")
    return (start, end)


class ManifestEntry(BaseModel):
    """Ground-truth metadata for a single PR in `manifests/bugs.yaml`."""

    model_config = ConfigDict(extra="forbid")

    pr_number: int = Field(ge=1)
    branch: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description_file: str = Field(min_length=1)
    is_control: bool
    bug_class: BugClass
    severity: Severity
    target_file: str | None = None
    target_function: str | None = None
    line_range: tuple[int, int] | None = None
    root_cause: str = ""
    required_fix_concept: str = ""
    reproduction_test: str = ""
    patch_file: str | None = None

    @field_validator("line_range")
    @classmethod
    def check_line_range(cls, value: tuple[int, int] | None) -> tuple[int, int] | None:
        return _validate_line_range(value)

    @model_validator(mode="after")
    def validate_control_invariants(self) -> ManifestEntry:
        if self.is_control:
            if self.bug_class is not BugClass.NONE:
                raise ValueError(
                    f"Control PR #{self.pr_number} must have bug_class='none', "
                    f"got {self.bug_class.value!r}"
                )
            if self.severity is not Severity.NONE:
                raise ValueError(
                    f"Control PR #{self.pr_number} must have severity='none', "
                    f"got {self.severity.value!r}"
                )
        else:
            if self.bug_class is BugClass.NONE:
                raise ValueError(f"Buggy PR #{self.pr_number} must not have bug_class='none'")
            if self.severity is Severity.NONE:
                raise ValueError(f"Buggy PR #{self.pr_number} must not have severity='none'")
            if self.line_range is None:
                raise ValueError(
                    f"Buggy PR #{self.pr_number} requires a valid line_range [start, end]"
                )
            if not self.target_file or not self.target_file.strip():
                raise ValueError(f"Buggy PR #{self.pr_number} requires a non-empty target_file")
            if not self.root_cause.strip():
                raise ValueError(f"Buggy PR #{self.pr_number} requires a non-empty root_cause")
            if not self.required_fix_concept.strip():
                raise ValueError(
                    f"Buggy PR #{self.pr_number} requires a non-empty required_fix_concept"
                )
            if not self.reproduction_test.strip():
                raise ValueError(
                    f"Buggy PR #{self.pr_number} requires a non-empty reproduction_test"
                )
        return self


class BugManifest(BaseModel):
    """Top-level ground-truth manifest stored at `manifests/bugs.yaml`."""

    model_config = ConfigDict(extra="forbid")

    version: str = "1.0"
    prs: list[ManifestEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_identifiers(self) -> BugManifest:
        seen_prs: set[int] = set()
        seen_branches: set[str] = set()
        for entry in self.prs:
            if entry.pr_number in seen_prs:
                raise ValueError(f"Duplicate pr_number in manifest: {entry.pr_number}")
            seen_prs.add(entry.pr_number)
            if entry.branch in seen_branches:
                raise ValueError(f"Duplicate branch in manifest: {entry.branch!r}")
            seen_branches.add(entry.branch)
        return self

    def by_pr_number(self, pr_number: int) -> ManifestEntry | None:
        for entry in self.prs:
            if entry.pr_number == pr_number:
                return entry
        return None

    def buggy_prs(self) -> list[ManifestEntry]:
        return [entry for entry in self.prs if not entry.is_control]

    def control_prs(self) -> list[ManifestEntry]:
        return [entry for entry in self.prs if entry.is_control]


class RawComment(BaseModel):
    """Normalized PR comment or review finding saved in `data/raw_comments.json`."""

    model_config = ConfigDict(extra="forbid")

    comment_id: str = Field(min_length=1)
    pr_number: int = Field(ge=1)
    reviewer_name: str = Field(min_length=1)
    reviewer_login: str | None = None
    comment_type: CommentType
    file_path: str | None = None
    line: int | None = Field(default=None, ge=1)
    start_line: int | None = Field(default=None, ge=1)
    body: str
    url: str | None = None
    created_at: str | None = None
    in_reply_to_id: str | None = None
    is_bot: bool = True
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class RawCommentsFile(BaseModel):
    """Container written by comment ingestion and the baseline reviewer."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    repo: str | None = None
    fetched_at: str
    prs_fetched: list[int] = Field(default_factory=list)
    comments: list[RawComment] = Field(default_factory=list)


class GradingRow(BaseModel):
    """Single row in `data/grading_sheet.csv` and `data/grading_sheet.json`."""

    model_config = ConfigDict(extra="forbid")

    row_id: str = Field(min_length=1)
    pr_number: int = Field(ge=1)
    reviewer_name: str = Field(min_length=1)
    comment_id: str = Field(min_length=1)
    comment_type: CommentType
    file_path: str | None = None
    line: int | None = Field(default=None, ge=1)
    target_file: str | None = None
    target_line_start: int | None = Field(default=None, ge=1)
    target_line_end: int | None = Field(default=None, ge=1)
    line_proximity_ok: bool = False
    bug_class: BugClass
    is_control: bool
    root_cause: str = ""
    required_fix_concept: str = ""
    comment_body: str
    comment_url: str | None = None
    judge_label: Label | None = None
    judge_rationale: str | None = None
    human_label: Label | None = None
    human_notes: str | None = None
    dedup_group: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_target_lines(self) -> GradingRow:
        if (
            self.target_line_start is not None
            and self.target_line_end is not None
            and self.target_line_start > self.target_line_end
        ):
            raise ValueError(
                f"GradingRow {self.row_id!r}: target_line_start ({self.target_line_start}) "
                f"exceeds target_line_end ({self.target_line_end})"
            )
        return self

    @property
    def effective_label(self) -> Label | None:
        """Human spot-check override takes precedence over LLM judge label."""
        return self.human_label if self.human_label is not None else self.judge_label

    @property
    def label_source(self) -> Literal["human", "judge", "unlabeled"]:
        """Origin of `effective_label` for auditability."""
        if self.human_label is not None:
            return "human"
        if self.judge_label is not None:
            return "judge"
        return "unlabeled"


class ClassMetrics(BaseModel):
    """Precision, Recall, and F1 metrics for one reviewer within a single bug class."""

    model_config = ConfigDict(extra="forbid")

    bug_class: BugClass
    total_prs: int = Field(ge=0)
    tp: int = Field(ge=0)
    fp: int = Field(ge=0)
    fn: int = Field(ge=0)
    ignored_style: int = Field(default=0, ge=0)
    precision: float = Field(ge=0.0, le=1.0)
    recall: float = Field(ge=0.0, le=1.0)
    f1: float = Field(ge=0.0, le=1.0)


class ReviewerMetrics(BaseModel):
    """Aggregate and per-bug-class evaluation metrics for a single reviewer."""

    model_config = ConfigDict(extra="forbid")

    reviewer_name: str = Field(min_length=1)
    tp: int = Field(ge=0)
    fp: int = Field(ge=0)
    fn: int = Field(ge=0)
    ignored_style: int = Field(default=0, ge=0)
    precision: float = Field(ge=0.0, le=1.0)
    recall: float = Field(ge=0.0, le=1.0)
    f1: float = Field(ge=0.0, le=1.0)
    control_prs_flagged: int = Field(ge=0)
    control_prs_total: int = Field(ge=0)
    control_fpr: float = Field(ge=0.0, le=1.0)
    by_class: dict[str, ClassMetrics] = Field(default_factory=dict)


class PRCommentEvidence(BaseModel):
    """Auditable comment record attached to a PR matrix cell in `results.json`."""

    model_config = ConfigDict(extra="forbid")

    comment_id: str = Field(min_length=1)
    reviewer_name: str = Field(min_length=1)
    comment_type: CommentType
    file_path: str | None = None
    line: int | None = Field(default=None, ge=1)
    body: str
    url: str | None = None
    label: Label | None = None
    label_source: Literal["human", "judge", "unlabeled"] = "unlabeled"
    judge_label: Label | None = None
    judge_rationale: str | None = None
    human_label: Label | None = None
    human_notes: str | None = None
    line_proximity_ok: bool = False


class PRReviewerResult(BaseModel):
    """Deduplicated verdict and raw comment evidence for one reviewer on one PR."""

    model_config = ConfigDict(extra="forbid")

    reviewer_name: str = Field(min_length=1)
    verdict: Verdict
    tp_count: int = Field(ge=0)
    raw_tp_comments: int = Field(default=0, ge=0)
    fp_count: int = Field(ge=0)
    fn_count: int = Field(ge=0)
    ignored_style_count: int = Field(default=0, ge=0)
    comments: list[PRCommentEvidence] = Field(default_factory=list)


class PRMatrixEntry(BaseModel):
    """Ground-truth PR record paired with every reviewer's verdict and comments."""

    model_config = ConfigDict(extra="forbid")

    pr_number: int = Field(ge=1)
    branch: str = Field(min_length=1)
    title: str = Field(min_length=1)
    is_control: bool
    bug_class: BugClass
    severity: Severity
    target_file: str | None = None
    target_function: str | None = None
    line_range: tuple[int, int] | None = None
    root_cause: str = ""
    required_fix_concept: str = ""
    reproduction_test: str = ""
    reviewer_results: dict[str, PRReviewerResult] = Field(default_factory=dict)

    @field_validator("line_range")
    @classmethod
    def check_line_range(cls, value: tuple[int, int] | None) -> tuple[int, int] | None:
        return _validate_line_range(value)


class JudgeAgreement(BaseModel):
    """Agreement summary comparing LLM-as-a-Judge labels to human spot-check labels."""

    model_config = ConfigDict(extra="forbid")

    judge_model: str | None = None
    total_judge_labeled: int = Field(default=0, ge=0)
    total_human_labeled: int = Field(default=0, ge=0)
    overlap_count: int = Field(default=0, ge=0)
    agreements: int = Field(default=0, ge=0)
    disagreements: int = Field(default=0, ge=0)
    agreement_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    agreement_pct: float | None = Field(default=None, ge=0.0, le=100.0)


class ScorecardResults(BaseModel):
    """Final exported scorecard artifact consumed by `dashboard/public/results.json`."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    is_mock: bool = False
    generated_at: str
    repo: str | None = None
    total_prs: int = Field(ge=0)
    buggy_prs: int = Field(ge=0)
    control_prs: int = Field(ge=0)
    reviewers: list[str] = Field(default_factory=list)
    reviewer_metrics: dict[str, ReviewerMetrics] = Field(default_factory=dict)
    pr_matrix: list[PRMatrixEntry] = Field(default_factory=list)
    judge_agreement: JudgeAgreement = Field(default_factory=JudgeAgreement)

    @model_validator(mode="after")
    def validate_pr_counts(self) -> ScorecardResults:
        if self.buggy_prs + self.control_prs != self.total_prs:
            raise ValueError(
                f"buggy_prs ({self.buggy_prs}) + control_prs ({self.control_prs}) "
                f"must equal total_prs ({self.total_prs})"
            )
        return self
