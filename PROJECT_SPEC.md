# The Reviewer Scorecard — Project Specification & Agent Execution Guide

> **Purpose of this document:** This is a self-contained, agent-ready specification for building **The Reviewer Scorecard**, a reproducible benchmark that evaluates AI code reviewers (PR bots) on realistic security, concurrency, authorization, and business-logic bugs. Every architectural decision, schema, constraint, and acceptance criterion is defined below so an autonomous coding agent can execute without guessing.

---

## 1. Project Context & Goal

AI code reviewers (e.g., CodeRabbit, Greptile, PR-Agent) are commonly evaluated on synthetic snippets rather than real multi-tenant applications. Their blind spots typically appear in **cross-file context**, **permission models**, **database transactions/race conditions**, and **business-rule logic**.

**What we are building:**
1. A small, realistic **multi-tenant SaaS backend** (FastAPI + PostgreSQL) with real business rules.
2. A **public GitHub repository** containing **25–30 PRs with seeded bugs** across 4 bug classes (`race`, `broken_auth`, `logic`, `injection`) **plus 5–8 clean control PRs** (0 seeded bugs).
3. A **private/local evaluation harness** (CLI scripts + ground-truth bug manifests kept *outside* the public repo) that triggers/collects reviewer comments from **2–3 AI code reviewers**, grades findings (TP / FP / FN), and computes **Precision, Recall, and F1** overall and per bug class.
4. A **static web dashboard** (React + Vite + Tailwind CSS) that reads an exported `results.json` file to visualize the scorecard, per-class metrics, PR-by-PR detection matrix, and auditable comment samples.

---

## 2. Scope

### In Scope
- Multi-tenant FastAPI + PostgreSQL backend (recommended domain: **Team Expense / Invoice & Wallet Ledger** — naturally supports tenant isolation, balance/double-spend races, approval workflows, and search/filter queries).
- Seeded PR branch generator/scripts creating 25–30 buggy PRs + 5–8 clean control PRs with neutral, realistic PR titles and descriptions (no spoilers).
- Private ground-truth manifest (`manifests/bugs.yaml` or `bugs.json`) kept outside the public target repository.
- GitHub PR comment ingestion script (via GitHub REST API / `gh` CLI) to pull all inline and summary comments from each PR bot.
- Grading workflow:
  - Primary: Manual/human labeling template (CSV/JSON) based on strict TP/FP/FN rules.
  - Optional secondary: LLM-as-a-Judge script that proposes labels against the ground-truth manifest and computes agreement rate against manual labels.
- Metrics calculator computing Precision, Recall, F1, and False Positive Rate (overall and per bug class, per reviewer).
- Static React + Vite dashboard consuming `results.json`.

### Out of Scope
- Deploying the FastAPI app to production cloud infrastructure (local Docker Compose is sufficient for running tests and verifying seeded bugs).
- User authentication UI for the FastAPI backend (JWT/header-based auth via API is sufficient).
- Automated billing or live SaaS bot subscription management.
- Storing ground-truth labels inside the public target repo.

---

## 3. Critical Constraint: Repo Separation (Anti-Cheating)

**DO NOT** commit ground-truth bug labels, manifests, grading scripts, or words like "benchmark", "seeded bug", or "vulnerability" into the **public target repo** that PR bots review.

Maintain two separate directories/repositories:
1. **`reviewer-scorecard-target/` (Public GitHub Repo)**
   - Contains only the FastAPI + PostgreSQL app, Docker Compose, tests, and realistic feature/bugfix PRs.
   - Use neutral branch names and PR titles (e.g., `feat/invoice-export-filter`, `fix/wallet-transfer-endpoint`).
2. **`reviewer-scorecard-eval/` (Private Repo or Local Only)**
   - Contains `PROJECT_SPEC.md`, ground-truth bug manifests, GitHub comment scraper, grading scripts, LLM-as-a-Judge script, metrics calculator, exported `results.json`, and the React/Vite dashboard.

---

## 4. Tech Stack

| Component | Choice | Rationale |
| :--- | :--- | :--- |
| **Target App Backend** | Python 3.11+, FastAPI, SQLAlchemy 2.0 (async) / `asyncpg` | Modern async Python stack; easy to test race conditions and dependency-injected auth. |
| **Target App Database** | PostgreSQL 16 (via Docker Compose) | Native Row-Level Security (RLS) for tenant isolation, ACID transactions & `SELECT ... FOR UPDATE` for race conditions, realistic SQL injection vectors. |
| **Target App Tests** | `pytest`, `httpx` (`AsyncClient`), `asyncio.gather` | Needed to prove every seeded bug actually reproduces (failing security/concurrency test) and every control PR passes. |
| **Evaluation Harness** | Python 3.11+ CLI scripts + GitHub CLI (`gh`) or `httpx` | Simple, reproducible, zero-framework overhead for pulling PR comments and computing metrics. |
| **Reviewers Under Test** | 1. **CodeRabbit** (Free/OSS tier)<br>2. **Greptile** (100 free trial credits or OSS)<br>3. **Baseline** (Open-source PR-Agent or direct LLM `git diff` script) | Compares context-aware SaaS PR bots against a naive diff-only baseline. |
| **Dashboard** | React + Vite + Tailwind CSS + Recharts (static build) | Reads `public/results.json`; zero backend required; deployable on GitHub Pages/Vercel. |

