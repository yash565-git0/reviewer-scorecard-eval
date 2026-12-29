"""Rate-limit-aware batched PR opener using `gh pr create`."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from eval_harness.grading import atomic_write_json, load_manifest, utc_now_iso
from eval_harness.openrouter import load_env_defaults
from eval_harness.schemas import ManifestEntry

RATE_LIMIT_MARKERS: tuple[str, ...] = (
    "429",
    "403",
    "rate limit",
    "secondary rate limit",
    "too many requests",
    "abuse detection",
    "exceeded a secondary",
)


class GitHubRateLimitError(RuntimeError):
    """Raised when `gh` reports HTTP 403/429 or secondary rate limiting."""


def parse_pr_numbers_arg(values: list[str] | None) -> set[int] | None:
    """Parse optional PR number subset from `--pr-numbers 1,2,3` or `--pr-numbers 1 2`."""
    if not values:
        return None
    result: set[int] = set()
    for raw in values:
        for token in raw.split(","):
            token = token.strip()
            if not token:
                continue
            num = int(token)
            if num < 1:
                raise ValueError(f"PR number must be >= 1, got {num}")
            result.add(num)
    return result or None


def is_rate_limit_error(text: str) -> bool:
    lower = text.lower()
    return any(marker in lower for marker in RATE_LIMIT_MARKERS)


def resolve_description_file(description_file: str, manifest_path: Path) -> Path:
    """Resolve `description_file` relative to cwd, repo root, or manifest directory."""
    candidate = Path(description_file)
    if candidate.is_absolute() and candidate.is_file():
        return candidate
    for base in (Path.cwd(), manifest_path.resolve().parent.parent, manifest_path.resolve().parent):
        resolved = base / description_file
        if resolved.is_file():
            return resolved
    return manifest_path.resolve().parent.parent / description_file


def extract_github_pr_number(url_or_output: str) -> int:
    """Extract GitHub PR number from `gh pr create` stdout URL (e.g. `.../pull/42`)."""
    match = re.search(r"/pull/(\d+)\b", url_or_output)
    if not match:
        raise ValueError(f"Could not parse GitHub PR number from output: {url_or_output!r}")
    return int(match.group(1))


def load_pr_state(state_file: Path) -> dict[str, Any]:
    """Load resumable PR creation state mapping manifest PR numbers to GitHub PR numbers."""
    if not state_file.is_file():
        return {
            "schema_version": "1.0",
            "repo": None,
            "base": "main",
            "updated_at": None,
            "manifest_to_github": {},
            "prs": {},
        }
    data = json.loads(state_file.read_text(encoding="utf-8"))
    data.setdefault("schema_version", "1.0")
    data.setdefault("manifest_to_github", {})
    data.setdefault("prs", {})
    return data


def save_pr_state(state_file: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = utc_now_iso()
    atomic_write_json(state_file, state)


def create_pr_via_gh(
    *,
    repo: str,
    base: str,
    entry: ManifestEntry,
    body_file: Path,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[int, str]:
    """Invoke `gh pr create` and return `(github_pr_number, pr_url)`."""
    cmd = [
        "gh",
        "pr",
        "create",
        "--repo",
        repo,
        "--base",
        base,
        "--head",
        entry.branch,
        "--title",
        entry.title,
        "--body-file",
        str(body_file),
    ]
    proc = runner(cmd, capture_output=True, text=True, check=False)
    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
    if proc.returncode != 0:
        if is_rate_limit_error(combined):
            raise GitHubRateLimitError(
                f"GitHub rate limit hit creating manifest PR #{entry.pr_number} "
                f"({entry.branch}): {combined}"
            )
        raise RuntimeError(
            f"gh pr create failed for manifest PR #{entry.pr_number} ({entry.branch}): {combined}"
        )

    pr_url = (proc.stdout or "").strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
    gh_number = extract_github_pr_number(combined)
    return gh_number, pr_url


def open_prs_batched(
    *,
    manifest_path: Path,
    repo: str,
    base: str = "main",
    batch_size: int = 1,
    delay_seconds: int = 3600,
    state_file: Path = Path("data/pr_state.json"),
    pr_numbers: set[int] | None = None,
    dry_run: bool = False,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Open PRs from manifest in rate-limit-aware batches with resumable state."""
    if batch_size < 1:
        raise ValueError(f"batch_size must be >= 1, got {batch_size}")
    if delay_seconds < 0:
        raise ValueError(f"delay_seconds must be >= 0, got {delay_seconds}")

    manifest = load_manifest(manifest_path)
    state = load_pr_state(state_file)
    state["repo"] = repo
    state["base"] = base
    mapping: dict[str, int] = state["manifest_to_github"]
    prs_record: dict[str, Any] = state["prs"]

    candidates = [
        entry
        for entry in sorted(manifest.prs, key=lambda e: e.pr_number)
        if pr_numbers is None or entry.pr_number in pr_numbers
    ]

    created_this_run: list[int] = []
    skipped_existing: list[int] = []
    rate_limited = False
    error_message: str | None = None

    pending: list[ManifestEntry] = []
    for entry in candidates:
        key = str(entry.pr_number)
        if key in mapping:
            skipped_existing.append(entry.pr_number)
        else:
            pending.append(entry)

    total_pending = len(pending)
    for idx, entry in enumerate(pending):
        body_path = resolve_description_file(entry.description_file, manifest_path)
        if not body_path.is_file():
            error_message = f"Description file missing for PR #{entry.pr_number}: {body_path}"
            print(f"Error: {error_message}", file=sys.stderr)
            break

        if dry_run:
            print(
                f"[DRY-RUN] Would open manifest PR #{entry.pr_number} "
                f"branch={entry.branch} base={base} title={entry.title!r} "
                f"body_file={body_path}"
            )
            created_this_run.append(entry.pr_number)
        else:
            try:
                gh_number, pr_url = create_pr_via_gh(
                    repo=repo,
                    base=base,
                    entry=entry,
                    body_file=body_path,
                    runner=runner,
                )
            except GitHubRateLimitError as exc:
                rate_limited = True
                error_message = str(exc)
                print(f"Rate limit reached: {error_message}", file=sys.stderr)
                save_pr_state(state_file, state)
                break
            except Exception as exc:
                error_message = str(exc)
                print(f"Error creating PR #{entry.pr_number}: {error_message}", file=sys.stderr)
                save_pr_state(state_file, state)
                break

            key = str(entry.pr_number)
            mapping[key] = gh_number
            prs_record[key] = {
                "manifest_pr_number": entry.pr_number,
                "github_pr_number": gh_number,
                "branch": entry.branch,
                "title": entry.title,
                "url": pr_url,
                "created_at": utc_now_iso(),
            }
            save_pr_state(state_file, state)
            created_this_run.append(entry.pr_number)
            print(
                f"Opened manifest PR #{entry.pr_number} -> GitHub PR #{gh_number} "
                f"({pr_url or entry.branch})"
            )

        is_last = idx == total_pending - 1
        batch_boundary = (idx + 1) % batch_size == 0
        if not is_last and batch_boundary and delay_seconds > 0:
            if dry_run:
                print(f"[DRY-RUN] Would sleep {delay_seconds}s before next batch.")
            else:
                print(f"Batch complete ({batch_size} PR(s)). Sleeping {delay_seconds}s...")
                sleep_fn(delay_seconds)

    remaining = [
        entry.pr_number
        for entry in pending
        if str(entry.pr_number) not in mapping and entry.pr_number not in created_this_run
    ]

    if rate_limited:
        print(
            f"\nStopped gracefully after rate limit. Created={len(created_this_run)}, "
            f"skipped={len(skipped_existing)}, remaining={len(remaining)}.\n"
            f"State saved to {state_file}. Resume with:\n"
            f"  python -m eval_harness.open_prs --repo {repo} --state-file {state_file} "
            f"--batch-size {batch_size} --delay-seconds {delay_seconds}"
        )

    return {
        "created": created_this_run,
        "skipped": skipped_existing,
        "remaining": remaining,
        "rate_limited": rate_limited,
        "error": error_message,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Open PRs from manifests/bugs.yaml in rate-limit-aware batches via `gh`."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("manifests/bugs.yaml"),
        help="Path to ground-truth bug manifest YAML/JSON.",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=None,
        help="Target GitHub repo (owner/name). Defaults to GITHUB_TARGET_REPO from .env.",
    )
    parser.add_argument(
        "--base",
        type=str,
        default="main",
        help="Base branch name (default: main).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1,
        help="Number of PRs to open per batch (default: 1 for CodeRabbit free tier).",
    )
    parser.add_argument(
        "--delay-seconds",
        type=int,
        default=3600,
        help="Delay in seconds between batches (default: 3600).",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=Path("data/pr_state.json"),
        help="Resumable PR state mapping file (default: data/pr_state.json).",
    )
    parser.add_argument(
        "--pr-numbers",
        nargs="+",
        default=None,
        help="Optional subset of manifest PR numbers (e.g., 1,2,3 or 1 2 3).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned gh pr create calls without creating PRs or modifying state.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_env_defaults()
    args = build_parser().parse_args(argv)

    repo = (args.repo or os.getenv("GITHUB_TARGET_REPO", "")).strip()
    if not repo:
        print(
            "Error: --repo is required (or set GITHUB_TARGET_REPO in .env).",
            file=sys.stderr,
        )
        return 2
    if not args.manifest.is_file():
        print(f"Error: manifest not found: {args.manifest}", file=sys.stderr)
        return 2

    pr_numbers = parse_pr_numbers_arg(args.pr_numbers)
    summary = open_prs_batched(
        manifest_path=args.manifest,
        repo=repo,
        base=args.base,
        batch_size=args.batch_size,
        delay_seconds=args.delay_seconds,
        state_file=args.state_file,
        pr_numbers=pr_numbers,
        dry_run=args.dry_run,
    )

    if summary["rate_limited"]:
        return 1
    if summary["error"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
