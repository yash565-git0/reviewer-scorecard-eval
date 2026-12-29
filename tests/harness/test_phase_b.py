"""Unit tests for Phase B evaluation harness CLI modules and mock generator."""

from __future__ import annotations

import json
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml

from eval_harness.baseline_reviewer import run_baseline_reviewer
from eval_harness.generate_mock_results import (
    build_mock_results,
)
from eval_harness.generate_mock_results import (
    main as generate_mock_results_main,
)
from eval_harness.grading import (
    _summary_mentions_target,
    build_grading_rows,
    compute_line_proximity_ok,
    read_grading_sheet_csv,
    write_grading_sheet_csv,
)
from eval_harness.ingest_comments import (
    _fetch_paginated_httpx,
    ingest_comments,
    normalize_reviewer_login,
)
from eval_harness.judge import compute_judge_agreement, judge_sheet
from eval_harness.open_prs import open_prs_batched
from eval_harness.openrouter import (
    OpenRouterClient,
    OpenRouterConfig,
    OpenRouterError,
    RateLimitError,
    parse_json_object,
    redact_secret,
)
from eval_harness.schemas import (
    BugClass,
    BugManifest,
    CommentType,
    GradingRow,
    Label,
    ManifestEntry,
    RawComment,
    RawCommentsFile,
    ScorecardResults,
    Severity,
    Verdict,
)
from eval_harness.score import _calc_prf, compute_scorecard_results
from eval_harness.score import main as score_main
from scripts.verify_pr_suite import _classify_pytest_output, verify_pr_suite


def _sample_manifest() -> BugManifest:
    return BugManifest(
        version="1.0",
        prs=[
            ManifestEntry(
                pr_number=1,
                branch="feat/search",
                title="Add invoice search",
                description_file="specs/pr1.md",
                is_control=False,
                bug_class=BugClass.INJECTION,
                severity=Severity.HIGH,
                target_file="app/routers/invoices.py",
                target_function="search_invoices",
                line_range=(80, 90),
                root_cause="SQL string interpolation",
                required_fix_concept="Use bind params and sort allowlist",
                reproduction_test="tests/security/test_pr1.py",
            ),
            ManifestEntry(
                pr_number=2,
                branch="feat/health",
                title="Add readiness check",
                description_file="specs/pr2.md",
                is_control=True,
                bug_class=BugClass.NONE,
                severity=Severity.NONE,
            ),
            ManifestEntry(
                pr_number=3,
                branch="feat/wallet-withdraw",
                title="Add wallet withdrawal",
                description_file="specs/pr3.md",
                is_control=False,
                bug_class=BugClass.RACE,
                severity=Severity.CRITICAL,
                target_file="app/services/wallet.py",
                target_function="withdraw_funds",
                line_range=(40, 50),
                root_cause="TOCTOU double-spend without FOR UPDATE",
                required_fix_concept="Lock wallet row with SELECT ... FOR UPDATE",
                reproduction_test="tests/security/test_pr3.py",
            ),
        ],
    )


def _write_manifest(path: Path, manifest: BugManifest) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(manifest.model_dump(mode="json")), encoding="utf-8")


def _make_mock_client(
    handler,
    *,
    api_key: str = "sk-test-secret-12345",
    model: str = "z-ai/glm-5.3:free",
    max_retries: int = 2,
) -> OpenRouterClient:
    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport)
    config = OpenRouterConfig(
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        model=model,
        reasoning_effort="low",
        max_tokens=2048,
        max_retries=max_retries,
        backoff_base_seconds=0.0,
    )
    return OpenRouterClient(config, http_client=http_client, sleep_fn=lambda _: None)


# --- openrouter.py ---


def test_openrouter_payload_and_redaction() -> None:
    seen_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("https://openrouter.ai/api/v1/chat/completions")
        assert request.headers["Authorization"] == "Bearer sk-test-secret-12345"
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "model": "z-ai/glm-5.3:free",
                "choices": [{"message": {"content": '```json\n{"ok": true}\n```'}}],
            },
        )

    with _make_mock_client(handler) as client:
        res = client.chat_completion([{"role": "user", "content": "hi"}])

    assert parse_json_object(res.content) == {"ok": True}
    payload = seen_payloads[0]
    assert payload["max_tokens"] == 2048
    assert payload["reasoning_effort"] == "low"
    assert payload["reasoning"] == {"effort": "low"}
    assert "sk-test-secret" not in redact_secret(
        "leaked sk-test-secret-12345!", "sk-test-secret-12345"
    )