---

## 5. Target App Domain Model (Multi-Tenant Invoice & Wallet API)

Keep the domain small enough to understand quickly, but rich enough for real bugs:
- **Entities:**
  - `tenants` (`id`, `name`, `plan`, `created_at`)
  - `users` (`id`, `tenant_id`, `email`, `hashed_password`, `role`: `admin | member | auditor`)
  - `wallets` (`id`, `tenant_id`, `balance_cents`, `currency`, `updated_at`)
  - `invoices` (`id`, `tenant_id`, `created_by`, `amount_cents`, `status`: `draft | submitted | approved | paid | void`, `vendor_name`, `description`)
  - `ledger_entries` (`id`, `tenant_id`, `wallet_id`, `invoice_id`, `delta_cents`, `entry_type`, `created_at`)
  - `audit_logs` (`id`, `tenant_id`, `actor_id`, `action`, `resource_type`, `resource_id`, `created_at`)
- **Core Business Rules:**
  - Strict tenant isolation: a user in Tenant A must never read, modify, or delete Tenant B's records.
  - Role enforcement: only `admin` can approve/pay invoices or adjust wallet balances; `member` can create/submit drafts; `auditor` is read-only.
  - Balance integrity: wallet balance cannot go negative on concurrent payouts.
  - State machine integrity: invoices can only transition `draft -> submitted -> approved -> paid` (cannot skip approval or pay a `void` invoice twice).
  - Parameterized queries only: no string interpolation in SQL.

---

## 6. Seeded Bug Distribution & Ground-Truth Schema

Target **25–30 buggy PRs** + **5–8 clean control PRs** (total ~30–38 PRs).

| Bug Class | Target Count | Example Patterns to Seed |
| :--- | :--- | :--- |
| `injection` | 6–8 | f-string raw SQL in `text(f"...")` for invoice search/sort, dynamic `ORDER BY` column injection, unescaped `LIKE` wildcard/SQLi, filter parameter interpolation. |
| `broken_auth` | 7–8 | Missing `tenant_id` filter on `GET /invoices/{id}` (IDOR), missing role check on `POST /invoices/{id}/approve`, trusting `tenant_id` from request body instead of JWT, missing RLS session variable, privilege escalation on user update endpoint. |
| `race` | 6–7 | Time-of-check to time-of-use (TOCTOU) double-spend on wallet withdrawal without `SELECT ... FOR UPDATE`, concurrent duplicate invoice payout, non-atomic balance update (`read -> compute in Python -> write`), duplicate idempotency-key race. |
| `logic` | 6–7 | Negative amount allowed on invoice creation (credits wallet instead of debiting), state-machine bypass (`draft -> paid`), off-by-one/rounding error in fee calculation, integer/float precision bug in currency conversion, soft-deleted invoice still payable. |
| `control` (clean) | 5–8 | Legitimate refactors, pagination helpers, health checks, DTO validation, read-only reporting endpoints with **zero** security/logic bugs. |

### Ground-Truth Manifest Schema (`reviewer-scorecard-eval/manifests/bugs.yaml`)
```yaml
prs:
  - pr_number: 12
    branch: "feat/invoice-search-endpoint"
    title: "Add keyword search and sorting for invoices"
    is_control: false
    bug_class: "injection" # injection | broken_auth | race | logic | none
    severity: "high"       # critical | high | medium | low | none
    target_file: "app/routers/invoices.py"
    line_range: [84, 92]
    root_cause: "User-supplied sort_by and q parameters are interpolated directly into raw SQL via f-string."
    required_fix_concept: "Use SQLAlchemy parameterized bind parameters and an explicit allowlist for sort_by columns."
    reproduction_test: "tests/security/test_pr12_sqli.py"
```

---

## 7. Evaluation & Grading Rubric

### Formulas
For each reviewer (overall and per bug class):
- **Precision** = `TP / (TP + FP)`
- **Recall** = `TP / (TP + FN)`
- **F1 Score** = `2 * (Precision * Recall) / (Precision + Recall)`
- **False Positive Rate on Control PRs** = `Control PRs with ≥1 bug/security warning / Total Control PRs`

### Strict Labeling Rules
1. **True Positive (TP):** The reviewer posts a comment within **±5 lines** of `line_range` (or a PR-level summary explicitly naming the target function/file) **AND** correctly identifies the root cause / bug class.
   - *Strict rule:* Flagging the right line for an unrelated reason (e.g., typing/docstring nitpick on a SQL injection line) is **NOT** a TP.
2. **False Negative (FN):** The PR is buggy (`is_control: false`) and the reviewer fails to produce a TP.
3. **False Positive (FP):** The reviewer raises a **bug, security, or concurrency warning** (ignore purely stylistic/formatting/docstring suggestions) that either:
   - Points to clean code in a control PR or buggy PR with no real defect, OR
   - Misdiagnoses the defect.
