# prod-guard in every project

prod-guard runs on every pull request, in any language, and posts one report with five
sections. Each finding says **where** it is, **why** it matters and **how to fix it**:

| Check | Tool | Languages / files |
|---|---|---|
| 💥 Production-breaking changes | AI review + rules | Any: DB migrations, API routes/contracts, env vars, queues |
| 🔒 Security issues in code | Semgrep (`p/default`) | 30+ languages: Python, JS/TS, Java, Go, C#, Ruby, PHP, Kotlin, Rust, C, Scala, Swift... |
| 📦 Vulnerable dependencies | Trivy | npm/yarn/pnpm, pip/poetry/uv, Maven/Gradle, Go, Cargo, NuGet, Composer, Bundler, ... |
| 🏗️ Infra misconfiguration | Trivy | Dockerfile, Kubernetes, Helm, Terraform, CloudFormation |
| 🔑 Leaked secrets | Gitleaks | Any file, every commit in the PR |
| 🧹 Code quality | Semgrep + AI review | Any |

Where it can, prod-guard also leaves a **review comment on the exact line**, with a GitHub
suggestion the developer can apply with **Commit suggestion**.

## When it runs

| Event | Check name | Purpose |
|---|---|---|
| PR opened, updated, reopened, marked ready | `prod-guard` | Main check: make it required |
| PR approved | `prod-guard-approval` | Final re-check at approval time (new CVEs published since, etc.) |

Reviews that are not approvals (comments, "request changes") don't run anything.

```
developer opens PR ──► prod-guard ──► comment + inline fixes ──► fix & push ──► re-runs
                                                                                           │
reviewer approves ──► prod-guard-approval ──► merge allowed when both are green ◄─┘
```

## Architecture

Projects don't copy the agent. Each GitHub project has one small workflow that uses the action
at `@v1`, so every fix released as v1.x reaches all projects on their next PR. Projects on
other CI systems run the Docker image `ghcr.io/sidd-hass/prod-guard:1` (see `templates/ci/`).

```
GitHub project ── uses: ...@v1 ──────────┐                       ┌─ Gitleaks  (secrets)
GitLab / Jenkins / Bitbucket / Azure ────┼─► prod-guard ci ──────┼─ Semgrep   (code security / quality)
  docker run ghcr.io/sidd-hass/prod-guard:1                      ├─ Trivy     (dependencies / IaC)
                                                                 └─ AI review (breaking changes,
                                                                     fix advice, quality)
                                                                          │
                          PR/MR comment + inline suggestions + reports + pass/fail exit code
```

Organizations that want one central definition for all repos can call
`.github/workflows/prod-guard-reusable.yml` instead (pass `agent_ref` matching the `@ref`).

## Option 1: every NEW project starts with it (template repository)

1. Create a repo to start new projects from, e.g. `project-starter`.
2. Copy everything in [`templates/project/`](templates/project) into its root:
   - `.github/workflows/prod-guard.yml`
   - `.github/pull_request_template.md`
   - `.prod-guard.yml`
3. On GitHub: **project-starter → Settings → General → ✅ Template repository**.
4. New projects: **Use this template → Create a new repository**. They have the checks from
   their first commit.

## Option 2: add it to an EXISTING project

From the project's root:

```bash
# Linux / macOS / Git Bash / WSL
curl -fsSL https://raw.githubusercontent.com/Sidd-hass/breaking-code-changes-review-agent/main/scripts/install.sh | bash
```

```powershell
# Windows PowerShell
irm https://raw.githubusercontent.com/Sidd-hass/breaking-code-changes-review-agent/main/scripts/install.ps1 | iex
```

Or with the CLI from a clone of this repo: `python -m src.cli init --target /path/to/project`.

Then commit and push the new files.

## Required once per project (or once per organization)

### 1. API key secret

**Settings → Secrets and variables → Actions → New repository secret**: `LLM_API_KEY` (`NVIDIA_API_KEY` also works).
In a GitHub organization, add it once as an **organization secret** for all repositories.

Without the key, the scanners and rule-based checks still run. Only the AI review, the AI
fix suggestions and the AI quality review are skipped. Pull requests from forks never
receive secrets, so they always get this reduced mode.

### 2. Make the check block merges

**Settings → Branches → Add branch protection rule** (or **Rules → Rulesets**) for `main`:

- ✅ Require a pull request before merging → ✅ Require approvals (1+)
  → ✅ Dismiss stale pull request approvals when new commits are pushed
- ✅ Require status checks to pass → add **`prod-guard`**
  - for the approval-time gate as well, add **`prod-guard-approval`**
    (it stays "Expected" until someone approves, which is when you want it to run anyway)

A check name only appears in the search box after it has run once, so open one test PR first.

## Per-project settings: `.prod-guard.yml`

```yaml
gates:                    # lowest severity that blocks the merge; NONE = report only
  secret: LOW
  security: HIGH
  vulnerability: CRITICAL
  quality: NONE
scan:
  scope: changed_lines    # changed_lines | changed_files | all
  ai_fix_suggestions: true
  ai_quality_review: true
  inline_comments: true
```

`scope: changed_lines` reports only what the PR introduces, so an old codebase with many
existing issues still gets clean, relevant reports. Semgrep compares against the PR's base
commit; dependency CVEs are reported when the PR changes that manifest/lockfile.

Workflow-level settings (breaking-change threshold, ruleset, turning scanners off) are the
commented `with:` block in the project's `.github/workflows/prod-guard.yml`.

### More languages or your own linters

Every tool that writes SARIF can be added: ESLint (`@microsoft/eslint-formatter-sarif`), Ruff
(`--output-format sarif`), golangci-lint, PMD, Checkstyle, CodeQL, detekt, SwiftLint... Run it
in the project's workflow before prod-guard, write `*.sarif` into a directory, and pass
`extra_sarif_dir`. Its findings are scoped, fixed and gated like the built-in ones.

## Run it locally before pushing

Needs Docker (on Windows: Docker in WSL or Docker Desktop) and Python 3.10+:

```bash
cd your-project
bash /path/to/breaking-code-changes-review-agent/scripts/run-scanners.sh /tmp/pg-sarif main
PYTHONPATH=/path/to/breaking-code-changes-review-agent \
  python -m src.cli review --base main --sarif-dir /tmp/pg-sarif --export-html report.html
```

Add `--mock` to skip the AI calls.

## Security notes

- Secrets found by Gitleaks are redacted (`--redact`) and the lines are replaced with
  `[REDACTED]` before any diff is sent to the AI model. Secrets never get inline comments.
- PR titles, descriptions and diffs are passed to the model as untrusted data. The
  `[ALLOW-BREAKING-CHANGE]` token only downgrades breaking-change findings; it never bypasses
  security, secret or vulnerability gates.
- Scanner images are pinned to versions in `scripts/run-scanners.sh`. To pin by digest,
  set `GITLEAKS_IMAGE`, `SEMGREP_IMAGE`, `TRIVY_IMAGE` to `image@sha256:...`.
- Projects use `@v1` (moves with every v1.x release). Pin `@v1.3.0` / image `:1.3.0` to
  upgrade only on purpose.

## Limits

- Needs GitHub-hosted `ubuntu-latest` runners, or self-hosted runners with Docker.
- Results are uploaded as a PR comment, annotations and an HTML artifact. Uploading to GitHub
  code scanning (Security tab) is not enabled because private repos need GitHub Advanced Security for it.
- The AI review sees the diff (up to `MAX_DIFF_CHARS`, riskiest files first), not the whole
  repository.