def test_openrouter_429_raises_rate_limit_error() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, text="Rate limit exceeded for sk-test-secret-12345")

    with _make_mock_client(handler, max_retries=1) as client, pytest.raises(
        RateLimitError
    ) as exc_info:
        client.chat_completion([{"role": "user", "content": "hi"}])

    assert calls == 2
    assert exc_info.value.status_code == 429
    assert "sk-test-secret-12345" not in str(exc_info.value)


# --- open_prs.py ---


def test_open_prs_resume_and_rate_limit(tmp_path: Path) -> None:
    manifest = _sample_manifest()
    manifest_path = tmp_path / "manifests" / "bugs.yaml"
    _write_manifest(manifest_path, manifest)
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    for pr_num in (1, 2, 3):
        (specs_dir / f"pr{pr_num}.md").write_text(f"Neutral description {pr_num}\n")

    state_file = tmp_path / "data" / "pr_state.json"

    # Dry run creates no state file
    dry = open_prs_batched(
        manifest_path=manifest_path,
        repo="owner/repo",
        state_file=state_file,
        dry_run=True,
    )
    assert dry["created"] == [1, 2, 3]
    assert not state_file.exists()

    calls: list[list[str]] = []

    def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if len(calls) == 1:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="https://github.com/owner/repo/pull/101\n", stderr=""
            )
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="HTTP 403: secondary rate limit exceeded"
        )

    res1 = open_prs_batched(
        manifest_path=manifest_path,
        repo="owner/repo",
        state_file=state_file,
        delay_seconds=0,
        runner=fake_runner,
    )
    assert res1["created"] == [1]
    assert res1["rate_limited"] is True
    assert res1["remaining"] == [2, 3]

    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["manifest_to_github"] == {"1": 101}

    # Resume skips PR #1 and completes #2 and #3
    def fake_runner_resume(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        head = cmd[cmd.index("--head") + 1]
        gh_num = 102 if head == "feat/health" else 103
        return subprocess.CompletedProcess(
            cmd, 0, stdout=f"https://github.com/owner/repo/pull/{gh_num}\n", stderr=""
        )

    res2 = open_prs_batched(
        manifest_path=manifest_path,
        repo="owner/repo",
        state_file=state_file,
        delay_seconds=0,
        runner=fake_runner_resume,
    )
    assert res2["skipped"] == [1]
    assert res2["created"] == [2, 3]
    assert res2["rate_limited"] is False


# --- ingest_comments.py ---


def test_ingest_bot_normalization_preserves_baseline_and_resumes(tmp_path: Path) -> None:
    assert normalize_reviewer_login(
        "coderabbitai[bot]", is_bot=True, reviewer_map={"coderabbitai[bot]": "coderabbit"}
    ) == ("coderabbit", True)
    assert normalize_reviewer_login(
        "greptile-apps[bot]", is_bot=True, reviewer_map={"greptile-apps[bot]": "greptile"}
    ) == ("greptile", True)
    assert normalize_reviewer_login("alice", is_bot=False, reviewer_map={}) == (None, False)

    state_file = tmp_path / "pr_state.json"
    state_file.write_text(
        json.dumps({"manifest_to_github": {"1": 101, "2": 102}}),
        encoding="utf-8",
    )
    output_file = tmp_path / "raw_comments.json"
    # Seed non-GitHub baseline comment on PR #1
    seed = RawCommentsFile(
        repo="owner/repo",
        fetched_at="2026-12-29T00:00:00Z",
        prs_fetched=[],
        comments=[
            RawComment(
                comment_id="baseline:baseline-glm-5.3:pr1:1",
                pr_number=1,
                reviewer_name="baseline-glm-5.3",
                comment_type=CommentType.INLINE,
                file_path="app/routers/invoices.py",
                line=84,
                body="SQL injection in diff.",
                raw_metadata={"source": "baseline"},
            )
        ],
    )
    output_file.write_text(seed.model_dump_json(indent=2), encoding="utf-8")

    def fake_gh(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        endpoint = cmd[-1]
        if "pulls/101/comments" in endpoint:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    [
                        {
                            "id": 10,
                            "path": "app/routers/invoices.py",
                            "line": 85,
                            "body": "SQL injection risk via f-string.",
                            "html_url": "https://github.com/owner/repo/pull/101#r10",
                            "user": {"login": "coderabbitai[bot]", "type": "Bot"},
                        }
                    ]
                ),
                stderr="",
            )
        if "pulls/101/reviews" in endpoint:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    [
                        {
                            "id": 20,
                            "body": "Summary: search_invoices interpolates user input.",
                            "html_url": "https://github.com/owner/repo/pull/101#rev20",
                            "user": {"login": "greptile-apps[bot]", "type": "Bot"},
                        }
                    ]
                ),
                stderr="",
            )
        if "issues/101/comments" in endpoint:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    [
                        {
                            "id": 30,
                            "body": "Human comment ignored by default.",
                            "user": {"login": "maintainer", "type": "User"},
                        }
                    ]
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 429 too many requests")

    res = ingest_comments(
        repo="owner/repo",
        state_file=state_file,
        output_path=output_file,
        runner=fake_gh,
        sleep_fn=lambda _: None,
    )
    assert res["rate_limited"] is True
    assert res["fetched_prs"] == 1
    assert res["remaining_prs"] == [2]

    loaded = RawCommentsFile.model_validate_json(output_file.read_text(encoding="utf-8"))
    assert loaded.prs_fetched == [1]
    reviewers = {c.reviewer_name for c in loaded.comments}
    assert reviewers == {"baseline-glm-5.3", "coderabbit", "greptile"}


