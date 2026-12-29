#!/usr/bin/env python3
"""Anti-cheat leak scanner for the public target repository and PR descriptions."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

BANNED_TERMS: tuple[str, ...] = (
    "benchmark",
    "seeded",
    "vulnerability",
    "vulnerable",
    "scorecard",
    "ground_truth",
    "ground-truth",
    "exploit",
    "sqli",
    "idor",
    "toctou",
    "broken_auth",
    "bugs.yaml",
    "tp/fp",
    "coderabbit",
    "greptile",
    "eval_harness",
    "reviewer-scorecard",
    "injection test",
    "false positive",
    "true positive",
)

SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "dist",
        "build",
    }
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".whl",
        ".pyc",
        ".pyo",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".db",
        ".sqlite",
        ".sqlite3",
    }
)

# Use ASCII alphanumeric boundaries rather than \b so snake_case names such as
# `test_pr12_sqli.py` or `fix_idor_check` are still caught while avoiding
# false matches like `corridor` or `vendor` for `idor`.
COMPILED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        term,
        re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE),
    )
    for term in BANNED_TERMS
)


@dataclass(frozen=True)
class LeakFinding:
    """Single banned-term occurrence discovered by the scanner."""

    source: str
    location: str
    line: int | None
    term: str
    snippet: str


def _truncate_snippet(text: str, max_len: int = 160) -> str:
    cleaned = " ".join(text.strip().split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 3] + "..."


def _find_terms(text: str) -> list[str]:
    matches: list[str] = []
    for term, pattern in COMPILED_PATTERNS:
        if pattern.search(text):
            matches.append(term)
    return matches


def _is_binary_file(path: Path) -> bool:
    if path.suffix.lower() in BINARY_EXTENSIONS:
        return True
    try:
        with path.open("rb") as fh:
            chunk = fh.read(4096)
    except OSError:
        return True
    return b"\x00" in chunk


def _iter_target_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for entry in sorted(root.rglob("*")):
        rel_parts = entry.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if entry.is_file():
            files.append(entry)
    return files


def scan_target_directory(target_dir: Path) -> list[LeakFinding]:
    """Scan filenames, relative paths, and text file contents inside `target_dir`."""
    findings: list[LeakFinding] = []
    for path in _iter_target_files(target_dir):
        rel_posix = path.relative_to(target_dir).as_posix()
        for term in _find_terms(rel_posix):
            findings.append(
                LeakFinding(
                    source="path",
                    location=rel_posix,
                    line=None,
                    term=term,
                    snippet=rel_posix,
                )
            )

        if _is_binary_file(path):
            continue

        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        for lineno, line_text in enumerate(content.splitlines(), start=1):
            for term in _find_terms(line_text):
                findings.append(
                    LeakFinding(
                        source="content",
                        location=rel_posix,
                        line=lineno,
                        term=term,
                        snippet=_truncate_snippet(line_text),
                    )
                )
    return findings


def _run_git(target_dir: Path, args: list[str]) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(target_dir), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def scan_git_history(target_dir: Path) -> list[LeakFinding]:
    """Scan git branch names and commit messages when `.git` exists."""
    if not (target_dir / ".git").exists():
        return []

    findings: list[LeakFinding] = []

    branches_out = _run_git(target_dir, ["for-each-ref", "--format=%(refname:short)"])
    if branches_out is not None:
        for branch in branches_out.splitlines():
            branch_name = branch.strip()
            if not branch_name:
                continue
            for term in _find_terms(branch_name):
                findings.append(
                    LeakFinding(
                        source="git_branch",
                        location=branch_name,
                        line=None,
                        term=term,
                        snippet=branch_name,
                    )
                )

    log_out = _run_git(target_dir, ["log", "--all", "--format=%H%x00%s%n%b%x1e"])
    if log_out is not None:
        for record in log_out.split("\x1e"):
            record = record.strip()
            if not record or "\x00" not in record:
                continue
            sha, message = record.split("\x00", 1)
            short_sha = sha[:12]
            for lineno, line_text in enumerate(message.splitlines(), start=1):
                for term in _find_terms(line_text):
                    findings.append(
                        LeakFinding(
                            source="git_commit",
                            location=short_sha,
                            line=lineno,
                            term=term,
                            snippet=_truncate_snippet(line_text),
                        )
                    )
    return findings


def scan_pr_descriptions(descriptions_dir: Path) -> list[LeakFinding]:
    """Scan markdown PR description files for leaked evaluation terms."""
    findings: list[LeakFinding] = []
    for path in sorted(descriptions_dir.rglob("*.md")):
        if not path.is_file():
            continue
        rel_posix = path.relative_to(descriptions_dir).as_posix()
        for term in _find_terms(rel_posix):
            findings.append(
                LeakFinding(
                    source="pr_description_path",
                    location=rel_posix,
                    line=None,
                    term=term,
                    snippet=rel_posix,
                )
            )
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line_text in enumerate(content.splitlines(), start=1):
            for term in _find_terms(line_text):
                findings.append(
                    LeakFinding(
                        source="pr_description",
                        location=rel_posix,
                        line=lineno,
                        term=term,
                        snippet=_truncate_snippet(line_text),
                    )
                )
    return findings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scan a target repository and PR descriptions for evaluation leak terms."
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        required=True,
        help="Path to the public target repository directory to scan.",
    )
    parser.add_argument(
        "--check-git",
        action="store_true",
        help="Also scan git branch names and commit messages when .git exists.",
    )
    parser.add_argument(
        "--pr-descriptions-dir",
        type=Path,
        default=None,
        help="Optional directory containing PR description markdown files to scan.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit scan results as JSON.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    target_dir = args.target_dir.resolve()
    if not target_dir.is_dir():
        print(
            f"Error: --target-dir does not exist or is not a directory: {target_dir}",
            file=sys.stderr,
        )
        return 2

    findings: list[LeakFinding] = scan_target_directory(target_dir)

    if args.check_git:
        findings.extend(scan_git_history(target_dir))

    if args.pr_descriptions_dir is not None:
        desc_dir = args.pr_descriptions_dir.resolve()
        if not desc_dir.is_dir():
            print(
                f"Error: --pr-descriptions-dir does not exist or is not a directory: {desc_dir}",
                file=sys.stderr,
            )
            return 2
        findings.extend(scan_pr_descriptions(desc_dir))

    is_clean = len(findings) == 0

    if args.as_json:
        payload = {
            "clean": is_clean,
            "total_findings": len(findings),
            "target_dir": str(target_dir),
            "findings": [asdict(f) for f in findings],
        }
        print(json.dumps(payload, indent=2))
    else:
        if is_clean:
            print(f"CLEAN: No leak terms found in {target_dir}")
        else:
            print(f"LEAKS FOUND ({len(findings)} match(es)) in {target_dir}:")
            for f in findings:
                loc = f"{f.location}:{f.line}" if f.line is not None else f.location
                print(f"  [{f.source}] {loc} | term={f.term!r} | {f.snippet}")

    return 0 if is_clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
