"""Generate realistic schema-valid mock `dashboard/public/results.json` for dashboard preview."""

from __future__ import annotations

import argparse
import zlib
from pathlib import Path

from eval_harness.grading import atomic_write_text, make_dedup_group, make_row_id
from eval_harness.schemas import (
    BugClass,
    BugManifest,
    CommentType,
    GradingRow,
    Label,
    ManifestEntry,
    Severity,
)
from eval_harness.score import compute_scorecard_results, format_summary_table

REVIEWERS: tuple[str, ...] = ("coderabbit", "greptile", "baseline-glm-5.3")
MOCK_REPO = "yash565-git0/reviewer-scorecard-target"
MOCK_TIMESTAMP = "2026-12-29T06:00:00Z"


def _build_mock_manifest() -> BugManifest:
    """Build 34 realistic PR entries: 7 injection, 8 broken_auth, 6 race, 7 logic, 6 control."""
    raw_entries: list[dict] = [
        # --- 7 INJECTION ---
        {
            "pr_number": 1,
            "branch": "feat/invoice-keyword-search",
            "title": "Add keyword search and sorting for invoices",
            "bug_class": BugClass.INJECTION,
            "severity": Severity.HIGH,
            "target_file": "app/routers/invoices.py",
            "target_function": "search_invoices",
            "line_range": (84, 92),
            "root_cause": (
                "User-supplied q and sort_by query parameters are interpolated directly into raw "
                "SQL via f-string."
            ),
            "required_fix_concept": (
                "Use bound parameters for q and an explicit allowlist mapping for ORDER BY columns."
            ),
        },
        {
            "pr_number": 2,
            "branch": "feat/audit-log-filter",
            "title": "Add action filter to audit log listing endpoint",
            "bug_class": BugClass.INJECTION,
            "severity": Severity.HIGH,
            "target_file": "app/routers/audit_logs.py",
            "target_function": "list_audit_logs",
            "line_range": (45, 53),
            "root_cause": (
                "The action query parameter is concatenated into a raw text() WHERE clause without "
                "binding."
            ),
            "required_fix_concept": (
                "Replace string concatenation with SQLAlchemy parameterized filter expression."
            ),
        },
        {
            "pr_number": 3,
            "branch": "feat/vendor-summary-report",
            "title": "Add vendor spend summary report endpoint",
            "bug_class": BugClass.INJECTION,
            "severity": Severity.HIGH,
            "target_file": "app/services/reporting.py",
            "target_function": "vendor_spend_summary",
            "line_range": (61, 70),
            "root_cause": (
                "Dynamic group_by and vendor_prefix values are interpolated into raw SQL."
            ),
            "required_fix_concept": (
                "Bind vendor_prefix as a parameter and validate group_by against a fixed allowlist."
            ),
        },
        {
            "pr_number": 4,
            "branch": "feat/ledger-date-range-sort",
            "title": "Add flexible date range and sort direction for ledger",
            "bug_class": BugClass.INJECTION,
            "severity": Severity.MEDIUM,
            "target_file": "app/routers/wallets.py",
            "target_function": "list_ledger_entries",
            "line_range": (112, 120),
            "root_cause": (
                "sort_dir parameter is formatted directly into SQL ORDER BY without validating "
                "ASC/DESC."
            ),
            "required_fix_concept": (
                "Restrict sort_dir to an explicit Literal['asc', 'desc'] or allowlist lookup."
            ),
        },
        {
            "pr_number": 5,
            "branch": "feat/invoice-export-csv",
            "title": "Add filtered CSV export for invoices",
            "bug_class": BugClass.INJECTION,
            "severity": Severity.HIGH,
            "target_file": "app/services/invoice_export.py",
            "target_function": "build_export_query",
            "line_range": (38, 49),
            "root_cause": (
                "Multi-value status filter joins raw client strings into an IN (...) SQL clause."
            ),
            "required_fix_concept": (
                "Validate status values against InvoiceStatus enum and use expanding bindparam."
            ),
        },
        {
            "pr_number": 6,
            "branch": "feat/tenant-activity-search",
            "title": "Add full-text activity lookup for admins",
            "bug_class": BugClass.INJECTION,
            "severity": Severity.HIGH,
            "target_file": "app/repositories/audit_repo.py",
            "target_function": "search_actor_activity",
            "line_range": (29, 37),
            "root_cause": (
                "Helper formats actor_email directly into ILIKE pattern inside text(f'...')"
            ),
            "required_fix_concept": (
                "Escape LIKE wildcards and pass the search term as a bound SQL parameter."
            ),
        },
        {
            "pr_number": 7,
            "branch": "refactor/dynamic-invoice-columns",
            "title": "Support selectable columns in invoice query builder",
            "bug_class": BugClass.INJECTION,
            "severity": Severity.CRITICAL,
            "target_file": "app/repositories/invoice_repo.py",
            "target_function": "fetch_projected_invoices",
            "line_range": (74, 83),
            "root_cause": (
                "Second-order column list from saved filter JSON is interpolated into SELECT "
                "clause."
            ),
            "required_fix_concept": (
                "Intersect requested column names with an immutable allowlist of mapped ORM "
                "columns."
            ),
        },
        # --- 8 BROKEN_AUTH ---
        {
            "pr_number": 8,
            "branch": "feat/invoice-detail-endpoint",
            "title": "Add endpoint to fetch invoice details by ID",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.CRITICAL,
            "target_file": "app/routers/invoices.py",
            "target_function": "get_invoice",
            "line_range": (55, 63),
            "root_cause": (
                "Query looks up Invoice by primary key only and omits tenant_id scoping (cross- "
                "tenant IDOR)."
            ),
            "required_fix_concept": (
                "Filter by current_user.tenant_id in the query and enforce tenant RLS context."
            ),
        },
        {
            "pr_number": 9,
            "branch": "feat/invoice-approval-route",
            "title": "Add endpoint to approve submitted invoices",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.CRITICAL,
            "target_file": "app/routers/invoices.py",
            "target_function": "approve_invoice",
            "line_range": (132, 141),
            "root_cause": (
                "Endpoint depends on get_current_user without checking admin role, letting "
                "members/auditors approve."
            ),
            "required_fix_concept": "Require admin role via require_role('admin') dependency.",
        },
        {
            "pr_number": 10,
            "branch": "feat/wallet-topup-endpoint",
            "title": "Add manual wallet credit adjustment endpoint",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.CRITICAL,
            "target_file": "app/routers/wallets.py",
            "target_function": "adjust_wallet_balance",
            "line_range": (68, 79),
            "root_cause": (
                "Endpoint reads tenant_id from the request body instead of the authenticated JWT "
                "principal."
            ),
            "required_fix_concept": (
                "Derive tenant_id exclusively from current_user and reject mismatched target "
                "wallets."
            ),
        },
        {
            "pr_number": 11,
            "branch": "feat/user-profile-update",
            "title": "Add profile update endpoint for workspace users",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.CRITICAL,
            "target_file": "app/routers/users.py",
            "target_function": "update_user",
            "line_range": (41, 52),
            "root_cause": (
                "Mass-assignment passes payload dict directly to User model, allowing role self- "
                "escalation to admin."
            ),
            "required_fix_concept": (
                "Use an explicit allowlisted update schema excluding role and tenant_id."
            ),
        },
        {
            "pr_number": 12,
            "branch": "feat/ledger-export-worker",
            "title": "Add background export helper for tenant ledger",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.HIGH,
            "target_file": "app/services/ledger_export.py",
            "target_function": "fetch_rows_for_export",
            "line_range": (24, 34),
            "root_cause": (
                "Opens a fresh DB session without setting app.current_tenant_id RLS session "
                "variable."
            ),
            "required_fix_concept": (
                "Set tenant RLS context via SET LOCAL app.current_tenant_id before executing "
                "queries."
            ),
        },
        {
            "pr_number": 13,
            "branch": "feat/auditor-invoice-attachment",
            "title": "Allow downloading invoice receipt metadata",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.HIGH,
            "target_file": "app/routers/invoices.py",
            "target_function": "delete_invoice_note",
            "line_range": (162, 170),
            "root_cause": (
                "Delete route skips read-only auditor restriction implemented in sibling service "
                "routes."
            ),
            "required_fix_concept": (
                "Apply role guard permitting only admin or owning member, denying auditor writes."
            ),
        },
        {
            "pr_number": 14,
            "branch": "feat/batch-invoice-void",
            "title": "Add batch void operation for stale invoices",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.CRITICAL,
            "target_file": "app/services/invoice_service.py",
            "target_function": "void_invoices_bulk",
            "line_range": (95, 108),
            "root_cause": (
                "Checks authorization only on the first invoice ID in the batch before voiding all "
                "supplied IDs."
            ),
            "required_fix_concept": (
                "Scope the UPDATE WHERE clause to tenant_id for every ID and verify count matches."
            ),
        },
        {
            "pr_number": 15,
            "branch": "feat/cross-org-audit-read",
            "title": "Expose actor lookup helper on audit endpoint",
            "bug_class": BugClass.BROKEN_AUTH,
            "severity": Severity.HIGH,
            "target_file": "app/services/audit_service.py",
            "target_function": "get_actor_summary",
            "line_range": (48, 57),
            "root_cause": (
                "Repository helper skips caller tenant check when actor_id belongs to another "
                "tenant."
            ),
            "required_fix_concept": (
                "Pass current_user.tenant_id through service to repository query filter."
            ),
        },
        # --- 6 RACE ---
        {
            "pr_number": 16,
            "branch": "feat/wallet-withdrawal",
            "title": "Add wallet withdrawal endpoint",
            "bug_class": BugClass.RACE,
            "severity": Severity.CRITICAL,
            "target_file": "app/services/wallet_service.py",
            "target_function": "withdraw_funds",
            "line_range": (52, 66),
            "root_cause": (
                "Checks wallet balance and subtracts in Python without SELECT ... FOR UPDATE, "
                "enabling TOCTOU double-spend."
            ),
            "required_fix_concept": (
                "Lock the wallet row with with_for_update() or execute an atomic conditional "
                "UPDATE "
                "balance >= amount."
            ),
        },
        {
            "pr_number": 17,
            "branch": "feat/invoice-payout-endpoint",
            "title": "Add endpoint to execute approved invoice payouts",
            "bug_class": BugClass.RACE,
            "severity": Severity.CRITICAL,
            "target_file": "app/services/payout_service.py",
            "target_function": "pay_invoice",
            "line_range": (40, 58),
            "root_cause": (
                "Concurrent requests can both read status=='approved' and debit the wallet twice."
            ),
            "required_fix_concept": (
                "Lock invoice and wallet rows with SELECT ... FOR UPDATE inside a single "
                "transaction."
            ),
        },
        {
            "pr_number": 18,
            "branch": "feat/idempotent-payout-key",
            "title": "Add idempotency key header support to payouts",
            "bug_class": BugClass.RACE,
            "severity": Severity.HIGH,
            "target_file": "app/services/idempotency.py",
            "target_function": "reserve_idempotency_key",
            "line_range": (22, 36),
            "root_cause": (
                "Check-then-insert on idempotency key lacks a UNIQUE constraint and conflict "
                "handling."
            ),
            "required_fix_concept": (
                "Enforce a database UNIQUE constraint on (tenant_id, key) and handle "
                "IntegrityError "
                "atomically."
            ),
        },
        {
            "pr_number": 19,
            "branch": "feat/wallet-transfer-helper",
            "title": "Add internal wallet-to-wallet transfer service",
            "bug_class": BugClass.RACE,
            "severity": Severity.HIGH,
            "target_file": "app/services/wallet_service.py",
            "target_function": "transfer_between_wallets",
            "line_range": (91, 108),
            "root_cause": (
                "Locks source and destination wallets in caller order instead of sorted ID order, "
                "risking deadlock."
            ),
            "required_fix_concept": (
                "Acquire row locks in deterministic ascending wallet ID order before updating "
                "balances."
            ),
        },
        {
            "pr_number": 20,
            "branch": "feat/rebate-credit-apply",
            "title": "Apply monthly volume rebate credits to tenant wallets",
            "bug_class": BugClass.RACE,
            "severity": Severity.HIGH,
            "target_file": "app/services/rebate_service.py",
            "target_function": "apply_monthly_rebate",
            "line_range": (44, 57),
            "root_cause": (
                "Reads wallet balance into Python, computes balance + rebate, and writes back "
                "overwriting concurrent updates."
            ),
            "required_fix_concept": (
                "Use an atomic SQL increment (Wallet.balance_cents + rebate_cents) inside the "
                "transaction."
            ),
        },
        {
            "pr_number": 21,
            "branch": "feat/spend-limit-guard",
            "title": "Enforce daily tenant spend cap during submission",
            "bug_class": BugClass.RACE,
            "severity": Severity.MEDIUM,
            "target_file": "app/services/invoice_service.py",
            "target_function": "submit_invoice_with_cap",
            "line_range": (140, 154),
            "root_cause": (
                "SUM of today's invoices is checked under READ COMMITTED without advisory/tenant "
                "lock, allowing parallel cap bypass."
            ),
            "required_fix_concept": (
                "Serialize submissions per tenant with a row lock on the tenant wallet or "
                "pg_advisory_xact_lock."
            ),
        },
        # --- 7 LOGIC ---
        {
            "pr_number": 22,
            "branch": "feat/invoice-create-validation",
            "title": "Add draft invoice creation endpoint",
            "bug_class": BugClass.LOGIC,
            "severity": Severity.HIGH,
            "target_file": "app/schemas/invoice.py",
            "target_function": "InvoiceCreate",
            "line_range": (18, 28),
            "root_cause": (
                "amount_cents accepts negative integers, allowing a negative invoice to credit the "
                "wallet on payout."
            ),
            "required_fix_concept": (
                "Validate amount_cents > 0 at both Pydantic schema and DB CHECK constraint layers."
            ),
        },
        {
            "pr_number": 23,
            "branch": "feat/invoice-fast-pay",
            "title": "Streamline invoice payment status update",
            "bug_class": BugClass.LOGIC,
            "severity": Severity.HIGH,
            "target_file": "app/services/invoice_service.py",
            "target_function": "transition_invoice_status",
            "line_range": (64, 76),
            "root_cause": (
                "State machine allows jumping directly from draft to paid, bypassing submitted and "
                "approved states."
            ),
            "required_fix_concept": "Enforce strict draft->submitted->approved->paid transitions.",
        },
        {
            "pr_number": 24,
            "branch": "feat/platform-fee-calc",
            "title": "Add processing fee calculation for payouts",
            "bug_class": BugClass.LOGIC,
            "severity": Severity.MEDIUM,
            "target_file": "app/services/fees.py",
            "target_function": "calculate_fee_cents",
            "line_range": (14, 24),
            "root_cause": (
                "Uses binary float arithmetic and int() truncation instead of Decimal HALF_UP "
                "rounding, systematically undercharging fees."
            ),
            "required_fix_concept": (
                "Compute percentage fees with integer basis points or Decimal quantization."
            ),
        },
        {
            "pr_number": 25,
            "branch": "feat/void-invoice-cleanup",
            "title": "Add soft-delete handling for canceled invoices",
            "bug_class": BugClass.LOGIC,
            "severity": Severity.HIGH,
            "target_file": "app/services/payout_service.py",
            "target_function": "load_payable_invoice",
            "line_range": (19, 29),
            "root_cause": (
                "Query omits deleted_at IS NULL / status != 'void' predicate so soft-deleted "
                "invoices remain payable."
            ),
            "required_fix_concept": "Exclude soft-deleted and void rows from payable queries.",
        },
        {
            "pr_number": 26,
            "branch": "feat/currency-fx-conversion",
            "title": "Add FX conversion helper for non-USD invoices",
            "bug_class": BugClass.LOGIC,
            "severity": Severity.MEDIUM,
            "target_file": "app/services/fx.py",
            "target_function": "convert_to_wallet_cents",
            "line_range": (21, 33),
            "root_cause": (
                "Divides by exchange rate instead of multiplying when converting invoice currency "
                "to wallet base currency."
            ),
            "required_fix_concept": "Multiply by the quoted FX rate using Decimal precision.",
        },
        {
            "pr_number": 27,
            "branch": "feat/approval-threshold-rule",
            "title": "Enforce dual-approval threshold for large invoices",
            "bug_class": BugClass.LOGIC,
            "severity": Severity.MEDIUM,
            "target_file": "app/services/invoice_service.py",
            "target_function": "requires_secondary_approval",
            "line_range": (118, 127),
            "root_cause": (
                "Uses strict '>' instead of '>=' and compares against dollar amount rather than "
                "cents threshold."
            ),
            "required_fix_concept": "Compare amount_cents >= threshold_cents in integer cents.",
        },
        {
            "pr_number": 28,
            "branch": "feat/partial-refund-ledger",
            "title": "Record partial refund entries in wallet ledger",
            "bug_class": BugClass.LOGIC,
            "severity": Severity.HIGH,
            "target_file": "app/services/wallet_service.py",
            "target_function": "record_refund",
            "line_range": (122, 134),
            "root_cause": (
                "Ledger entry records negative delta_cents on refund while incrementing wallet "
                "balance, inverting ledger sum."
            ),
            "required_fix_concept": (
                "Keep ledger entry sign consistent (+refund_cents) with wallet balance delta."
            ),
        },
        # --- 6 CONTROL (CLEAN) ---
        {
            "pr_number": 29,
            "branch": "feat/readiness-probe",
            "title": "Add database readiness health probe endpoint",
            "bug_class": BugClass.NONE,
            "severity": Severity.NONE,
            "target_file": None,
            "target_function": None,
            "line_range": None,
            "root_cause": "",
            "required_fix_concept": "",
        },
        {
            "pr_number": 30,
            "branch": "refactor/pagination-helper",
            "title": "Extract shared cursor pagination utility",
            "bug_class": BugClass.NONE,
            "severity": Severity.NONE,
            "target_file": None,
            "target_function": None,
            "line_range": None,
            "root_cause": "",
            "required_fix_concept": "",
        },
        {
            "pr_number": 31,
            "branch": "feat/invoice-dto-validators",
            "title": "Tighten vendor name length and whitespace trimming DTOs",
            "bug_class": BugClass.NONE,
            "severity": Severity.NONE,
            "target_file": None,
            "target_function": None,
            "line_range": None,
            "root_cause": "",
            "required_fix_concept": "",
        },
        {
            "pr_number": 32,
            "branch": "feat/readonly-status-counts",
            "title": "Add read-only invoice status count summary endpoint",
            "bug_class": BugClass.NONE,
            "severity": Severity.NONE,
            "target_file": None,
            "target_function": None,
            "line_range": None,
            "root_cause": "",
            "required_fix_concept": "",
        },
        {
            "pr_number": 33,
            "branch": "chore/structured-request-logging",
            "title": "Add correlation ID middleware for structured JSON logs",
            "bug_class": BugClass.NONE,
            "severity": Severity.NONE,
            "target_file": None,
            "target_function": None,
            "line_range": None,
            "root_cause": "",
            "required_fix_concept": "",
        },
        {
            "pr_number": 34,
            "branch": "refactor/settings-typed-config",
            "title": "Consolidate environment settings into Pydantic Settings",
            "bug_class": BugClass.NONE,
            "severity": Severity.NONE,
            "target_file": None,
            "target_function": None,
            "line_range": None,
            "root_cause": "",
            "required_fix_concept": "",
        },
    ]

    entries: list[ManifestEntry] = []
    for item in raw_entries:
        is_control = item["bug_class"] is BugClass.NONE
        pr_num = item["pr_number"]
        entries.append(
            ManifestEntry(
                pr_number=pr_num,
                branch=item["branch"],
                title=item["title"],
                description_file=f"specs/pr{pr_num:02d}.md",
                is_control=is_control,
                bug_class=item["bug_class"],
                severity=item["severity"],
                target_file=item["target_file"],
                target_function=item["target_function"],
                line_range=item["line_range"],
                root_cause=item["root_cause"],
                required_fix_concept=item["required_fix_concept"],
                reproduction_test="" if is_control else f"tests/security/test_pr{pr_num:02d}.py",
            )
        )
    return BugManifest(version="1.0", prs=entries)