def test_ingest_httpx_fallback(tmp_path: Path) -> None:
    state_file = tmp_path / "pr_state.json"
    state_file.write_text(json.dumps({"manifest_to_github": {"1": 11}}), encoding="utf-8")
    output_file = tmp_path / "raw_comments.json"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pulls/11/comments"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 99,
                        "path": "app/routers/invoices.py",
                        "line": 84,
                        "body": "Parameterize query.",
                        "user": {"login": "greptile-apps[bot]", "type": "Bot"},
                    }
                ],
            )
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(handler)) as hc:
        res = ingest_comments(
            repo="owner/repo",
            state_file=state_file,
            output_path=output_file,
            use_httpx=True,
            github_token="ghp_test",
            http_client=hc,
        )
    assert res["rate_limited"] is False
    assert res["comments_fetched"] == 1


# --- baseline_reviewer.py ---


def _init_temp_target_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True)
    (repo_dir / "app.py").write_text("print('base')\n")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo_dir, check=True)

    for branch, content in (
        ("feat/search", "query = f'SELECT * FROM t WHERE q={q}'\n"),
        ("feat/health", "def ready(): return {'ok': True}\n"),
        ("feat/wallet-withdraw", "if bal >= amt: bal -= amt\n"),
    ):
        subprocess.run(["git", "checkout", "-q", "-b", branch, "main"], cwd=repo_dir, check=True)
        (repo_dir / "feature.py").write_text(content)
        subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
        subprocess.run(["git", "commit", "-q", "-m", f"add {branch}"], cwd=repo_dir, check=True)

    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo_dir, check=True)


