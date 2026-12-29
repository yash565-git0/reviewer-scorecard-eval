"""Diff-only LLM baseline code reviewer (Reviewer #3) using OpenRouter."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from eval_harness.grading import (
    atomic_write_json,
    load_manifest,
    load_raw_comments,
    save_raw_comments,
    utc_now_iso,
)
from eval_harness.open_prs import parse_pr_numbers_arg
from eval_harness.openrouter import (
    DEFAULT_MODEL,
    OpenRouterClient,
    OpenRouterConfig,
    OpenRouterError,
    RateLimitError,
    load_env_defaults,
    parse_json_object,
)
from eval_harness.schemas import CommentType, RawComment, RawCommentsFile

DEFAULT_REVIEWER_NAME = "baseline-glm-5.3"

BASELINE_SYSTEM_PROMPT = """You are a senior security and backend engineer reviewing one PR diff.
You ONLY see the unified diff (no full repository context).
Report genuine bugs, security issues, authorization defects, concurrency/race conditions, or logic
errors visible in the diff.
Do NOT nitpick formatting, docstrings, naming, or minor style.

Respond strictly with a JSON object of the form:
{
  "findings": [
    {
      "file_path": "relative/path.py",
      "line": 42,
      "severity": "high",
      "comment": "Clear explanation of the defect and how to fix it."
    }
  ]
}
If there are no real defects, return {"findings": []}.
"""


def get_branch_diff(target_dir: Path, base: str, branch: str) -> str:
    """Run `git diff <base>..<branch>` in `target_dir` without whole-repo context."""
    proc = subprocess.run(
        ["git", "-C", str(target_dir), "diff", f"{base}..{branch}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(f"git diff {base}..{branch} failed in {target_dir}: {stderr}")
    return proc.stdout


def _load_baseline_state(state_file: Path) -> dict[str, Any]:
    if not state_file.is_file():
        return {"schema_version": "1.0", "reviewed_by": {}}
    data = json.loads(state_file.read_text(encoding="utf-8"))
    data.setdefault("schema_version", "1.0")
    data.setdefault("reviewed_by", {})
    return data


def _save_baseline_state(state_file: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = utc_now_iso()
    atomic_write_json(state_file, state)


def _findings_to_comments(
    *,
    findings: list[dict[str, Any]],
    pr_number: int,
    reviewer_name: str,
    model: str,
    diff_bytes: int,
) -> list[RawComment]:
    comments: list[RawComment] = []
    timestamp = utc_now_iso()
    for idx, finding in enumerate(findings, start=1):
        if not isinstance(finding, dict):
            continue
        body = str(finding.get("comment") or "").strip()
        if not body:
            continue
        raw_line = finding.get("line")
        line: int | None = None
        if isinstance(raw_line, int) and raw_line >= 1:
            line = raw_line
        elif (
            isinstance(raw_line, str) and raw_line.strip().isdigit() and int(raw_line.strip()) >= 1
        ):
            line = int(raw_line.strip())
        file_path_raw = finding.get("file_path")
        file_path = str(file_path_raw).strip() if file_path_raw else None
        if file_path == "":
            file_path = None
        comment_type = (
            CommentType.INLINE if (file_path and line is not None) else CommentType.SUMMARY
        )
        comments.append(
            RawComment(
                comment_id=f"baseline:{reviewer_name}:pr{pr_number}:{idx}",
                pr_number=pr_number,
                reviewer_name=reviewer_name,
                reviewer_login=reviewer_name,
                comment_type=comment_type,
                file_path=file_path,
                line=line,
                body=body,
                created_at=timestamp,
                is_bot=True,
                raw_metadata={
                    "source": "baseline",
                    "model": model,
                    "severity": finding.get("severity"),
                    "diff_bytes": diff_bytes,
                },
            )
        )
    return comments


def _build_user_prompt(title: str, diff_text: str, *, max_diff_chars: int = 24000) -> str:
    clipped = diff_text
    if len(clipped) > max_diff_chars:
        clipped = clipped[:max_diff_chars] + "\n\n... [diff truncated] ..."
    return f"Pull Request Title: {title}\n\nUnified Diff:\n```diff\n{clipped}\n```"


def run_baseline_reviewer(
    *,
    target_dir: Path,
    manifest_path: Path = Path("manifests/bugs.yaml"),
    output_path: Path = Path("data/raw_comments.json"),
    state_file: Path | None = None,
    reviewer_name: str = DEFAULT_REVIEWER_NAME,
    base: str = "main",
    model_override: str | None = None,
    pr_numbers: set[int] | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    re_review: bool = False,
    client: OpenRouterClient | None = None,
) -> dict[str, Any]:
    """Run diff-only LLM baseline reviewer PR-by-PR with resumable persistence."""
    manifest = load_manifest(manifest_path)
    effective_state_file = state_file or (output_path.parent / "baseline_state.json")

    if output_path.is_file():
        container = load_raw_comments(output_path)
    else:
        container = RawCommentsFile(
            repo=None, fetched_at=utc_now_iso(), prs_fetched=[], comments=[]
        )

    state = _load_baseline_state(effective_state_file)
    reviewed_set: set[int] = {int(x) for x in state["reviewed_by"].get(reviewer_name, [])}
    reviewed_set.update(c.pr_number for c in container.comments if c.reviewer_name == reviewer_name)

    entries = [
        e
        for e in sorted(manifest.prs, key=lambda entry: entry.pr_number)
        if pr_numbers is None or e.pr_number in pr_numbers
    ]

    owns_client = False
    active_client = client
    model_name = model_override or DEFAULT_MODEL

    if not dry_run and active_client is None:
        config = OpenRouterConfig.from_env(
            model_env_var="BASELINE_MODEL",
            model_override=model_override,
            require_api_key=True,
        )
        model_name = config.model
        active_client = OpenRouterClient(config)
        owns_client = True
    elif active_client is not None:
        model_name = active_client.config.model

    reviewed_this_run = 0
    skipped = 0
    added_comments = 0
    rate_limited = False
    error_message: str | None = None
    remaining: list[int] = []

    try:
        for entry in entries:
            if not re_review and entry.pr_number in reviewed_set:
                skipped += 1
                continue
            if limit is not None and reviewed_this_run >= limit:
                remaining.append(entry.pr_number)
                continue

            try:
                diff_text = get_branch_diff(target_dir, base, entry.branch)
            except Exception as exc:
                error_message = str(exc)
                print(
                    f"Error extracting diff for PR #{entry.pr_number}: {error_message}",
                    file=sys.stderr,
                )
                remaining.append(entry.pr_number)
                break

            if dry_run:
                print(
                    f"[DRY-RUN] Would review PR #{entry.pr_number} ({entry.branch}) "
                    f"diff_bytes={len(diff_text.encode('utf-8'))} model={model_name} "
                    f"reviewer={reviewer_name}"
                )
                reviewed_this_run += 1
                continue

            assert active_client is not None
            messages = [
                {"role": "system", "content": BASELINE_SYSTEM_PROMPT},
                {"role": "user", "content": _build_user_prompt(entry.title, diff_text)},
            ]
            try:
                completion = active_client.chat_completion(messages, temperature=0.0)
                parsed = parse_json_object(completion.content)
                findings = parsed.get("findings", [])
                if not isinstance(findings, list):
                    findings = []
            except RateLimitError as exc:
                rate_limited = True
                error_message = str(exc)
                remaining.append(entry.pr_number)
                print(
                    f"OpenRouter rate limit reached on PR #{entry.pr_number}: {error_message}",
                    file=sys.stderr,
                )
                break
            except (OpenRouterError, ValueError, json.JSONDecodeError) as exc:
                error_message = str(exc)
                remaining.append(entry.pr_number)
                print(
                    f"Error reviewing PR #{entry.pr_number}: {error_message}",
                    file=sys.stderr,
                )
                break

            pr_comments = _findings_to_comments(
                findings=findings,
                pr_number=entry.pr_number,
                reviewer_name=reviewer_name,
                model=completion.model,
                diff_bytes=len(diff_text.encode("utf-8")),
            )

            # Replace prior comments from this baseline reviewer on this PR when re-reviewing.
            container.comments = [
                c
                for c in container.comments
                if not (c.pr_number == entry.pr_number and c.reviewer_name == reviewer_name)
            ]
            container.comments.extend(pr_comments)
            container.comments.sort(key=lambda c: (c.pr_number, c.reviewer_name, c.comment_id))
            container.fetched_at = utc_now_iso()
            save_raw_comments(output_path, container)

            reviewed_set.add(entry.pr_number)
            state["reviewed_by"][reviewer_name] = sorted(reviewed_set)
            _save_baseline_state(effective_state_file, state)

            reviewed_this_run += 1
            added_comments += len(pr_comments)
            print(
                f"Reviewed PR #{entry.pr_number} ({entry.branch}) -> {len(pr_comments)} finding(s)."
            )
    finally:
        if owns_client and active_client is not None:
            active_client.close()

    unreviewed = [e.pr_number for e in entries if e.pr_number not in reviewed_set and not dry_run]
    if rate_limited:
        print(
            f"\nStopped gracefully on HTTP 429 rate limit. "
            f"Reviewed this run={reviewed_this_run}, skipped={skipped}, "
            f"remaining={len(unreviewed)}.\n"
            f"All completed PRs saved to {output_path}. Resume with:\n"
            f"  python -m eval_harness.baseline_reviewer --target-dir {target_dir} "
            f"--output {output_path} --reviewer-name {reviewer_name}"
        )

    return {
        "reviewed": reviewed_this_run,
        "skipped": skipped,
        "added_comments": added_comments,
        "remaining": unreviewed if not dry_run else [],
        "rate_limited": rate_limited,
        "error": error_message,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run diff-only LLM baseline reviewer via OpenRouter."
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=Path("../reviewer-scorecard-target"),
        help="Path to target git repository (default: ../reviewer-scorecard-target).",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("manifests/bugs.yaml"),
        help="Path to ground-truth bug manifest (default: manifests/bugs.yaml).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/raw_comments.json"),
        help="Path to output raw_comments.json (default: data/raw_comments.json).",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="Sidecar state file tracking reviewed PRs including 0-finding PRs.",
    )
    parser.add_argument(
        "--reviewer-name",
        type=str,
        default=DEFAULT_REVIEWER_NAME,
        help=f"Reviewer identifier (default: {DEFAULT_REVIEWER_NAME}).",
    )
    parser.add_argument(
        "--base",
        type=str,
        default="main",
        help="Base git ref for diff (default: main).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Override BASELINE_MODEL from .env.",
    )
    parser.add_argument(
        "--pr-numbers",
        nargs="+",
        default=None,
        help="Optional subset of manifest PR numbers.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum PRs to review in this run.",
    )
    parser.add_argument(
        "--re-review",
        action="store_true",
        help="Re-review PRs already recorded for this reviewer.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute diffs and print planned reviews without calling OpenRouter.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_env_defaults()
    args = build_parser().parse_args(argv)
    if not args.manifest.is_file():
        print(f"Error: manifest not found: {args.manifest}", file=sys.stderr)
        return 2
    if not args.target_dir.is_dir():
        print(f"Error: target-dir not found: {args.target_dir}", file=sys.stderr)
        return 2

    pr_numbers = parse_pr_numbers_arg(args.pr_numbers)
    summary = run_baseline_reviewer(
        target_dir=args.target_dir,
        manifest_path=args.manifest,
        output_path=args.output,
        state_file=args.state_file,
        reviewer_name=args.reviewer_name,
        base=args.base,
        model_override=args.model,
        pr_numbers=pr_numbers,
        limit=args.limit,
        dry_run=args.dry_run,
        re_review=args.re_review,
    )
    if summary["rate_limited"] or summary["error"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
