# 🛡️ prod-guard: AI Production Breaking-Change Assessment Agent

> **One PR check for every project, in any language:** production-breaking changes, security issues, vulnerable dependencies, leaked secrets and code quality. Each finding comes with how to fix it, and line-level ones get an inline GitHub suggestion.  
> AI review via NVIDIA NIM (default `moonshotai/kimi-k3.1-pro`) plus **Semgrep**, **Trivy** and **Gitleaks**, automated in **GitHub Actions**.

> **Rolling it out to all your projects?** See [TEMPLATE_SETUP.md](TEMPLATE_SETUP.md): a template repository for new projects, a one-line installer for existing ones, and the branch-protection settings that make it block merges.

---

## 💥 Why Traditional CI Misses Production Outages

Pull Requests often pass all unit, integration, and lint checks in CI, yet still trigger severe downtime upon deployment. Why?

| CI Test Environment | Live Production Deployment Reality |
| :--- | :--- |
| Single isolated container or test runner | **Rolling deployment**: Pod V1 (old) and Pod V2 (new) run **simultaneously** for 15-30 mins |
| Empty or freshly migrated test database | Millions of existing rows where `ALTER TABLE ADD NOT NULL` fails or locks tables |
| Mocked third-party / external consumers | Active mobile apps and legacy clients expecting previous API responses |
| Environment variables pre-seeded in `.env.test` | Secrets missing in production Kubernetes/Helm charts -> container `CrashLoopBackOff` |
| Queues and caches start fresh | In-flight Celery/Kafka messages serialized under V1 schemas consumed by V2 |

**`prod-guard`** is purpose-built to act as a **Principal Site Reliability Engineer and Production Architecture Assessor** directly inside your CI pipeline.

---

## 🎯 Threat Model: What `prod-guard` Detects

```
                            ┌────────────────────────────────────────┐
                            │      Pull Request Code Changes         │
                            └───────────────────┬────────────────────┘
                                                │
                                                ▼
                            ┌────────────────────────────────────────┐
                            │    prod-guard Inspection Engine        │
                            └───────────────────┬────────────────────┘
                                                │
         ┌──────────────────┬───────────────────┼───────────────────┬──────────────────┐
         ▼                  ▼                   ▼                   ▼                  ▼
┌─────────────────┐ ┌───────────────┐ ┌───────────────────┐ ┌───────────────┐ ┌────────────────┐
│  API & Contract │ │   Database &  │ │ Rolling Update    │ │ Configuration │ │ Queue & State  │
│  Invariants     │ │   Migrations  │ │ Race Conditions   │ │ & Secrets     │ │ Desync         │
├─────────────────┤ ├───────────────┤ ├───────────────────┤ ├───────────────┤ ├────────────────┤
│ • Deleted route │ │ • Table locks │ │ • V1 & V2 schema  │ │ • Missing env │ │ • Celery/Kafka │
│ • Missing param │ │ • Dropped col │ │   coexistence     │ │   var without │ │   message      │
│ • Mutated type  │ │ • Non-null DDL│ │ • Redis cache key │ │   fallback    │ │   signature    │
│   in response   │ │   w/o default │ │   format drift    │ │   crash on boot││   mismatch     │
└─────────────────┘ └───────────────┘ └───────────────────┘ └───────────────┘ └────────────────┘
```

1. **Database & Schema Hazards**:
   - `ALTER TABLE ADD COLUMN NOT NULL` without a `DEFAULT` (fails on tables with data).
   - Dropping or renaming columns without the **Expand & Contract pattern** (breaks V1 pods).
   - Unindexed queries or non-concurrent index creation (`CREATE INDEX` without `CONCURRENTLY` locks Postgres tables against writes).
2. **API & Contract Incompatibilities**:
   - Deleting or changing HTTP routes or HTTP verbs.
   - Removing response fields expected by active frontend, mobile, or webhook consumers.
   - Adding required request fields or headers without backward-compatible defaults.
3. **Rolling Deployment / Zero-Downtime Hazards**:
   - Incompatible cache serialization in shared Redis/Memcached instances.
   - Dual-write requirements violated during multi-pod canary rollouts.