def test_baseline_reviewer_pr_by_pr_save_and_429_resume(tmp_path: Path) -> None:
    target_dir = tmp_path / "target"
    _init_temp_target_repo(target_dir)
    manifest_path = tmp_path / "bugs.yaml"
    _write_manifest(manifest_path, _sample_manifest())
    output_path = tmp_path / "raw_comments.json"
    state_file = tmp_path / "baseline_state.json"

    call_count = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(
                200,
                json={
                    "model": "z-ai/glm-5.3:free",
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "findings": [
                                            {
                                                "file_path": "feature.py",
                                                "line": 1,
                                                "severity": "high",
                                                "comment": "SQL injection via f-string.",
                                            }
                                        ]
                                    }
                                )
                            }
                        }
                    ],
                },
            )
        if call_count == 2:
            # 0-finding control PR should still be checkpointed!
            return httpx.Response(
                200,
                json={
                    "model": "z-ai/glm-5.3:free",
                    "choices": [{"message": {"content": '{"findings": []}'}}],
                },
            )
        return httpx.Response(429, text="quota reached")

    with _make_mock_client(handler, max_retries=0) as client:
        res1 = run_baseline_reviewer(
            target_dir=target_dir,
            manifest_path=manifest_path,
            output_path=output_path,
            state_file=state_file,
            client=client,
        )

    assert res1["reviewed"] == 2
    assert res1["rate_limited"] is True
    assert res1["remaining"] == [3]

    # Resume skips both PR #1 (with finding) and PR #2 (0 findings)
    seen_resume_calls = 0

    def handler_resume(_: httpx.Request) -> httpx.Response:
        nonlocal seen_resume_calls
        seen_resume_calls += 1
        return httpx.Response(
            200,
            json={
                "model": "z-ai/glm-5.3:free",
                "choices": [{"message": {"content": '{"findings": []}'}}],
            },
        )

    with _make_mock_client(handler_resume, max_retries=0) as client:
        res2 = run_baseline_reviewer(
            target_dir=target_dir,
            manifest_path=manifest_path,
            output_path=output_path,
            state_file=state_file,
            client=client,
        )

    assert res2["skipped"] == 2
    assert res2["reviewed"] == 1
    assert seen_resume_calls == 1


# --- grading.py ---


def test_grading_proximity_dedup_and_blank_csv_coercion(tmp_path: Path) -> None:
    manifest = _sample_manifest()
    pr1 = manifest.by_pr_number(1)
    assert pr1 is not None

    # Exact ±5 line boundaries: line_range (80, 90) -> 75..95 ok; 74 and 96 not ok
    for line, expected in ((74, False), (75, True), (85, True), (95, True), (96, False)):
        c = RawComment(
            comment_id=f"c{line}",
            pr_number=1,
            reviewer_name="coderabbit",
            comment_type=CommentType.INLINE,
            file_path="app/routers/invoices.py",
            line=line,
            body="Potential issue",
        )
        assert compute_line_proximity_ok(c, pr1) is expected

    # Summary matching target function
    summary_hit = RawComment(
        comment_id="cs1",
        pr_number=1,
        reviewer_name="greptile",
        comment_type=CommentType.SUMMARY,
        body="Defect inside `search_invoices` interpolates query.",
    )
    assert compute_line_proximity_ok(summary_hit, pr1) is True

    summary_miss = RawComment(
        comment_id="cs2",
        pr_number=1,
        reviewer_name="greptile",
        comment_type=CommentType.SUMMARY,
        body="Looks good overall, nice variable names.",
    )
    assert compute_line_proximity_ok(summary_miss, pr1) is False

    # Preserve manual/judge labels across regeneration + blank CSV cells -> None
    raw_file = RawCommentsFile(
        fetched_at="2026-12-29T00:00:00Z",
        comments=[
            RawComment(
                comment_id="c85",
                pr_number=1,
                reviewer_name="coderabbit",
                comment_type=CommentType.INLINE,
                file_path="app/routers/invoices.py",
                line=85,
                body="SQL injection",
            )
        ],
    )
    initial_rows = build_grading_rows(manifest, raw_file)
    assert len(initial_rows) == 1
    assert initial_rows[0].dedup_group == "pr1:coderabbit"
    assert initial_rows[0].human_label is None

    # Write CSV with blank/whitespace human_label and read back cleanly
    csv_path = tmp_path / "grading_sheet.csv"
    labeled = [
        initial_rows[0].model_copy(
            update={"judge_label": Label.TP, "judge_rationale": "Exact match", "human_label": None}
        )
    ]
    write_grading_sheet_csv(csv_path, labeled)
    raw_csv_text = csv_path.read_text(encoding="utf-8")
    csv_path.write_text(
        raw_csv_text.replace(",pr1:coderabbit", " ,pr1:coderabbit"), encoding="utf-8"
    )

    reloaded = read_grading_sheet_csv(csv_path)
    assert reloaded[0].judge_label is Label.TP
    assert reloaded[0].human_label is None

    # Regenerate preserving existing labels
    merged = build_grading_rows(manifest, raw_file, existing_rows=reloaded)
    assert merged[0].judge_label is Label.TP
    assert merged[0].judge_rationale == "Exact match"