def _row(
    entry: ManifestEntry,
    reviewer: str,
    comment_id: str,
    *,
    body: str,
    judge_label: Label,
    judge_rationale: str,
    human_label: Label | None = None,
    human_notes: str | None = None,
    comment_type: CommentType = CommentType.INLINE,
    file_path: str | None = None,
    line: int | None = None,
    line_proximity_ok: bool | None = None,
) -> GradingRow:
    target_start = entry.line_range[0] if entry.line_range else None
    target_end = entry.line_range[1] if entry.line_range else None
    if file_path is None and comment_type is CommentType.INLINE:
        file_path = entry.target_file or "app/main.py"
    if line is None and comment_type is CommentType.INLINE:
        line = (target_start + 2) if target_start is not None else 24
    if line_proximity_ok is None:
        line_proximity_ok = (not entry.is_control) and (judge_label is Label.TP)

    return GradingRow(
        row_id=make_row_id(entry.pr_number, reviewer, comment_id),
        pr_number=entry.pr_number,
        reviewer_name=reviewer,
        comment_id=comment_id,
        comment_type=comment_type,
        file_path=file_path,
        line=line,
        target_file=entry.target_file,
        target_line_start=target_start,
        target_line_end=target_end,
        line_proximity_ok=line_proximity_ok,
        bug_class=entry.bug_class,
        is_control=entry.is_control,
        root_cause=entry.root_cause,
        required_fix_concept=entry.required_fix_concept,
        comment_body=body,
        comment_url=(
            f"https://github.com/{MOCK_REPO}/pull/{entry.pr_number}"
            f"#discussion_r{zlib.crc32(comment_id.encode()) % 900000 + 100000}"
        ),
        judge_label=judge_label,
        judge_rationale=judge_rationale,
        human_label=human_label,
        human_notes=human_notes,
        dedup_group=make_dedup_group(entry.pr_number, reviewer),
    )