4. **Environment & Secrets Invariants**:
   - New `os.environ["KEY"]` accesses without fallbacks that crash pods upon startup.
5. **Async & Distributed State Incompatibilities**:
   - Task signature changes breaking in-flight messages in RabbitMQ / SQS / Kafka.

---

## 🚀 Quick Start

### 1. Installation

```bash
git clone https://github.com/your-org/ai-agent-ci-pipeline.git
cd ai-agent-ci-pipeline
pip install -r requirements.txt
```

### 2. Configure NVIDIA Nemotron API Key

Get an API key from [NVIDIA NIM](https://build.nvidia.com/nvidia/llama-3-1-nemotron-70b-instruct) and export it:

```bash
export NVIDIA_API_KEY="nvapi-..."
# Optional: customize model (default: nvidia/llama-3.1-nemotron-70b-instruct)
export NVIDIA_MODEL="nvidia/llama-3.1-nemotron-70b-instruct"
```

### 3. Run Locally Before Pushing a PR

Verify your current branch changes locally before opening a PR:

```bash
# Check current git branch against origin/main
python -m src.cli check --base main

# Or evaluate an existing diff file
python -m src.cli review --diff-file examples/sample_breaking_prs/01_breaking_db_migration.diff --mock
```

---

## 🤖 GitHub Actions CI/CD Integration

### Option A: Using the Workflow Template

Add `.github/workflows/prod-guard.yml` to your repository:

```yaml
name: "Production Breaking-Change Assessment"

on:
  pull_request:
    types: [opened, synchronize, reopened]

permissions:
  contents: read
  pull-requests: write

jobs:
  prod-guard:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout Code
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install prod-guard
        run: |
          pip install -r requirements.txt

      - name: Run prod-guard Production Review
        env:
          NVIDIA_API_KEY: ${{ secrets.NVIDIA_API_KEY }}
          NVIDIA_MODEL: "nvidia/llama-3.1-nemotron-70b-instruct"
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          GITHUB_EVENT_PATH: ${{ github.event_path }}
          GITHUB_REPOSITORY: ${{ github.repository }}
          GITHUB_SHA: ${{ github.event.pull_request.head.sha }}
          FAIL_ON_SEVERITY: "HIGH"
          BLOCK_ON_BREAKING: "true"
        run: |
          python -m src.cli review
```

### Option B: Scaffold with CLI

Run inside your repository:
```bash
python -m src.cli init
```

---

## 📊 Sample Output on Pull Requests

When `prod-guard` inspects a PR, it writes a sticky comment directly on the PR with live deployment impact:

---

<!-- prod-guard-report-anchor -->
## 🛡️ prod-guard: Production Breaking-Change Assessment for commit `e4f5a6b`

![Verdict: BLOCK](https://img.shields.io/badge/Production%20Safety-BLOCKED-red?style=for-the-badge&logo=shield) &nbsp; **Risk Score:** `85/100` &nbsp; **Highest Severity:** `CRITICAL`

> **Assessment Summary:** Critical database migration hazards detected. Dropping column `user_email` and adding a non-default `NOT NULL` constraint will cause immediate 500 errors on active pods and crash incoming checkout requests during rolling deployment.

---

### 🔄 Live Production Compatibility Matrix

| Dimension | Status | Description |
| :--- | :--- | :--- |
| **Api Clients** | ⚠️ `POSSIBLE_BREAKAGE` | Evaluated against running prod instances |
| **Database Schema** | ❌ `HAZARD` | Evaluated against running prod instances |
| **In Flight Tasks** | ⚠️ `DESYNC_RISK` | Evaluated against running prod instances |
| **Rolling Update Pods** | ❌ `RACE_CONDITION` | Evaluated against running prod instances |

### 🚨 Detected Production Hazards (2)

<details open>
<summary>🔴 <b>[BRK-001] Dropping Database Column 'user_email'</b> — `CRITICAL`</summary>

- **Location:** `migrations/2026_11_28_orders.sql (L3)`
- **Category:** `DATABASE_MIGRATION_HAZARD`
- **Problem:** Direct `DROP COLUMN` executed without a multi-phase deprecation window.

> **💥 Live Production Failure Scenario:**  
> During the 15-minute rolling deployment, version V1 pods still executing `SELECT user_email FROM orders` will immediately throw `UndefinedColumn` errors, causing a 500 outage on user order views.

```diff
- ALTER TABLE orders DROP COLUMN user_email;
```

**🛠️ Remediation / Zero-Downtime Fix:**  
Follow the **Expand and Contract pattern**:
1. Deploy code that stops reading or writing `user_email`.
2. Verify zero queries reference the column in production.
3. In a subsequent release, drop the column.
</details>

<details open>
<summary>🔴 <b>[BRK-002] NOT NULL Column Added Without DEFAULT</b> — `CRITICAL`</summary>

- **Location:** `migrations/2026_11_28_orders.sql (L5)`
- **Category:** `DATABASE_MIGRATION_HAZARD`
- **Problem:** Adding `billing_account_id UUID NOT NULL` without a default value fails on tables with existing rows.

> **💥 Live Production Failure Scenario:**  
> PostgreSQL/MySQL will reject the migration with `column "billing_account_id" contains null values` if rows exist, or fail inserts from V1 pods that do not supply this column yet.

**🛠️ Remediation / Zero-Downtime Fix:**  
Add the column as nullable first (`billing_account_id UUID`), backfill existing rows, and only enforce `NOT NULL` in a subsequent release.
</details>

### 🚀 Safe Zero-Downtime Rollout Guidance

- **[MANDATORY]** **Phase 1: Pre-Deploy**: Verify backfill scripts have populated all existing rows.
- **[MANDATORY]** **Phase 2: Rolling Deploy**: Monitor error rates on V1 pods while V2 is spinning up.
- [Optional] **Phase 3: Post-Deploy**: Remove deprecated legacy endpoints.

---

## ⚙️ Configuration & Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `NVIDIA_API_KEY` | *Required* | API key for NVIDIA Nemotron NIM API |
| `NVIDIA_BASE_URL` | `https://integrate.api.nvidia.com/v1` | OpenAI-compatible NVIDIA NIM endpoint |
| `NVIDIA_MODEL` | `nvidia/llama-3.1-nemotron-70b-instruct` | Nemotron model to invoke |
| `FAIL_ON_SEVERITY` | `HIGH` | Minimum severity that triggers exit code 1 (`CRITICAL`, `HIGH`, `MEDIUM`) |
| `BLOCK_ON_BREAKING` | `true` | Exit 1 in CI if breaking changes are detected (blocks merge) |
| `STICKY_COMMENT` | `true` | Updates previous PR comment instead of creating spam duplicates |
| `MAX_DIFF_CHARS` | `60000` | Maximum diff size sent to model to avoid token exhaustion |

### Security, dependency, secret & quality scanning

`scripts/run-scanners.sh <out-dir> <base-ref>` runs Gitleaks, Semgrep and Trivy in pinned Docker
images and writes SARIF. `python -m src.cli review --sarif-dir <out-dir>` then scopes the findings to
what the PR changed, groups CVEs per package into one "upgrade to X" fix, asks the model for an
explanation and code fix per finding, and applies the `gates:` in `.prod-guard.yml`. Any other
SARIF file in that directory (ESLint, Ruff, golangci-lint, CodeQL...) is included too. See
[TEMPLATE_SETUP.md](TEMPLATE_SETUP.md).

---

## 🧪 Testing the Pipeline

Run the comprehensive unit test suite:

```bash
python -m pytest tests/
```

Run simulated dry-run demos against bundled test diffs:

```bash
# 1. Database breaking migration demo
python -m src.cli mock-demo --example db

# 2. Missing environment variable and task queue hazard
python -m src.cli mock-demo --example env

# 3. Safe, non-breaking PR
python -m src.cli review --diff-file examples/sample_safe_pr/safe_feature_pr.diff --mock
```

---

## 📜 License
MIT License. Created for robust zero-downtime CI/CD workflows.