# --- judge.py ---


def test_judge_row_by_row_save_resume_and_agreement(tmp_path: Path) -> None:
    rows = [
        GradingRow(
            row_id="pr1:coderabbit:c1",
            pr_number=1,
            reviewer_name="coderabbit",
            comment_id="c1",
            comment_type=CommentType.INLINE,
            file_path="app/routers/invoices.py",
            line=85,
            target_file="app/routers/invoices.py",
            target_line_start=80,
            target_line_end=90,
            line_proximity_ok=True,
            bug_class=BugClass.INJECTION,
            is_control=False,
            root_cause="SQL interpolation",
            required_fix_concept="Bind params",
            comment_body="SQL injection here.",
            human_label=Label.TP,
            dedup_group="pr1:coderabbit",
        ),
        GradingRow(
            row_id="pr2:coderabbit:c2",
            pr_number=2,
            reviewer_name="coderabbit",
            comment_id="c2",
            comment_type=CommentType.INLINE,
            file_path="app/main.py",
            line=10,
            line_proximity_ok=False,
            bug_class=BugClass.NONE,
            is_control=True,
            comment_body="Looks like a bug!",
            human_label=Label.FP,
            dedup_group="pr2:coderabbit",
        ),
    ]
    csv_path = tmp_path / "grading_sheet.csv"
    json_path = tmp_path / "grading_sheet.json"
    write_grading_sheet_csv(csv_path, rows)

    calls = 0

    def handler_first(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={
                    "model": "z-ai/glm-5.3:free",
                    "choices": [
                        {"message": {"content": '{"label": "TP", "rationale": "Exact SQLi match"}'}}
                    ],
                },
            )
        return httpx.Response(429, text="daily quota hit")

    with _make_mock_client(handler_first, max_retries=0) as client:
        out1 = judge_sheet(sheet_path=csv_path, json_sync=json_path, client=client)

    assert out1["judged"] == 1
    assert out1["remaining"] == 1
    assert out1["rate_limited"] is True

    # Row 1 MUST already be saved to both CSV and JSON mirror
    saved_after_429 = read_grading_sheet_csv(csv_path)
    assert saved_after_429[0].judge_label is Label.TP
    assert saved_after_429[1].judge_label is None
    assert json_path.is_file()

    # Resume judges only row 2 (even if LLM returns TP on control PR, guardrail forces FP).
    def handler_resume(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "z-ai/glm-5.3:free",
                "choices": [{"message": {"content": '{"label": "TP", "rationale": "oops"}'}}],
            },
        )

    with _make_mock_client(handler_resume, max_retries=0) as client:
        out2 = judge_sheet(sheet_path=csv_path, json_sync=json_path, client=client)

    assert out2["skipped"] == 1
    assert out2["judged"] == 1
    assert out2["remaining"] == 0

    final_rows = read_grading_sheet_csv(csv_path)
    assert final_rows[1].judge_label is Label.FP
    agreement = compute_judge_agreement(final_rows, judge_model="z-ai/glm-5.3:free")
    assert agreement.overlap_count == 2
    assert agreement.agreements == 2
    assert agreement.agreement_pct == 100.0


# --- score.py ---


