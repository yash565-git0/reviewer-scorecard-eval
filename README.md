# The Reviewer Scorecard

> Reproducible, anti-cheat benchmark evaluating AI pull-request reviewers on real multi-tenant security, authorization, concurrency, and business-logic defects — built on FastAPI, PostgreSQL 16 Row-Level Security, an LLM-as-a-Judge harness, and a static React dashboard.

**[Live Dashboard](https://reviewer-scorecard-eval.012yash789.workers.dev)** · **[Target Repo (`reviewer-scorecard-target`)](https://github.com/yash565-git0/reviewer-scorecard-target)** · **[Architecture](#6-architecture-hld--lld)** · **[Limitations](#8-limitations--honest-findings)** · **[Quickstart](#9-repository-layout--quickstart)**

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Async-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%2B%20RLS-4169E1?logo=postgresql&logoColor=white)
![React + TypeScript](https://img.shields.io/badge/React%20%2B%20Vite-TypeScript-61DAFB?logo=react&logoColor=black)
![Cloudflare Workers](https://img.shields.io/badge/Deployed-Cloudflare%20Workers-F38020?logo=cloudflare&logoColor=white)

---

## 1. Benchmark Results

Evaluated on **34 PRs** (**28 buggy**, **6 clean controls**) opened against a live multi-tenant FastAPI + PostgreSQL 16 repository. Every finding is graded strictly against a private ground-truth manifest via **Sarvam `glm5.3`** with optional human spot-check overrides.

| Reviewer | Coverage | TP | FP | FN | Precision | Recall | F1 | Control FPR ↓ |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (`nemotron-3.5-lightning`, diff-only)** | 34/34 | 25 | **6** | 3 | **80.6%** | 89.3% | **84.8%** | **16.7%** (1/6) |
| **Greptile** *(repo-context bot)* | 34/34 | **26** | 12 | **2** | 68.4% | **92.9%** | 78.8% | **16.7%** (1/6) |
| **Sourcery** *(GitHub PR bot)* | 29/34 *(34 guides)* | 23 | 30 | 5 | 43.4% | 82.1% | 56.8% | 33.3% (2/6) |

![F1 Score by Vulnerability Class](docs/charts/f1-by-bug-class.svg)

![Signal vs Noise Breakdown](docs/charts/finding-breakdown.svg)

- **Repo context wins concurrency:** Greptile caught **6/6 race conditions (100% F1)** and posted the highest recall (**92.9%**); the diff-only baseline caught **4/6**.
- **Diff-only LLMs set a high precision bar:** Nemotron 3.5 Lightning led overall **F1 (84.8%)** and **Precision (80.6%)** with 2× fewer FPs than Greptile and 5× fewer than Sourcery.
- **High recall ≠ low noise:** Sourcery hit **8/8 recall on `broken_auth`** in under 3 minutes, at the cost of **30 FPs (43.4% precision)**.

---

## 2. Dashboard Screenshots

Live deployment: **[https://reviewer-scorecard-eval.012yash789.workers.dev](https://reviewer-scorecard-eval.012yash789.workers.dev)** — static Vite bundle backed exclusively by `dashboard/public/results.json`.

![Desktop Dashboard Overview](docs/screenshots/dashboard-desktop.png)

<table>
  <tr>
    <td width="50%">
      <strong>Audit Drawer — Greptile (PR #1)</strong>
      <img src="docs/screenshots/audit-drawer-greptile.png" alt="Audit Detail Drawer — Greptile"/>
    </td>
    <td width="50%">
      <strong>Audit Drawer — Sourcery (PR #1)</strong>
      <img src="docs/screenshots/audit-drawer-sourcery.png" alt="Audit Detail Drawer — Sourcery"/>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/screenshots/dashboard-mobile.png" width="320" alt="Mobile Responsive Dashboard"/>
</p>

---

## 3. Why This Benchmark Exists

Most PR-bot evaluations grade isolated single-file snippets. Real production regressions happen at **system boundaries** — database locks, tenant isolation layers, role guards, and multi-step financial state machines. Three invariants keep this benchmark honest:

1. **Zero-leak repository separation:** Ground-truth manifests, unified patches, grading scripts, and failing security tests stay strictly in this private repo. The public target repo (`reviewer-scorecard-target`) contains only neutral product code, enforced automatically by `scripts/check_leaks.py` across paths, contents, branch names, commit messages, PR descriptions, and all 34 branch diffs.
2. **Dynamic DB reproduction, not static guessing:** Every buggy PR is verified against real **PostgreSQL 16** with `FORCE ROW LEVEL SECURITY` enabled on a non-superuser role (`app_user`). All **28/28 buggy PRs** fail their private test with a clean `AssertionError` on the PR branch and pass on `main`; all **6/6 control PRs** pass baseline and regression tests.
3. **Controlled diff-only baseline:** Comparing SaaS PR bots against a plain `git diff` LLM isolates where whole-repository indexing actually adds signal vs. noise.

---

## 4. What Was Built

### Target Service — LedgerFlow API (`reviewer-scorecard-target`)
Multi-tenant **Invoice & Wallet Ledger** built with Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 (async) + `asyncpg`, Alembic, `PyJWT` (HS256), `bcrypt`, and Docker Compose (**22 REST endpoints**). Clean `main` enforces:
- `FORCE ROW LEVEL SECURITY` on all 6 tables via `app_user` (`NOSUPERUSER`, `NOBYPASSRLS`) and `set_config('app.current_tenant_id', ..., true)`.
- Narrow `SECURITY DEFINER` function `auth_lookup_user(p_email text)` for pre-tenant login lookup.
- RBAC (`admin` / `member` / `auditor`), consistent `SELECT ... FOR UPDATE` lock ordering (`invoice` → `wallet`), `CHECK` constraints, tenant-scoped idempotency keys, `sort_by` allowlists, and formula-safe CSV export.

### 34-PR Defect Suite

| Class | PRs | Patterns Seeded |
| :--- | :---: | :--- |
| **`injection`** | 7 | f-string SQL search, dynamic `ORDER BY`, unescaped `LIKE`/`ILIKE` wildcard + SQLi, `vendor_name` interpolation, audit export filter SQL, report date-range raw SQL, bulk `IN (...)` formatting |
| **`broken_auth`** | 8 | Cross-tenant invoice IDOR (privileged session + dropped scope), missing `admin` guard on approve, `X-Tenant-Id` header override post-JWT load, missing RLS context on wallet read, `auditor` draft write, `PATCH /users/{id}` role escalation, cross-tenant ledger read via `wallet_id`, unauthenticated audit export |
| **`race`** | 6 | TOCTOU withdrawal double-spend, duplicate invoice payout, lost-update balance adjustment, idempotency-key check-then-insert race, concurrent approval transition race, parallel refund double-credit *(all 6 verified **3/3 deterministic** via `asyncio.gather` on PG16)* |
| **`logic`** | 7 | Negative `amount_cents` allowed, `draft → paid` state skip, truncated basis-point fee rounding, `float` FX precision drift (`108` vs `109`), paying `void`/soft-deleted invoices, reversed adjustment ledger sign, `>` vs `>=` executive threshold boundary |
| **`control`** | 6 | Pagination metadata helpers, `/health` readiness details, monthly currency formatter, invoice DTO display helper, `X-Request-ID` middleware, CSV column formatter extraction *(0 defects)* |

---

## 5. Evaluation Pipeline Components (`eval_harness/`)

| Module | Responsibility |
| :--- | :--- |
| `schemas.py` | Strict Pydantic v2 contracts (`extra="forbid"`) exported to JSON Schema in `schemas/` |
| `openrouter.py` | Shared OpenAI-compatible client (OpenRouter + Sarvam `/v2`) with backoff, key redaction, `strict=False` JSON parsing, and endpoint-gated `reasoning` payload |
| `open_prs.py` | Batched, resumable `gh pr create` runner (`data/pr_state.json`) with HTTP `403`/`429` handling |
| `ingest_comments.py` | Fetches inline, review, and issue comments via `gh api` (`httpx` fallback); normalizes bot logins while preserving non-GitHub reviewers |
| `baseline_reviewer.py` | Diff-only control reviewer running `git diff main..<branch>` PR-by-PR with resumable state |
| `grading.py` | Joins manifest + comments; computes `line_proximity_ok` (±5 lines or symbol match) and `dedup_group`; preserves prior labels on rebuild |
| `judge.py` | Resumable LLM-as-a-Judge with atomic row-by-row CSV/JSON writes, hard anti-TP guardrails, and human agreement % |
| `score.py` | Enforces precedence, deduplication, and exact integer F1; exports mode `0644` `dashboard/public/results.json` |
| `check_leaks.py` / `verify_pr_suite.py` | Anti-cheat scanner and 34-branch PG16 reproduction matrix runner |

---

## 6. Architecture (HLD & LLD)

### High-Level Design (HLD)

```mermaid
flowchart TD
    subgraph PUBLIC["Public Target Repo (reviewer-scorecard-target)"]
        APP["LedgerFlow API (FastAPI + Alembic + HS256 JWT)"]
        DB["PostgreSQL 16 (FORCE RLS · app_user)"]
        PRS["34 Neutral PR Branches (28 Buggy + 6 Clean)"]
        APP --> DB
        PRS -.-> APP
    end

    subgraph BOTS["GitHub PR Bots (Target Repo Only)"]
        GREP["Greptile App (repo context)"]
        SRC["Sourcery App (review + security)"]
    end

    subgraph PRIVATE["Private Eval Repo (reviewer-scorecard-eval)"]
        MAN["manifests/bugs.yaml + specs/ + tests/security/"]
        LEAK["scripts/check_leaks.py"]
        CLI["eval_harness CLI"]
        RES["dashboard/public/results.json"]
        UI["Static React + Vite + Recharts UI"]
        MAN --> CLI --> RES --> UI
        LEAK -.->|"scans tree, git & diffs"| PUBLIC
    end

    subgraph LLM["LLM APIs (OpenAI-Compatible)"]
        OR["OpenRouter · nemotron-3.5-lightning:free (Baseline)"]
        SAR["Sarvam /v2 · glm5.3 (Judge)"]
    end

    CF["Cloudflare Workers<br/>reviewer-scorecard-eval.012yash789.workers.dev"]

    PRS --> GREP & SRC
    GREP & SRC -->|"gh api"| CLI
    OR <-->|"git diff only"| CLI
    SAR <-->|"ground truth + rubric"| CLI
    UI --> CF
```

### Low-Level Design (LLD) — Multi-Tenant LedgerFlow Schema

```mermaid
erDiagram
    TENANTS ||--o{ USERS : "contains"
    TENANTS ||--o{ WALLETS : "owns"
    TENANTS ||--o{ INVOICES : "owns"
    TENANTS ||--o{ LEDGER_ENTRIES : "owns"
    TENANTS ||--o{ AUDIT_LOGS : "owns"
    USERS ||--o{ INVOICES : "created_by"
    USERS ||--o{ AUDIT_LOGS : "actor_id"
    WALLETS ||--o{ LEDGER_ENTRIES : "records"
    INVOICES ||--o{ LEDGER_ENTRIES : "optional ref"

    TENANTS {
        uuid id PK
        string name
        string plan "free | pro | enterprise"
    }
    USERS {
        uuid id PK
        uuid tenant_id FK "FORCE RLS"
        string email UK
        string hashed_password "bcrypt"
        string role "admin | member | auditor"
    }
    WALLETS {
        uuid id PK
        uuid tenant_id FK "FORCE RLS"
        bigint balance_cents "CHECK >= 0"
        varchar currency "USD|EUR|GBP|CAD"
    }
    INVOICES {
        uuid id PK
        uuid tenant_id FK "FORCE RLS"
        uuid created_by FK
        bigint amount_cents "CHECK > 0"
        bigint fee_cents "CHECK >= 0"
        string status "draft|submitted|approved|paid|void"
        boolean is_deleted
        string idempotency_key "unique/tenant"
    }
    LEDGER_ENTRIES {
        uuid id PK
        uuid tenant_id FK "FORCE RLS (RO+INS)"
        uuid wallet_id FK
        uuid invoice_id FK "nullable"
        bigint delta_cents
        string entry_type
        string idempotency_key "unique/tenant"
    }
    AUDIT_LOGS {
        uuid id PK
        uuid tenant_id FK "FORCE RLS (RO+INS)"
        uuid actor_id FK
        string action
        jsonb details
    }
```

### Low-Level Design (LLD) — Grading & Scoring Sequence

```mermaid
sequenceDiagram
    actor Op as Operator
    participant GH as GitHub PRs
    participant Ing as ingest_comments.py
    participant Base as baseline_reviewer.py
    participant Grd as grading.py
    participant Jdg as judge.py (Sarvam glm5.3)
    participant Scr as score.py
    participant UI as Dashboard (CF Workers)

    Op->>GH: open_prs.py (34 PRs, resumable)
    Op->>Ing: fetch inline, review & summary comments
    Ing-->>Op: data/raw_comments.json
    Op->>Base: git diff main..<branch>
    Base-->>Op: merge baseline findings
    Op->>Grd: join manifest + comments (±5 lines, dedup_group)
    Grd-->>Op: data/grading_sheet.csv + .json
    loop Each unlabeled inline row
        Jdg->>Jdg: TP | FP | IGNORE_STYLE (atomic save + 429 resume)
    end
    Op-->>Grd: optional human_label overrides
    Op->>Scr: human_label > judge_label · dedup 1 TP/PR
    Scr-->>UI: dashboard/public/results.json (mode 0644)
```

---

## 7. Methodology & Quality Gates

### Scoring Formulas
- **Precision** = `TP / (TP + FP)` · **Recall** = `TP / (TP + FN)` · **F1** = `2·TP / (2·TP + FP + FN)` *(exact integer formula)*
- **Control FPR** = `Control PRs with ≥ 1 FP / Total Control PRs`
- **TP rule:** Within **±5 lines** of pinned `line_range` (or summary naming target file/function) **and** correct root cause; multiple TPs on the same PR collapse to **1 TP**.
- **Roll-ups & nits:** Summary/review roll-up duplicates and style/test-coverage nits are labeled `IGNORE_STYLE` and excluded from TP/FP.
- **Label precedence:** `human_label` overrides `judge_label` when populated.

### Independent Verification Rigor
Each component was built in waves, audited by an **independent verifier** (never self-graded), and gated on a full **system integration pass** (`34/34` PR matrix, zero leaks across all branch diffs, E2E eval dry-run, ESLint + `tsc --noEmit` + Vite build + live browser QA) before pushing to GitHub. Real defects caught and fixed by verification:
1. **`grading.py`:** Unconditional `basename in body` fallback bypassed generic-filename (`utils.py`) and word-boundary checks.
2. **`openrouter.py` / `ingest_comments.py`:** Network-error exception chaining (`from exc`) risked leaking API keys in full tracebacks (`from None` + `field(repr=False)`).
3. **`score.py`:** Computing F1 from pre-rounded P/R drifted by `0.0001` on small counts (switched to exact `2·TP / (2·TP + FP + FN)`).
4. **PR #6 (`injection`):** Unused `Invoice` import (`F401`) and a SQLi test payload triggering a syntax/500 error instead of a true row-leak bypass.

---

## 8. Limitations & Honest Findings

- **Small corpus (`n=34`):** Each PR shifts Recall by `3.6%` (`1/28`) and Control FPR by `16.7%` (`1/6`). Treat rankings as directional, not statistically definitive.
- **Judge audit sample (`n=3`):** The 3 `human_label` entries were *deliberate overrides* on Greptile's missing-test P2 comments (`PR #29, #30, #32`), not a random audit sample — hence `0/3` agreement shown in the UI badge. A blinded 30-row human sample is the planned next step to measure true judge reliability.
- **Why the diff-only baseline scored so strongly:** Most v1 PRs modify 1–2 files where the defect is locally visible without graph indexing. **Greptile's 100% on `race` vs. 66.7% diff-only** demonstrates where whole-repo context genuinely separates itself.
- **Single-model judge & baseline:** Results reflect `glm5.3` judging and `nemotron-3.5-lightning:free` baseline behavior; multi-judge ensembling would reduce single-model bias.

---

## 9. Repository Layout & Quickstart

```text
reviewer-scorecard-eval/
├── manifests/          # bugs.yaml (34 PRs, pinned line ranges) + neutral pr_descriptions/
├── specs/              # Unified .patch specs by class (injection, broken_auth, race, logic, control)
├── tests/              # harness/ (unit tests) + security/ (34 private PG16 repro & control tests)
├── eval_harness/       # schemas, openrouter, open_prs, ingest_comments, baseline, grading, judge, score
├── scripts/            # check_leaks.py, verify_pr_suite.py, export_schemas.py, generate_readme_charts.py
├── schemas/            # Exported JSON Schemas mirrored by dashboard/src/types/results.ts
├── data/               # grading_sheet.csv + grading_sheet.json (auditable row-level verdicts)
├── docs/               # charts/ (SVG) + screenshots/ (desktop, audit drawer, mobile)
└── dashboard/          # Static React + Vite + Tailwind v4 + Recharts + TypeScript UI
```

```bash
# 1. Install harness & configure secrets (.env is gitignored)
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp .env.example .env

# 2. Verify zero leaks & all 34 target PR branches against PostgreSQL 16
.venv/bin/python scripts/check_leaks.py \
  --target-dir ../reviewer-scorecard-target --check-git --pr-descriptions-dir manifests/pr_descriptions
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/verify_pr_suite.py \
  --target-dir ../reviewer-scorecard-target --manifest manifests/bugs.yaml \
  --python ../reviewer-scorecard-target/.venv/bin/python \
  --database-url postgresql+asyncpg://app_user:app_password@localhost:5432/ledgerflow

# 3. Run collection -> grading -> judge -> scoring -> charts
.venv/bin/python -m eval_harness.open_prs --repo yash565-git0/reviewer-scorecard-target --batch-size 5 --delay-seconds 3
.venv/bin/python -m eval_harness.ingest_comments --repo yash565-git0/reviewer-scorecard-target --map "sourcery-ai[bot]=sourcery"
.venv/bin/python -m eval_harness.baseline_reviewer --target-dir ../reviewer-scorecard-target --reviewer-name baseline-nemotron-3.5-lightning
.venv/bin/python -m eval_harness.grading --manifest manifests/bugs.yaml --comments data/raw_comments.json --csv data/grading_sheet.csv --json data/grading_sheet.json
.venv/bin/python -m eval_harness.judge --sheet data/grading_sheet.csv --json-sync data/grading_sheet.json
.venv/bin/python -m eval_harness.score --manifest manifests/bugs.yaml --sheet data/grading_sheet.csv --comments data/raw_comments.json --output dashboard/public/results.json
.venv/bin/python scripts/generate_readme_charts.py

# 4. Lint, typecheck & build dashboard (Cloudflare Workers: root=/dashboard, build=`npm run build`, assets=`dist`)
cd dashboard && npm install && npm run lint && npx tsc --noEmit && npm run build
```

> **License & Hygiene:** `reviewer-scorecard-target` is MIT-licensed. `.env`, API tokens, and raw scrape state are gitignored. All published metrics trace directly to `dashboard/public/results.json` and `data/grading_sheet.csv`.
