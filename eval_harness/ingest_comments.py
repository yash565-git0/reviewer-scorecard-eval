"""Fetch PR inline comments, review bodies, and summary comments into data/raw_comments.json."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from eval_harness.grading import load_manifest, load_raw_comments, save_raw_comments, utc_now_iso
from eval_harness.open_prs import (
    GitHubRateLimitError,
    is_rate_limit_error,
    load_pr_state,
    parse_pr_numbers_arg,
)
from eval_harness.openrouter import load_env_defaults, redact_secret
from eval_harness.schemas import CommentType, RawComment, RawCommentsFile

DEFAULT_BOT_MAP: dict[str, str] = {
    "coderabbitai[bot]": "coderabbit",
    "coderabbitai": "coderabbit",
    "greptile-apps[bot]": "greptile",
    "greptile-apps": "greptile",
    "greptile[bot]": "greptile",
    "pr-agent[bot]": "pr-agent",
    "qodo-merge-pro[bot]": "qodo-merge",
    "codiumai-pr-agent[bot]": "pr-agent",
    "copilot-pull-request-reviewer[bot]": "copilot",
    "github-actions[bot]": "github-actions",
}


def normalize_reviewer_login(
    login: str | None,
    *,
    is_bot: bool,
    reviewer_map: dict[str, str],
) -> tuple[str | None, bool]:
    """Map a GitHub login to a canonical reviewer name, or return None if excluded."""
    if not login:
        return None, False
    lower = login.strip().lower()
    if lower in reviewer_map:
        return reviewer_map[lower], True
    if is_bot or lower.endswith("[bot]"):
        cleaned = lower.removesuffix("[bot]").strip()
        return cleaned or lower, True
    return None, False


def _load_reviewer_map(
    map_file: Path | None,
    inline_pairs: list[str] | None,
) -> dict[str, str]:
    mapping = dict(DEFAULT_BOT_MAP)
    if map_file is not None:
        raw = json.loads(map_file.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"--reviewer-map must contain a JSON object: {map_file}")
        for k, v in raw.items():
            mapping[str(k).strip().lower()] = str(v).strip()
    if inline_pairs:
        for pair in inline_pairs:
            if "=" not in pair:
                raise ValueError(f"Invalid --map entry {pair!r}; expected login=name")
            k, v = pair.split("=", 1)
            mapping[k.strip().lower()] = v.strip()
    return mapping


def _is_github_comment(comment: RawComment) -> bool:
    source = comment.raw_metadata.get("source")
    if source == "github":
        return True
    if source is not None and source != "github":
        return False
    if comment.comment_id.startswith("baseline:"):
        return False
    return comment.comment_id.startswith("gh:")


def _fetch_paginated_gh_api(
    endpoint: str,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    max_retries: int = 3,
    backoff_base: float = 2.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    cmd = ["gh", "api", "--paginate", "--slurp", endpoint]
    last_error = ""
    for attempt in range(max_retries + 1):
        proc = runner(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            raw = (proc.stdout or "").strip()
            if not raw:
                return []
            data = json.loads(raw)
            if isinstance(data, list) and data and isinstance(data[0], list):
                items: list[dict[str, Any]] = []
                for page in data:
                    items.extend(item for item in page if isinstance(item, dict))
                return items
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
            return [data] if isinstance(data, dict) else []

        combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
        last_error = combined
        if is_rate_limit_error(combined):
            if attempt < max_retries:
                sleep_fn(backoff_base * (2**attempt))
                continue
            raise GitHubRateLimitError(f"GitHub API rate limit on {endpoint}: {combined}")
        if attempt < max_retries and any(code in combined for code in ("502", "503", "504", "500")):
            sleep_fn(backoff_base * (2**attempt))
            continue
        raise RuntimeError(f"gh api failed on {endpoint}: {combined}")

    raise RuntimeError(f"gh api exhausted retries on {endpoint}: {last_error}")


def _fetch_paginated_httpx(
    endpoint: str,
    *,
    token: str | None,
    http_client: httpx.Client | None = None,
    max_retries: int = 3,
    backoff_base: float = 2.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    url = f"https://api.github.com/{endpoint.lstrip('/')}"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=30.0)
    results: list[dict[str, Any]] = []
    page = 1
    try:
        while True:
            for attempt in range(max_retries + 1):
                try:
                    resp = client.get(url, headers=headers, params={"per_page": 100, "page": page})
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    if attempt < max_retries:
                        sleep_fn(backoff_base * (2**attempt))
                        continue
                    safe_msg = redact_secret(str(exc), token)
                    raise RuntimeError(f"GitHub HTTP error on {endpoint}: {safe_msg}") from None

                if resp.status_code == 200:
                    payload = resp.json()
                    if not isinstance(payload, list) or not payload:
                        return results
                    results.extend(item for item in payload if isinstance(item, dict))
                    if len(payload) < 100:
                        return results
                    page += 1
                    break

                body_snippet = redact_secret(resp.text[:300], token)
                if resp.status_code in (403, 429) and (
                    resp.status_code == 429
                    or resp.headers.get("X-RateLimit-Remaining") == "0"
                    or is_rate_limit_error(body_snippet)
                ):
                    if attempt < max_retries:
                        retry_after = resp.headers.get("Retry-After")
                        delay = (
                            float(retry_after)
                            if retry_after and retry_after.isdigit()
                            else backoff_base * (2**attempt)
                        )
                        sleep_fn(min(delay, 60.0))
                        continue
                    raise GitHubRateLimitError(
                        f"GitHub HTTP {resp.status_code} rate limit on {endpoint}: {body_snippet}"
                    )

                if resp.status_code >= 500 and attempt < max_retries:
                    sleep_fn(backoff_base * (2**attempt))
                    continue

                raise RuntimeError(
                    f"GitHub HTTP {resp.status_code} error on {endpoint}: {body_snippet}"
                )
    finally:
        if owns_client:
            client.close()


def _convert_github_items(
    *,
    manifest_pr_number: int,
    github_pr_number: int,
    inline_comments: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    issue_comments: list[dict[str, Any]],
    reviewer_map: dict[str, str],
    include_humans: bool,
) -> list[RawComment]:
    normalized: list[RawComment] = []

    def _resolve(user: dict[str, Any] | None) -> tuple[str | None, str | None, bool]:
        if not isinstance(user, dict):
            return None, None, False
        login = user.get("login")
        user_type = str(user.get("type") or "")
        is_bot = user_type.lower() == "bot" or str(login or "").lower().endswith("[bot]")
        canonical, matched_bot = normalize_reviewer_login(
            login,
            is_bot=is_bot,
            reviewer_map=reviewer_map,
        )
        if canonical is not None:
            return canonical, str(login), matched_bot
        if include_humans and login:
            return str(login).strip().lower(), str(login), False
        return None, str(login) if login else None, False

    for item in inline_comments:
        reviewer_name, login, is_bot = _resolve(item.get("user"))
        body = str(item.get("body") or "").strip()
        if not reviewer_name or not body:
            continue
        raw_line = item.get("line") or item.get("original_line")
        raw_start = item.get("start_line") or item.get("original_start_line")
        line = int(raw_line) if isinstance(raw_line, int) and raw_line >= 1 else None
        start_line = int(raw_start) if isinstance(raw_start, int) and raw_start >= 1 else None
        if line is None:
            start_line = None
        reply_to = item.get("in_reply_to_id")
        normalized.append(
            RawComment(
                comment_id=f"gh:inline:{item['id']}",
                pr_number=manifest_pr_number,
                reviewer_name=reviewer_name,
                reviewer_login=login,
                comment_type=CommentType.INLINE,
                file_path=item.get("path"),
                line=line,
                start_line=start_line,
                body=body,
                url=item.get("html_url"),
                created_at=item.get("created_at"),
                in_reply_to_id=str(reply_to) if reply_to is not None else None,
                is_bot=is_bot,
                raw_metadata={
                    "source": "github",
                    "endpoint": "pulls/comments",
                    "github_pr_number": github_pr_number,
                    "github_comment_id": item["id"],
                },
            )
        )

    for item in reviews:
        reviewer_name, login, is_bot = _resolve(item.get("user"))
        body = str(item.get("body") or "").strip()
        if not reviewer_name or not body:
            continue
        normalized.append(
            RawComment(
                comment_id=f"gh:review:{item['id']}",
                pr_number=manifest_pr_number,
                reviewer_name=reviewer_name,
                reviewer_login=login,
                comment_type=CommentType.REVIEW,
                file_path=None,
                line=None,
                body=body,
                url=item.get("html_url"),
                created_at=item.get("submitted_at") or item.get("created_at"),
                is_bot=is_bot,
                raw_metadata={
                    "source": "github",
                    "endpoint": "pulls/reviews",
                    "github_pr_number": github_pr_number,
                    "github_review_id": item["id"],
                    "state": item.get("state"),
                },
            )
        )

    for item in issue_comments:
        reviewer_name, login, is_bot = _resolve(item.get("user"))
        body = str(item.get("body") or "").strip()
        if not reviewer_name or not body:
            continue
        normalized.append(
            RawComment(
                comment_id=f"gh:issue:{item['id']}",
                pr_number=manifest_pr_number,
                reviewer_name=reviewer_name,
                reviewer_login=login,
                comment_type=CommentType.SUMMARY,
                file_path=None,
                line=None,
                body=body,
                url=item.get("html_url"),
                created_at=item.get("created_at"),
                is_bot=is_bot,
                raw_metadata={
                    "source": "github",
                    "endpoint": "issues/comments",
                    "github_pr_number": github_pr_number,
                    "github_comment_id": item["id"],
                },
            )
        )

    return normalized


def _resolve_pr_targets(
    *,
    state_file: Path,
    manifest_path: Path | None,
    pr_numbers: set[int] | None,
) -> list[tuple[int, int]]:
    """Return list of `(manifest_pr_number, github_pr_number)` pairs to fetch."""
    pairs: list[tuple[int, int]] = []
    if state_file.is_file():
        state = load_pr_state(state_file)
        mapping = state.get("manifest_to_github", {})
        for m_str, gh_num in sorted(mapping.items(), key=lambda kv: int(kv[0])):
            m_num = int(m_str)
            if pr_numbers is None or m_num in pr_numbers:
                pairs.append((m_num, int(gh_num)))
        return pairs

    if pr_numbers is not None:
        return [(n, n) for n in sorted(pr_numbers)]

    if manifest_path is not None and manifest_path.is_file():
        manifest = load_manifest(manifest_path)
        return [(e.pr_number, e.pr_number) for e in sorted(manifest.prs, key=lambda e: e.pr_number)]

    return []


def _merge_pr_comments(
    existing_comments: list[RawComment],
    new_pr_comments: list[RawComment],
    *,
    manifest_pr_number: int,
) -> list[RawComment]:
    """Replace GitHub comments for `manifest_pr_number` while preserving non-GitHub reviewers."""
    kept: list[RawComment] = []
    for comment in existing_comments:
        if comment.pr_number == manifest_pr_number and _is_github_comment(comment):
            continue
        kept.append(comment)

    seen = {(c.pr_number, c.reviewer_name, c.comment_id) for c in kept}
    for comment in new_pr_comments:
        key = (comment.pr_number, comment.reviewer_name, comment.comment_id)
        if key not in seen:
            seen.add(key)
            kept.append(comment)

    kept.sort(key=lambda c: (c.pr_number, c.reviewer_name, c.comment_id))
    return kept


def ingest_comments(
    *,
    repo: str,
    state_file: Path = Path("data/pr_state.json"),
    manifest_path: Path | None = Path("manifests/bugs.yaml"),
    output_path: Path = Path("data/raw_comments.json"),
    pr_numbers: set[int] | None = None,
    resume: bool = False,
    dry_run: bool = False,
    reviewer_map: dict[str, str] | None = None,
    include_humans: bool = False,
    use_httpx: bool = False,
    github_token: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    http_client: httpx.Client | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Fetch PR comments from GitHub and merge cleanly into `data/raw_comments.json`."""
    effective_map = reviewer_map if reviewer_map is not None else dict(DEFAULT_BOT_MAP)
    targets = _resolve_pr_targets(
        state_file=state_file,
        manifest_path=manifest_path,
        pr_numbers=pr_numbers,
    )

    if output_path.is_file():
        container = load_raw_comments(output_path)
        container.repo = repo
    else:
        container = RawCommentsFile(
            repo=repo, fetched_at=utc_now_iso(), prs_fetched=[], comments=[]
        )

    already_fetched = set(container.prs_fetched)
    prefer_httpx = use_httpx or shutil.which("gh") is None
    token = (
        github_token if github_token is not None else os.getenv("GITHUB_TOKEN", "").strip() or None
    )

    def fetch_endpoint(endpoint: str) -> list[dict[str, Any]]:
        if prefer_httpx:
            return _fetch_paginated_httpx(
                endpoint,
                token=token,
                http_client=http_client,
                sleep_fn=sleep_fn,
            )
        return _fetch_paginated_gh_api(endpoint, runner=runner, sleep_fn=sleep_fn)

    fetched_count = 0
    skipped_count = 0
    added_comments = 0
    rate_limited = False
    error_message: str | None = None

    for manifest_pr, gh_pr in targets:
        if resume and manifest_pr in already_fetched:
            skipped_count += 1
            continue

        if dry_run:
            print(
                f"[DRY-RUN] Would fetch comments for manifest PR #{manifest_pr} "
                f"(GitHub PR #{gh_pr}) via {'httpx' if prefer_httpx else 'gh api'}"
            )
            fetched_count += 1
            continue

        try:
            inline = fetch_endpoint(f"repos/{repo}/pulls/{gh_pr}/comments")
            reviews = fetch_endpoint(f"repos/{repo}/pulls/{gh_pr}/reviews")
            issue = fetch_endpoint(f"repos/{repo}/issues/{gh_pr}/comments")
        except GitHubRateLimitError as exc:
            rate_limited = True
            error_message = str(exc)
            print(
                f"Rate limit hit while fetching PR #{manifest_pr}: {error_message}", file=sys.stderr
            )
            save_raw_comments(output_path, container)
            break
        except Exception as exc:
            error_message = str(exc)
            print(f"Error fetching PR #{manifest_pr}: {error_message}", file=sys.stderr)
            save_raw_comments(output_path, container)
            break

        pr_comments = _convert_github_items(
            manifest_pr_number=manifest_pr,
            github_pr_number=gh_pr,
            inline_comments=inline,
            reviews=reviews,
            issue_comments=issue,
            reviewer_map=effective_map,
            include_humans=include_humans,
        )
        container.comments = _merge_pr_comments(
            container.comments,
            pr_comments,
            manifest_pr_number=manifest_pr,
        )
        already_fetched.add(manifest_pr)
        container.prs_fetched = sorted(already_fetched)
        container.fetched_at = utc_now_iso()
        save_raw_comments(output_path, container)

        fetched_count += 1
        added_comments += len(pr_comments)
        print(f"Fetched PR #{manifest_pr} (GH #{gh_pr}): {len(pr_comments)} bot/mapped comment(s).")

    remaining = [m for m, _ in targets if m not in already_fetched]
    if rate_limited:
        print(
            f"\nStopped gracefully on rate limit. Saved progress to {output_path}. "
            f"Remaining PRs: {len(remaining)}.\n"
            f"Resume with:\n"
            f"  python -m eval_harness.ingest_comments --repo {repo} "
            f"--output {output_path} --resume"
        )

    return {
        "fetched_prs": fetched_count,
        "skipped_prs": skipped_count,
        "comments_fetched": added_comments,
        "total_comments": len(container.comments),
        "remaining_prs": remaining,
        "rate_limited": rate_limited,
        "error": error_message,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ingest GitHub PR review comments into data/raw_comments.json."
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=None,
        help="Target GitHub repo (owner/name). Defaults to GITHUB_TARGET_REPO from .env.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("manifests/bugs.yaml"),
        help="Optional manifest path used when pr_state.json does not exist.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=Path("data/pr_state.json"),
        help="Manifest-to-GitHub PR mapping file (default: data/pr_state.json).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/raw_comments.json"),
        help="Output path for normalized comments JSON (default: data/raw_comments.json).",
    )
    parser.add_argument(
        "--pr-numbers",
        nargs="+",
        default=None,
        help="Optional subset of manifest PR numbers.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip PRs already listed in prs_fetched.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print PRs that would be fetched without calling GitHub or writing files.",
    )
    parser.add_argument(
        "--reviewer-map",
        type=Path,
        default=None,
        help="Optional JSON file mapping GitHub logins to canonical reviewer names.",
    )
    parser.add_argument(
        "--map",
        action="append",
        dest="inline_maps",
        default=None,
        help="Inline login=reviewer_name mapping (repeatable).",
    )
    parser.add_argument(
        "--include-humans",
        action="store_true",
        help="Also ingest non-bot human comments (disabled by default).",
    )
    parser.add_argument(
        "--use-httpx",
        action="store_true",
        help="Use httpx REST client with GITHUB_TOKEN instead of `gh api`.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_env_defaults()
    args = build_parser().parse_args(argv)
    repo = (args.repo or os.getenv("GITHUB_TARGET_REPO", "")).strip()
    if not repo:
        print("Error: --repo is required (or set GITHUB_TARGET_REPO in .env).", file=sys.stderr)
        return 2

    reviewer_map = _load_reviewer_map(args.reviewer_map, args.inline_maps)
    pr_numbers = parse_pr_numbers_arg(args.pr_numbers)
    summary = ingest_comments(
        repo=repo,
        state_file=args.state_file,
        manifest_path=args.manifest,
        output_path=args.output,
        pr_numbers=pr_numbers,
        resume=args.resume,
        dry_run=args.dry_run,
        reviewer_map=reviewer_map,
        include_humans=args.include_humans,
        use_httpx=args.use_httpx,
    )
    if summary["rate_limited"] or summary["error"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