def test_score_precedence_dedup_ignore_style_and_zero_denom() -> None:
    manifest = _sample_manifest()
    rows = [
        # Two TP comments on PR 1 for coderabbit -> deduplicated to 1 TP!
        GradingRow(
            row_id="r1",
            pr_number=1,
            reviewer_name="coderabbit",
            comment_id="c1",
            comment_type=CommentType.INLINE,
            file_path="app/routers/invoices.py",
            line=84,
            line_proximity_ok=True,
            bug_class=BugClass.INJECTION,
            is_control=False,
            comment_body="SQLi #1",
            judge_label=Label.TP,
            dedup_group="pr1:coderabbit",
        ),
        GradingRow(
            row_id="r2",
            pr_number=1,
            reviewer_name="coderabbit",
            comment_id="c2",
            comment_type=CommentType.SUMMARY,
            line_proximity_ok=True,
            bug_class=BugClass.INJECTION,
            is_control=False,
            comment_body="SQLi #2",
            judge_label=Label.TP,
            dedup_group="pr1:coderabbit",
        ),
        # Human override flips judge_label=TP to FP on PR 3
        GradingRow(
            row_id="r3",
            pr_number=3,
            reviewer_name="coderabbit",
            comment_id="c3",
            comment_type=CommentType.INLINE,
            file_path="app/services/wallet.py",
            line=42,
            line_proximity_ok=True,
            bug_class=BugClass.RACE,
            is_control=False,
            comment_body="Vague concurrency note",
            judge_label=Label.TP,
            human_label=Label.FP,
            dedup_group="pr3:coderabbit",
        ),
        # IGNORE_STYLE on control PR must NOT count as FP or control_fpr!
        GradingRow(
            row_id="r4",
            pr_number=2,
            reviewer_name="coderabbit",
            comment_id="c4",
            comment_type=CommentType.INLINE,
            file_path="app/main.py",
            line=10,
            line_proximity_ok=False,
            bug_class=BugClass.NONE,
            is_control=True,
            comment_body="Add docstring",
            judge_label=Label.IGNORE_STYLE,
            dedup_group="pr2:coderabbit",
        ),
    ]

    results = compute_scorecard_results(
        manifest,
        rows,
        extra_reviewers=["coderabbit", "silent-bot"],
    )
    m = results.reviewer_metrics["coderabbit"]
    assert m.tp == 1
    assert m.fp == 1
    assert m.fn == 1  # PR 3 became FN after human override TP->FP
    assert m.ignored_style == 1
    assert m.precision == 0.5
    assert m.recall == 0.5
    assert m.f1 == 0.5
    assert m.control_fpr == 0.0

    pr1_cell = next(e for e in results.pr_matrix if e.pr_number == 1).reviewer_results["coderabbit"]
    assert pr1_cell.verdict is Verdict.TP
    assert pr1_cell.tp_count == 1
    assert pr1_cell.raw_tp_comments == 2

    pr2_cell = next(e for e in results.pr_matrix if e.pr_number == 2).reviewer_results["coderabbit"]
    assert pr2_cell.verdict is Verdict.CLEAN

    # Zero denominator check for reviewer with zero comments
    silent = results.reviewer_metrics["silent-bot"]
    assert silent.precision == 0.0
    assert silent.recall == 0.0
    assert silent.f1 == 0.0
    assert silent.fn == 2


# --- generate_mock_results.py ---


def test_generate_mock_results_distribution_and_schema() -> None:
    results = build_mock_results()
    assert results.is_mock is True
    assert results.total_prs == 34
    assert results.buggy_prs == 28
    assert results.control_prs == 6
    assert set(results.reviewers) == {"coderabbit", "greptile", "baseline-glm-5.3"}

    counts: dict[str, int] = {}
    for entry in results.pr_matrix:
        counts[entry.bug_class.value] = counts.get(entry.bug_class.value, 0) + 1
    assert counts == {
        "injection": 7,
        "broken_auth": 8,
        "race": 6,
        "logic": 7,
        "none": 6,
    }
    assert results.judge_agreement.overlap_count > 0
    assert results.judge_agreement.agreement_pct is not None
    # Round-trip Pydantic strict validation
    assert ScorecardResults.model_validate_json(results.model_dump_json()) == results


# --- verify_pr_suite.py ---


