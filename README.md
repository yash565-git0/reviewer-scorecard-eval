# The Reviewer Scorecard — Evaluation Harness

Private evaluation harness, ground-truth manifests, OpenRouter LLM-as-a-Judge pipeline, diff-only baseline reviewer, anti-cheat scanner, and dashboard data exporter for **The Reviewer Scorecard**.

> **Anti-Cheat Rule (NFR-2):** Never copy `manifests/`, `specs/`, `tests/security/`, grading sheets, or evaluation terms into the public target repository (`reviewer-scorecard-target/`). Always run `scripts/check_leaks.py` before opening PRs.

---

## 1. Environment Setup

```bash
cd /home/antigravity/reviewer-scorecard-eval
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env
```

Edit `.env` (gitignored — never commit secrets):

```dotenv
OPENROUTER_API_KEY=<your-openrouter-key>
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
JUDGE_MODEL=z-ai/glm-5.3:free
BASELINE_MODEL=z-ai/glm-5.3:free
OPENROUTER_REASONING_EFFORT=low
OPENROUTER_MAX_TOKENS=2048
GITHUB_TARGET_REPO=yash565-git0/reviewer-scorecard-target
```

Authenticate GitHub CLI (`gh`):

```bash
gh auth status
```

---

## 2. Target Repo Setup & GitHub App Installation

1. Ensure the public target repository (`reviewer-scorecard-target`) is **public** and includes an **MIT `LICENSE`** file so open-source free tiers apply.
2. Install **CodeRabbit** and **Greptile** GitHub Apps on **`reviewer-scorecard-target` ONLY** — do **NOT** grant either app access to `reviewer-scorecard-eval` or any private repository.
3. Run the anti-cheat leak scanner before pushing branches or opening PRs:

```bash
.venv/bin/python scripts/check_leaks.py \
  --target-dir ../reviewer-scorecard-target \
  --check-git \
  --pr-descriptions-dir specs
```

Exit code `0` confirms zero leaked terms in paths, file contents, branch names, commit messages, or PR description markdown files.

---

## 3. Optional: Verify Seeded PR Branches Against Postgres 16

With PostgreSQL 16 running (e.g., via `docker compose up -d db` in `reviewer-scorecard-target`):

```bash
.venv/bin/python scripts/verify_pr_suite.py \
  --target-dir ../reviewer-scorecard-target \
  --manifest manifests/bugs.yaml \
  --database-url postgresql+asyncpg://postgres:postgres@localhost:5432/scorecard \
  --output data/pr_verification.json
```

The runner checks out each branch, asserts buggy PRs fail cleanly (`AssertionError` / non-import error) and control PRs pass baseline + control tests, and always restores `main` in a `finally:` block.

---

## 4. Open PRs in Rate-Limit-Aware Batches

CodeRabbit's free tier enforces roughly **1 PR/hour**. Preview first with `--dry-run`:

```bash
.venv/bin/python -m eval_harness.open_prs \
  --repo yash565-git0/reviewer-scorecard-target \
  --batch-size 1 \
  --delay-seconds 3600 \
  --dry-run
```

Run live (resumable via `data/pr_state.json`, which records `manifest_pr_number -> github_pr_number`):

```bash
.venv/bin/python -m eval_harness.open_prs \
  --repo yash565-git0/reviewer-scorecard-target \
  --batch-size 1 \
  --delay-seconds 3600 \
  --state-file data/pr_state.json
```

Open a subset manually if pacing across days:

```bash
.venv/bin/python -m eval_harness.open_prs --pr-numbers 1,2,3 --batch-size 1 --delay-seconds 3600
```

If HTTP `403`/`429` occurs, progress is saved to `data/pr_state.json`; re-run the same command later to resume without duplicating PRs.

---

## 5. Collect Bot PR Comments (`ingest_comments.py`)

Fetches inline review comments, PR review bodies, and top-level issue/summary comments using `gh api` (falling back to `httpx` with `GITHUB_TOKEN` if `gh` is unavailable). Bot logins are normalized automatically (`coderabbitai[bot]` → `coderabbit`, `greptile-apps[bot]` → `greptile`). Existing non-GitHub reviewers (such as `baseline-glm-5.3`) are preserved on merge.

```bash
.venv/bin/python -m eval_harness.ingest_comments \
  --repo yash565-git0/reviewer-scorecard-target \
  --state-file data/pr_state.json \
  --output data/raw_comments.json \
  --resume
```

