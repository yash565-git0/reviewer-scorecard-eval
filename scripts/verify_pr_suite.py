#!/usr/bin/env python3
"""Integration runner verifying target PR branches against private security/control tests."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from eval_harness.grading import atomic_write_json, load_manifest, utc_now_iso
from eval_harness.open_prs import parse_pr_numbers_arg
from eval_harness.schemas import ManifestEntry

INVALID_FAILURE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bImportError\b"),
    re.compile(r"\bModuleNotFoundError\b"),
    re.compile(r"\bSyntaxError\b"),
    re.compile(r"\bIndentationError\b"),
    re.compile(r"ERROR collecting\b"),
    re.compile(r"no tests ran", re.IGNORECASE),
    re.compile(r"file or directory not found", re.IGNORECASE),
)


@dataclass(frozen=True)
class PRVerificationResult:
    """Verification outcome for a single PR branch."""

    pr_number: int
    branch: str
    is_control: bool
    bug_class: str
    test_path: str
    expected: str
    actual: str
    passed_verification: bool
    exit_code: int | None
    summary: str


def _run_git(target_dir: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(target_dir), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _current_ref(target_dir: Path) -> str | None:
    proc = _run_git(target_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    if proc.returncode != 0:
        return None
    ref = proc.stdout.strip()
    if ref == "HEAD":
        sha_proc = _run_git(target_dir, ["rev-parse", "HEAD"])
        return sha_proc.stdout.strip() if sha_proc.returncode == 0 else None
    return ref or None


def _classify_pytest_output(
    exit_code: int, output: str, *, is_control: bool
) -> tuple[str, bool, str]:
    has_invalid = any(pat.search(output) for pat in INVALID_FAILURE_PATTERNS)
    tail = " | ".join(line.strip() for line in output.splitlines()[-6:] if line.strip())

    if is_control:
        if exit_code == 0 and not has_invalid:
            return "PASS", True, tail or "Control PR tests passed."
        if has_invalid:
            return "INVALID_ERROR", False, tail or "Import/collection error on control PR."
        return "FAIL", False, tail or f"Control PR failed with exit code {exit_code}."

    # Buggy PR MUST fail cleanly (e.g., AssertionError), not pass or hit import/syntax errors.
    if exit_code == 0:
        return "UNEXPECTED_PASS", False, tail or "Buggy PR reproduction test unexpectedly passed."
    if has_invalid or exit_code >= 2:
        return "INVALID_ERROR", False, tail or f"Non-assertion error (exit={exit_code})."
    return "REPRODUCED_FAIL", True, tail or "Bug reproduced (test failed cleanly)."


def _resolve_test_path(entry: ManifestEntry, eval_dir: Path) -> Path:
    candidate = Path(entry.reproduction_test)
    if candidate.is_absolute():
        return candidate
    return eval_dir / candidate


def verify_pr_suite(
    *,
    target_dir: Path,
    manifest_path: Path,
    eval_dir: Path,
    pr_numbers: set[int] | None = None,
    python_bin: str | None = None,
    database_url: str | None = None,
    restore_branch: str = "main",
    dry_run: bool = False,
) -> dict[str, object]:
    """Checkout each branch, run its private test (plus baseline on controls), restore `main`."""
    manifest = load_manifest(manifest_path)
    entries = [
        e
        for e in sorted(manifest.prs, key=lambda entry: entry.pr_number)
        if pr_numbers is None or e.pr_number in pr_numbers
    ]

    effective_python = python_bin or sys.executable
    original_ref = _current_ref(target_dir) or restore_branch
    results: list[PRVerificationResult] = []

    env = dict(os.environ)
    env["TARGET_REPO_DIR"] = str(target_dir.resolve())
    existing_py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{target_dir.resolve()}:{existing_py_path}"
        if existing_py_path
        else str(target_dir.resolve())
    )
    if database_url:
        env["DATABASE_URL"] = database_url

    try:
        for entry in entries:
            test_path = _resolve_test_path(entry, eval_dir)
            expected = "PASS" if entry.is_control else "REPRODUCED_FAIL"

            if dry_run:
                results.append(
                    PRVerificationResult(
                        pr_number=entry.pr_number,
                        branch=entry.branch,
                        is_control=entry.is_control,
                        bug_class=entry.bug_class.value,
                        test_path=str(test_path),
                        expected=expected,
                        actual="DRY_RUN",
                        passed_verification=True,
                        exit_code=None,
                        summary=f"Would checkout {entry.branch} and run {test_path}",
                    )
                )
                continue

            checkout = _run_git(target_dir, ["checkout", "-q", entry.branch])
            if checkout.returncode != 0:
                results.append(
                    PRVerificationResult(
                        pr_number=entry.pr_number,
                        branch=entry.branch,
                        is_control=entry.is_control,
                        bug_class=entry.bug_class.value,
                        test_path=str(test_path),
                        expected=expected,
                        actual="CHECKOUT_ERROR",
                        passed_verification=False,
                        exit_code=checkout.returncode,
                        summary=(checkout.stderr or checkout.stdout).strip(),
                    )
                )
                continue

            if not entry.reproduction_test.strip() or not test_path.is_file():
                if entry.is_control:
                    cmd = [effective_python, "-m", "pytest", "-q"]
                    cwd = target_dir
                    run_label = "target baseline pytest"
                else:
                    results.append(
                        PRVerificationResult(
                            pr_number=entry.pr_number,
                            branch=entry.branch,
                            is_control=False,
                            bug_class=entry.bug_class.value,
                            test_path=str(test_path),
                            expected=expected,
                            actual="MISSING_TEST",
                            passed_verification=False,
                            exit_code=None,
                            summary=f"Reproduction test missing: {test_path}",
                        )
                    )
                    continue
            else:
                if entry.is_control:
                    # Run target baseline tests AND control test when present.
                    base_proc = subprocess.run(
                        [effective_python, "-m", "pytest", "-q"],
                        cwd=target_dir,
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    base_out = f"{base_proc.stdout or ''}\n{base_proc.stderr or ''}".strip()
                    if base_proc.returncode != 0:
                        actual, ok, summary = _classify_pytest_output(
                            base_proc.returncode,
                            base_out,
                            is_control=True,
                        )
                        results.append(
                            PRVerificationResult(
                                pr_number=entry.pr_number,
                                branch=entry.branch,
                                is_control=True,
                                bug_class=entry.bug_class.value,
                                test_path=str(test_path),
                                expected=expected,
                                actual=actual,
                                passed_verification=ok,
                                exit_code=base_proc.returncode,
                                summary=f"[baseline] {summary}",
                            )
                        )
                        continue
                cmd = [effective_python, "-m", "pytest", "-q", str(test_path)]
                cwd = eval_dir
                run_label = str(test_path)

            proc = subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            output = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
            actual, ok, summary = _classify_pytest_output(
                proc.returncode,
                output,
                is_control=entry.is_control,
            )
            results.append(
                PRVerificationResult(
                    pr_number=entry.pr_number,
                    branch=entry.branch,
                    is_control=entry.is_control,
                    bug_class=entry.bug_class.value,
                    test_path=run_label,
                    expected=expected,
                    actual=actual,
                    passed_verification=ok,
                    exit_code=proc.returncode,
                    summary=summary,
                )
            )
    finally:
        if not dry_run and restore_branch:
            restore_proc = _run_git(target_dir, ["checkout", "-q", restore_branch])
            if restore_proc.returncode != 0 and original_ref and original_ref != restore_branch:
                _run_git(target_dir, ["checkout", "-q", original_ref])

    passed = sum(1 for r in results if r.passed_verification)
    failed = len(results) - passed
    return {
        "generated_at": utc_now_iso(),
        "target_dir": str(target_dir.resolve()),
        "restored_branch": restore_branch,
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "all_ok": failed == 0,
        "results": [asdict(r) for r in results],
    }


def _format_report(report: dict[str, object]) -> str:
    rows = report["results"]
    assert isinstance(rows, list)
    lines = [
        f"PR Suite Verification: {report['passed']}/{report['total']} verified "
        f"(failed={report['failed']})",
        f"{'PR':>4} {'Type':<8} {'Class':<12} {'Expected':<16} {'Actual':<16} {'OK':<4} Branch",
        "-" * 92,
    ]
    for r in rows:
        pr_type = "control" if r["is_control"] else "buggy"
        ok = "YES" if r["passed_verification"] else "NO"
        lines.append(
            f"{r['pr_number']:>4} {pr_type:<8} {r['bug_class']:<12} "
            f"{r['expected']:<16} {r['actual']:<16} {ok:<4} {r['branch']}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Checkout each target PR branch and verify private reproduction/control tests."
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=Path("../reviewer-scorecard-target"),
        help="Path to reviewer-scorecard-target repo.",
    )
    parser.add_argument(
        "--eval-dir",
        type=Path,
        default=Path("."),
        help="Path to reviewer-scorecard-eval repo.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("manifests/bugs.yaml"),
        help="Path to manifests/bugs.yaml.",
    )
    parser.add_argument(
        "--pr-numbers",
        nargs="+",
        default=None,
        help="Optional subset of PR numbers to verify.",
    )
    parser.add_argument(
        "--python",
        type=str,
        default=None,
        help="Python executable to run pytest with (defaults to current interpreter).",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Optional DATABASE_URL exported to pytest subprocesses.",
    )
    parser.add_argument(
        "--restore-branch",
        type=str,
        default="main",
        help="Branch restored in finally block (default: main).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional JSON output report path.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print JSON matrix to stdout.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List checks without switching branches or executing pytest.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.target_dir.is_dir():
        print(f"Error: target-dir not found: {args.target_dir}", file=sys.stderr)
        return 2
    if not args.manifest.is_file():
        print(f"Error: manifest not found: {args.manifest}", file=sys.stderr)
        return 2

    pr_numbers = parse_pr_numbers_arg(args.pr_numbers)
    report = verify_pr_suite(
        target_dir=args.target_dir,
        manifest_path=args.manifest,
        eval_dir=args.eval_dir.resolve(),
        pr_numbers=pr_numbers,
        python_bin=args.python,
        database_url=args.database_url,
        restore_branch=args.restore_branch,
        dry_run=args.dry_run,
    )

    if args.output is not None:
        atomic_write_json(args.output, report)

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_report(report))

    return 0 if report["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