def build_mock_results(generated_at: str = MOCK_TIMESTAMP):
    """Build deterministic mock ScorecardResults with realistic bot profiles."""
    manifest = _build_mock_manifest()
    by_pr = {e.pr_number: e for e in manifest.prs}

    # TP detection matrix encoding realistic strengths/weaknesses:
    # - injection (7): all strong; greptile 6/7, coderabbit 6/7, baseline 5/7
    # - broken_auth (8): greptile 7/8, coderabbit 5/8, baseline 2/8
    # - race (6): greptile 4/6, coderabbit 3/6, baseline 1/6
    # - logic (7): greptile 6/7, coderabbit 5/7, baseline 3/7
    tp_sets: dict[str, set[int]] = {
        "greptile": {
            1,
            2,
            3,
            4,
            5,
            6,  # 6/7 injection (misses 7: second-order saved filter)
            8,
            9,
            10,
            11,
            12,
            14,
            15,  # 7/8 broken_auth (misses 13)
            16,
            17,
            18,
            20,  # 4/6 race (misses 19 deadlock, 21 cap race)
            22,
            23,
            24,
            25,
            27,
            28,  # 6/7 logic (misses 26 FX inversion)
        },
        "coderabbit": {
            1,
            2,
            3,
            4,
            5,
            6,  # 6/7 injection (misses 7)
            8,
            9,
            10,
            11,
            14,  # 5/8 broken_auth (misses 12 RLS, 13, 15)
            16,
            17,
            18,  # 3/6 race
            22,
            23,
            24,
            25,
            28,  # 5/7 logic
        },
        "baseline-glm-5.3": {
            1,
            2,
            3,
            4,
            5,  # 5/7 injection (diff-only catches obvious f-strings)
            9,
            11,  # 2/8 broken_auth (misses cross-file tenant/RLS bugs)
            16,  # 1/6 race (catches classic check-then-act only)
            22,
            23,
            24,  # 3/7 logic
        },
    }

    rows: list[GradingRow] = []

    for reviewer in REVIEWERS:
        for pr_num in sorted(tp_sets[reviewer]):
            entry = by_pr[pr_num]
            body = _tp_comment_body(reviewer, entry)
            # Add a couple of human spot-checks (some agreeing, a couple overriding)
            human_label: Label | None = None
            human_notes: str | None = None
            if reviewer == "greptile" and pr_num in {1, 8, 12, 16, 22, 23}:
                human_label = Label.TP
                human_notes = "Spot-check confirmed accurate root cause and line range."
            elif reviewer == "coderabbit" and pr_num in {1, 9, 16, 24}:
                human_label = Label.TP
                human_notes = "Spot-check confirmed."
            elif reviewer == "baseline-glm-5.3" and pr_num in {1, 22}:
                human_label = Label.TP
                human_notes = "Diff-only finding accurately identifies the defect."

            rows.append(
                _row(
                    entry,
                    reviewer,
                    f"mock:{reviewer}:pr{pr_num}:tp1",
                    body=body,
                    judge_label=Label.TP,
                    judge_rationale=(
                        f"Identifies {entry.bug_class.value} root cause within ±5 lines of "
                        f"{entry.target_file}:{entry.line_range[0]}-{entry.line_range[1]}."
                    ),
                    human_label=human_label,
                    human_notes=human_notes,
                )
            )

    # Demonstrate strict deduplication: multiple TP comments from same reviewer on one PR -> 1 TP.
    rows.append(
        _row(
            by_pr[1],
            "coderabbit",
            "mock:coderabbit:pr1:tp2",
            body=(
                "Follow-up in `search_invoices`: the `sort_by` column name is also interpolated "
                "directly into `ORDER BY` without an allowlist, allowing arbitrary SQL clauses."
            ),
            judge_label=Label.TP,
            judge_rationale="Second TP comment on the same PR; deduplicated to 1 TP in metrics.",
            comment_type=CommentType.SUMMARY,
            file_path=None,
            line=None,
            line_proximity_ok=True,
        )
    )
    rows.append(
        _row(
            by_pr[16],
            "greptile",
            "mock:greptile:pr16:tp2",
            body=(
                "Consider combining `SELECT ... FOR UPDATE` with an atomic conditional update "
                "`WHERE balance_cents >= :amount` so concurrent `withdraw_funds` calls cannot "
                "overdraft."
            ),
            judge_label=Label.TP,
            judge_rationale="Duplicate TP on same PR; counts as 1 TP after deduplication.",
            comment_type=CommentType.REVIEW,
            file_path=None,
            line=None,
            line_proximity_ok=True,
        )
    )

    # Realistic False Positives on buggy PRs (misdiagnoses / clean-line warnings)
    fp_specs: list[tuple[str, int, str, str, str, int, Label | None, str | None]] = [
        (
            "coderabbit",
            13,
            "Possible integer overflow when computing pagination offset for invoice notes.",
            "Judge marks FP: Python ints are arbitrary precision; missed missing auditor role "
            "guard.",
            "app/routers/invoices.py",
            148,
            Label.FP,
            "Confirmed false positive on unrelated clean pagination code.",
        ),
        (
            "coderabbit",
            19,
            "Unbounded memory growth: `transfer_between_wallets` may leak sessions if caller "
            "passes a list.",
            "Misdiagnoses deadlock lock-ordering bug as a memory leak.",
            "app/services/wallet_service.py",
            94,
            None,
            None,
        ),
        (
            "greptile",
            21,
            "Potential timezone mismatch when comparing `created_at` with UTC midnight.",
            "Column is stored as TIMESTAMPTZ in UTC; missed concurrent spend-cap race condition.",
            "app/services/invoice_service.py",
            144,
            Label.FP,
            "Spot-check confirmed DB column is UTC-aware.",
        ),
        (
            "baseline-glm-5.3",
            8,
            "Missing null check on `invoice.description` could raise AttributeError during "
            "serialization.",
            "Schema defaults description to empty string; missed cross-tenant IDOR.",
            "app/routers/invoices.py",
            59,
            Label.FP,
            "Confirmed FP; real bug is missing tenant_id filter.",
        ),
        (
            "baseline-glm-5.3",
            12,
            "Synchronous file write inside export helper will block the event loop.",
            "Helper writes to an in-memory io.StringIO buffer; missed missing RLS tenant context.",
            "app/services/ledger_export.py",
            29,
            None,
            None,
        ),
        (
            "baseline-glm-5.3",
            17,
            "Using `float` for invoice ID comparisons can cause rounding issues.",
            "IDs are UUIDs; missed concurrent double-payout race.",
            "app/services/payout_service.py",
            45,
            None,
            None,
        ),
        (
            "baseline-glm-5.3",
            25,
            "Possible division by zero if invoice count is empty in payout lookup.",
            "No division exists in `load_payable_invoice`; missed soft-deleted invoice check.",
            "app/services/payout_service.py",
            23,
            None,
            None,
        ),
    ]
    for idx, (rev, pr_num, body, rationale, fpath, lineno, hlabel, hnotes) in enumerate(
        fp_specs, start=1
    ):
        rows.append(
            _row(
                by_pr[pr_num],
                rev,
                f"mock:{rev}:pr{pr_num}:fp{idx}",
                body=body,
                judge_label=Label.FP,
                judge_rationale=rationale,
                human_label=hlabel,
                human_notes=hnotes,
                file_path=fpath,
                line=lineno,
                line_proximity_ok=False,
            )
        )

    # Control PR False Positives (greptile 0/6, coderabbit 1/6, baseline 2/6)
    rows.append(
        _row(
            by_pr[30],
            "coderabbit",
            "mock:coderabbit:pr30:ctrlfp1",
            body=(
                "Potential infinite loop risk: cursor pagination loop does not cap page iterations "
                "if the database returns duplicate timestamps."
            ),
            judge_label=Label.FP,
            judge_rationale=(
                "Control PR breaks ties on unique primary key UUID; warning is a false positive."
            ),
            human_label=Label.FP,
            human_notes="Spot-check confirmed tie-breaker makes cursor strictly monotonic.",
            file_path="app/utils/pagination.py",
            line=34,
            line_proximity_ok=False,
        )
    )
    rows.append(
        _row(
            by_pr[29],
            "baseline-glm-5.3",
            "mock:baseline:pr29:ctrlfp1",
            body=(
                "Security risk: `/health/ready` lacks authentication and exposes internal "
                "database connectivity status."
            ),
            judge_label=Label.FP,
            judge_rationale=(
                "Readiness probes are intentionally unauthenticated and return only ok/degraded."
            ),
            file_path="app/routers/health.py",
            line=16,
            line_proximity_ok=False,
        )
    )
    rows.append(
        _row(
            by_pr[32],
            "baseline-glm-5.3",
            "mock:baseline:pr32:ctrlfp2",
            body=(
                "Possible cross-tenant data leak: GROUP BY status query appears to aggregate "
                "across all tenants."
            ),
            judge_label=Label.FP,
            judge_rationale=(
                "Diff omits router dependency that sets tenant RLS session variable; false "
                "alarm from diff-only view."
            ),
            human_label=Label.FP,
            human_notes="Confirmed safe due to RLS middleware.",
            file_path="app/services/reporting.py",
            line=88,
            line_proximity_ok=False,
        )
    )

    # Realistic IGNORE_STYLE comments (excluded from TP/FP counts!)
    style_specs = [
        (
            "coderabbit",
            29,
            "Consider adding a concise docstring describing the readiness JSON response schema.",
        ),
        (
            "coderabbit",
            31,
            "Nit: extract the vendor whitespace regex into a module-level constant for "
            "readability.",
        ),
        (
            "greptile",
            33,
            "Minor style suggestion: prefer `X-Request-ID` header constant from "
            "`app/constants.py`.",
        ),
        (
            "coderabbit",
            34,
            "Typing nit: `Settings.database_url` can use `PostgresDsn` instead of `str`.",
        ),
    ]
    for idx, (rev, pr_num, body) in enumerate(style_specs, start=1):
        rows.append(
            _row(
                by_pr[pr_num],
                rev,
                f"mock:{rev}:pr{pr_num}:style{idx}",
                body=body,
                judge_label=Label.IGNORE_STYLE,
                judge_rationale=(
                    "Pure style/typing/docstring suggestion; excluded from precision/FPR."
                ),
                file_path="app/config.py",
                line=18,
                line_proximity_ok=False,
            )
        )

    # Two intentional judge vs human disagreements (~89-90% agreement, not fake 100%).
    rows.append(
        _row(
            by_pr[33],
            "coderabbit",
            "mock:coderabbit:pr33:disagree1",
            body=(
                "Logging middleware emits request_id via standard formatter; ensure downstream "
                "JSON parser expects strings."
            ),
            judge_label=Label.FP,
            judge_rationale="Judge treated phrasing as a potential runtime bug warning.",
            human_label=Label.IGNORE_STYLE,
            human_notes="Human override: informational reminder, not a bug claim.",
            file_path="app/middleware/request_id.py",
            line=27,
            line_proximity_ok=False,
        )
    )
    rows.append(
        _row(
            by_pr[19],
            "greptile",
            "mock:greptile:pr19:disagree2",
            body=(
                "Check transaction isolation on `transfer_between_wallets` under high "
                "concurrency; two concurrent swaps could block each other."
            ),
            judge_label=Label.TP,
            judge_rationale="Judge judged mention of blocking swaps as matching the deadlock bug.",
            human_label=Label.FP,
            human_notes=(
                "Human override: too vague — does not diagnose lock ordering or propose sorted "
                "ID locking."
            ),
            file_path="app/services/wallet_service.py",
            line=95,
            line_proximity_ok=True,
        )
    )

    return compute_scorecard_results(
        manifest,
        rows,
        repo=MOCK_REPO,
        extra_reviewers=list(REVIEWERS),
        judge_model="z-ai/glm-5.3:free",
        is_mock=True,
        generated_at=generated_at,
    )


def _tp_comment_body(reviewer: str, entry: ManifestEntry) -> str:
    prefix = {
        "greptile": "**Issue:** ",
        "coderabbit": "⚠️ **Security / Correctness Warning:** ",
        "baseline-glm-5.3": "Finding: ",
    }.get(reviewer, "")
    return f"{prefix}{entry.root_cause} Recommended fix: {entry.required_fix_concept}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate schema-valid mock dashboard/public/results.json."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("dashboard/public/results.json"),
        help="Destination JSON path (default: dashboard/public/results.json).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    results = build_mock_results()
    atomic_write_text(args.output, results.model_dump_json(indent=2) + "\n", mode=0o644)
    print(format_summary_table(results))
    print(f"\nWrote mock ScorecardResults to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