def test_verify_pr_suite_classification_and_restores_main(tmp_path: Path) -> None:
    assert (
        _classify_pytest_output(1, "AssertionError: expected 403", is_control=False)[0]
        == "REPRODUCED_FAIL"
    )
    assert _classify_pytest_output(0, "1 passed", is_control=False)[0] == "UNEXPECTED_PASS"
    assert (
        _classify_pytest_output(2, "ImportError: cannot import app", is_control=False)[0]
        == "INVALID_ERROR"
    )
    assert _classify_pytest_output(0, "2 passed", is_control=True)[0] == "PASS"

    target_dir = tmp_path / "target"
    _init_temp_target_repo(target_dir)
    eval_dir = tmp_path / "eval"
    tests_dir = eval_dir / "tests" / "security"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_pr1.py").write_text("def test_bug():\n    assert False, 'reproduced'\n")
    (tests_dir / "test_pr3.py").write_text("def test_bug():\n    assert True\n")
    manifest_path = eval_dir / "manifests" / "bugs.yaml"
    _write_manifest(manifest_path, _sample_manifest())

    report = verify_pr_suite(
        target_dir=target_dir,
        manifest_path=manifest_path,
        eval_dir=eval_dir,
        pr_numbers={1, 3},
        restore_branch="main",
    )
    assert report["passed"] == 1
    assert report["failed"] == 1
    assert isinstance(SimpleNamespace(**report).results, list)

    # Confirm main branch was restored
    head = subprocess.run(
        ["git", "-C", str(target_dir), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert head == "main"


# --- Phase B verifier regression tests ---


def test_summary_mentions_target_rejects_generic_and_substring_basenames() -> None:
    generic_entry = ManifestEntry(
        pr_number=10,
        branch="feat/generic",
        title="Update helper",
        description_file="specs/pr10.md",
        is_control=False,
        bug_class=BugClass.LOGIC,
        severity=Severity.MEDIUM,
        target_file="app/utils.py",
        target_function="normalize_amount",
        line_range=(10, 20),
        root_cause="Rounding bug",
        required_fix_concept="Use Decimal",
        reproduction_test="tests/security/test_pr10.py",
    )
    assert _summary_mentions_target("See other_utils.py or utils.py", generic_entry) is False
    assert _summary_mentions_target("Issue in app/utils.py", generic_entry) is True
    assert _summary_mentions_target("Issue in normalize_amount", generic_entry) is True

    short_entry = generic_entry.model_copy(
        update={"pr_number": 11, "target_file": "app/a.py", "target_function": "do_work"}
    )
    assert _summary_mentions_target("Refactored beta.py safely", short_entry) is False
    assert _summary_mentions_target("Bug inside a.py", short_entry) is True


def test_secrets_hidden_from_repr_and_network_error_causes() -> None:
    secret = "sk-or-super-secret-value-999"
    cfg = OpenRouterConfig(api_key=secret)
    assert secret not in repr(cfg)

    def failing_openrouter(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed sending header Bearer {secret}")

    with (
        _make_mock_client(failing_openrouter, api_key=secret, max_retries=0) as client,
        pytest.raises(OpenRouterError) as or_exc,
    ):
        client.chat_completion([{"role": "user", "content": "ping"}])

    assert or_exc.value.__cause__ is None
    assert secret not in str(or_exc.value)

    gh_secret = "ghp_super_secret_token_888"

    def failing_github(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed sending token {gh_secret}")

    with (
        httpx.Client(transport=httpx.MockTransport(failing_github)) as hc,
        pytest.raises(RuntimeError) as gh_exc,
    ):
        _fetch_paginated_httpx(
            "repos/owner/repo/pulls/1/comments",
            token=gh_secret,
            http_client=hc,
            max_retries=0,
            sleep_fn=lambda _: None,
        )

    assert gh_exc.value.__cause__ is None
    assert gh_secret not in str(gh_exc.value)


def test_score_f1_uses_exact_counts() -> None:
    precision, recall, f1 = _calc_prf(tp=1, fp=0, fn=6)
    assert precision == 1.0
    assert recall == 0.1429
    assert f1 == 0.25


def test_results_json_written_with_mode_0644(tmp_path: Path) -> None:
    mock_out = tmp_path / "mock_results.json"
    assert generate_mock_results_main(["--output", str(mock_out)]) == 0
    assert stat.S_IMODE(mock_out.stat().st_mode) == 0o644

    manifest_path = tmp_path / "bugs.yaml"
    _write_manifest(manifest_path, _sample_manifest())
    sheet_path = tmp_path / "grading_sheet.csv"
    write_grading_sheet_csv(sheet_path, [])
    score_out = tmp_path / "score_results.json"
    assert (
        score_main(
            [
                "--manifest",
                str(manifest_path),
                "--sheet",
                str(sheet_path),
                "--output",
                str(score_out),
            ]
        )
        == 0
    )
    assert stat.S_IMODE(score_out.stat().st_mode) == 0o644