Add `--dry-run` to preview, `--map bot_login[bot]=custom-name` for extra bots, or `--use-httpx` to force REST fallback.

---

## 6. Run the Diff-Only Baseline Reviewer (`baseline_reviewer.py`)

Runs Reviewer #3 (`baseline-glm-5.3`) on `git diff main..<branch>` **only** (no whole-repo context) via OpenRouter (`reasoning_effort=low`, `max_tokens=2048`). Saves progress PR-by-PR and tracks 0-finding PRs in `data/baseline_state.json`.

```bash
# Preview diff sizes first
.venv/bin/python -m eval_harness.baseline_reviewer \
  --target-dir ../reviewer-scorecard-target \
  --dry-run

# Run live (stay inside OpenRouter's 50 req/day free tier with --limit)
.venv/bin/python -m eval_harness.baseline_reviewer \
  --target-dir ../reviewer-scorecard-target \
  --output data/raw_comments.json \
  --limit 20
```

If HTTP `429` is returned, completed PRs remain safely saved; re-run the same command to resume.

---

## 7. Build the Grading Worksheet (`grading.py`)

Joins `manifests/bugs.yaml` with `data/raw_comments.json`, computes `line_proximity_ok` (±5 lines for inline comments, file/function match for summaries) and `dedup_group` (`pr<N>:<reviewer>`), and writes both CSV and JSON. Re-running preserves any existing `judge_label`, `judge_rationale`, `human_label`, and `human_notes`.

```bash
.venv/bin/python -m eval_harness.grading \
  --manifest manifests/bugs.yaml \
  --comments data/raw_comments.json \
  --csv data/grading_sheet.csv \
  --json data/grading_sheet.json
```

---

## 8. Run LLM-as-a-Judge (`judge.py`) — 50 req/day Resumable Workflow

Uses `JUDGE_MODEL` (default `z-ai/glm-5.3:free`), `reasoning_effort=low`, `max_tokens=2048`. Writes progress **atomically row-by-row** to `data/grading_sheet.csv` and syncs `data/grading_sheet.json`. Already-judged rows are skipped automatically on resume.

```bash
# Dry-run preview
.venv/bin/python -m eval_harness.judge --sheet data/grading_sheet.csv --dry-run

# Judge up to 40 rows today (leaves headroom under 50 req/day free tier)
.venv/bin/python -m eval_harness.judge \
  --sheet data/grading_sheet.csv \
  --json-sync data/grading_sheet.json \
  --limit 40
```

On HTTP `429` / daily quota exhaustion, `judge.py` stops cleanly, reports judged/skipped/remaining counts, prints agreement % against any `human_label` rows, and prints the exact resume command for the next day.

### Optional Human Spot-Check Overrides

To audit the LLM judge, open `data/grading_sheet.csv` and fill `human_label` (`TP`, `FP`, or `IGNORE_STYLE`) and optional `human_notes` on a sample of rows (leave blank for rows that rely on `judge_label`):

- **`human_label` present:** overrides `judge_label` as the effective label and counts toward `judge_agreement`.
- **`human_label` blank:** `judge_label` is used as the primary label.

---

## 9. Compute Final Metrics (`score.py`)

Strict deduplication rules:
- Multiple `TP` comments from the same reviewer on the same buggy PR count as **1 TP**.
- `IGNORE_STYLE` comments are excluded from `TP` and `FP` counts.
- Buggy PR with 0 TPs → `FN`.
- Control PR with ≥1 `FP` → counted in `control_fpr = control_prs_flagged / control_prs_total`.
- Zero denominators safely evaluate to `0.0`.

```bash
.venv/bin/python -m eval_harness.score \
  --manifest manifests/bugs.yaml \
  --sheet data/grading_sheet.csv \
  --comments data/raw_comments.json \
  --output dashboard/public/results.json
```

---

## 10. Generate Mock Data & Build Dashboard

Generate schema-valid demo results (`is_mock: true`, 34 PRs, 3 reviewers) at any time:

```bash
.venv/bin/python -m eval_harness.generate_mock_results --output dashboard/public/results.json
```

Build the static dashboard:

```bash
cd dashboard
npm install
npm run build
```

---

## 11. Development Checks

```bash
.venv/bin/ruff check .
.venv/bin/pytest -v
```