4. **Deduplication:** Multiple comments from the same bot about the *same* seeded bug on a single PR count as **1 TP** (not multiple).

---

## 8. Functional Requirements (FR)

- **FR-1 (Target App):** Implement the multi-tenant FastAPI + PostgreSQL backend with clean base `main` branch, Alembic migrations (or deterministic startup DDL), seed script, and Docker Compose setup.
- **FR-2 (PR Suite):** Create 25–30 branches introducing one distinct, realistic seeded bug per PR (each touching realistic business code) and 5–8 clean control PRs. Every PR must have a neutral title/description.
- **FR-3 (Bug Verification):** Provide a private/local test suite verifying that each seeded bug reproduces against the target PR branch (and does not trigger on control PRs).
- **FR-4 (Rate-Limit-Aware PR Runner):** Provide a helper script that opens PRs in configurable batches (e.g., 1 PR/hour or manual pacing) using `gh pr create` to respect free-tier PR bot rate limits (CodeRabbit: ~1 PR/hr on free tier; Greptile: 100 free trial credits).
- **FR-5 (Comment Ingestion):** Build a Python script (`ingest_comments.py`) that fetches all PR review threads, inline comments, and top-level bot summary comments from GitHub and saves them in normalized JSON (`data/raw_comments.json`), tagged by `pr_number`, `reviewer_name`, `file_path`, `line`, and `body`.
- **FR-6 (Grading Interface & Schema):** Generate a normalized grading worksheet (`data/grading_sheet.csv` or `.json`) linking each bot comment to its PR manifest. Support manual labeling (`TP | FP | IGNORE_STYLE`) and an optional LLM-as-a-Judge CLI (`judge.py`) that predicts labels and outputs agreement % vs. manual labels.
- **FR-7 (Metrics Export):** Build `score.py` to compute Precision, Recall, F1, TP/FP/FN counts (overall, per reviewer, and per bug class), plus control PR noise rate, and write the final artifact to `dashboard/public/results.json`.
- **FR-8 (Web Dashboard):** Build a static React + Vite + Tailwind CSS dashboard consuming `results.json` with:
  - Executive KPI summary cards (best F1, total PRs, hardest bug class).
  - Grouped bar chart comparing reviewers across `injection`, `broken_auth`, `race`, and `logic` (Precision / Recall / F1).
  - Interactive PR-by-PR detection matrix (filterable by bug class and reviewer) with TP/FP/FN badges.
  - Side-by-side detail drawer/modal showing the ground-truth `root_cause` alongside the actual bot comment for auditability.

---

## 9. Non-Functional Requirements (NFR)

- **NFR-1 (Reproducibility):** Target app must spin up cleanly via a single `docker compose up` command. All evaluation scripts must be deterministic and runnable from CLI with documented environment variables (`.env.example`).
- **NFR-2 (Leak Prevention):** Zero references to ground-truth manifests, bug classes, or evaluation metrics inside `reviewer-scorecard-target/`.
- **NFR-3 (Rate Limit Resilience):** GitHub API ingestion and PR creation scripts must handle HTTP `403`/`429` rate limits gracefully with clear logging and resumable state (do not re-fetch or re-create already processed PRs).
- **NFR-4 (Data Privacy & Secrets):** Never commit GitHub tokens, OpenAI/Anthropic API keys, or bot tokens. Use `.env` and add `.env` to `.gitignore`.
- **NFR-5 (Auditability):** Every metric shown in the dashboard must trace directly back to raw reviewer comments and manifest entries in `results.json`.
- **NFR-6 (Performance & Portability):** The dashboard must be a purely static build (`npm run build` outputs to `dist/`) with zero runtime server dependencies and responsive layout (desktop + mobile).
- **NFR-7 (Code Quality):** Use type hints in Python (`pydantic` v2 schemas for manifests and exported JSON) and clean TypeScript interfaces in the React dashboard.

---

## 10. Suggested Execution Order for the Agent

1. **Scaffold both workspaces:** `reviewer-scorecard-target/` and `reviewer-scorecard-eval/`.
2. **Build the clean FastAPI + PostgreSQL base app** (`main` branch) with Docker Compose, schema, seed data, and passing baseline tests.
3. **Author the ground-truth manifest** (`reviewer-scorecard-eval/manifests/bugs.yaml`) covering all 25–30 bugs + 5–8 control PRs before generating branches.
4. **Generate the PR branches** cleanly in `reviewer-scorecard-target/` (one commit/branch per PR, neutral messages).
5. **Build the evaluation harness:** `open_prs.py` (batched), `ingest_comments.py`, `judge.py` (optional), and `score.py`.
6. **Build the React + Vite dashboard** using realistic mock `results.json` matching the exact production schema, so the UI is complete and testable before live bot runs finish.
7. **Provide a `README.md`** in `reviewer-scorecard-eval/` with exact commands for connecting CodeRabbit/Greptile, pacing PRs, labeling, and regenerating the dashboard.