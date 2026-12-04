# Using the prod-guard Docker image in your project

One image does the whole pull request review, in any language and on any CI/CD system:

- 💥 **production-breaking changes** (DB migrations, API contracts, env vars, queues): AI + rules
- 🔒 **security issues** in your code (30+ languages): Semgrep
- 📦 **vulnerable dependencies** + Dockerfile/Kubernetes/Terraform **misconfiguration**: Trivy
- 🔑 **leaked secrets** in the PR's commits: Gitleaks
- 🧹 **code quality**: Semgrep + AI

Every finding comes with **how to fix it**. Only problems the pull request introduces are
reported. The container's exit code tells your pipeline whether to block the merge.

```
ghcr.io/sidd-hass/prod-guard:1        # latest 1.x (recommended)
ghcr.io/sidd-hass/prod-guard:1.3.0    # exact version
```

> **Availability:** the image is published to GitHub Container Registry when a release is
> created. Until then, build it yourself from this repository:
> `docker build -t ghcr.io/sidd-hass/prod-guard:1 .`

---

## Contents

1. [Quick start (your machine)](#1-quick-start-your-machine)
2. [What you need](#2-what-you-need)
3. [GitHub Actions](#3-github-actions)
4. [GitLab CI](#4-gitlab-ci)
5. [Jenkins](#5-jenkins)
6. [Bitbucket Pipelines](#6-bitbucket-pipelines)
7. [Azure DevOps](#7-azure-devops)
8. [Any other CI](#8-any-other-ci)
9. [Results: exit codes and reports](#9-results-exit-codes-and-reports)
10. [Configuration reference](#10-configuration-reference)
11. [Speed: caching](#11-speed-caching)
12. [Troubleshooting](#12-troubleshooting)
13. [Privacy and security](#13-privacy-and-security)

---

## 1. Quick start (your machine)

From the root of your project, on the branch you want to check:

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD:/workspace" \
  -e LLM_API_KEY \
  -e PROD_GUARD_BASE_BRANCH=main \
  ghcr.io/sidd-hass/prod-guard:1 ci
```

- `PROD_GUARD_BASE_BRANCH`: the branch your changes will be merged into.
- `LLM_API_KEY`: key for the AI review. A free key is available at
  [build.nvidia.com](https://build.nvidia.com). Leave it out to run only the scanners and rule checks.
- Open `prod-guard-report/report.html` in a browser to see every finding with its fix.

Windows (PowerShell, with Docker Desktop):

```powershell
docker run --rm -v "${PWD}:/workspace" -e LLM_API_KEY -e PROD_GUARD_BASE_BRANCH=main ghcr.io/sidd-hass/prod-guard:1 ci
```

Useful flags: `--mock` skips the AI calls, `--no-scan` skips the scanners, and `--no-comment`
skips posting to the PR/MR.

---

## 2. What you need

| Requirement | Why |
|---|---|
| A **git checkout with history** of your project, mounted at `/workspace` | prod-guard compares your branch with the target branch. Shallow CI clones are fine: it fetches what it needs. |
| The checkout **writable by the container user** | It fetches the target branch and writes `prod-guard-report/`. Pass `--user "$(id -u):$(id -g)"` (the image runs as uid 10001 by default, never as root). |
| Network access | To pull the target branch, download Trivy's vulnerability database and Semgrep rules, and call the AI API. |
| `LLM_API_KEY` *(optional)* | The AI review. Without it, the scanners and rule-based checks still run. |

---

## 3. GitHub Actions

`.github/workflows/prod-guard.yml` in your project:

```yaml
name: prod-guard

on:
  pull_request:

permissions:
  contents: read
  pull-requests: write      # to comment on the PR

jobs:
  prod-guard:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: prod-guard review
        env:
          LLM_API_KEY: ${{ secrets.LLM_API_KEY }}
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          docker run --rm --user "$(id -u):$(id -g)" \
            -v "$PWD:/workspace" \
            -v "$RUNNER_TEMP:$RUNNER_TEMP" \
            -e LLM_API_KEY -e GITHUB_TOKEN \
            -e GITHUB_ACTIONS -e GITHUB_EVENT_PATH -e GITHUB_REPOSITORY -e GITHUB_API_URL \
            -e GITHUB_STEP_SUMMARY -e GITHUB_OUTPUT \
            ghcr.io/sidd-hass/prod-guard:1 ci

      - name: Upload report
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: prod-guard-report
          path: prod-guard-report/
```

Why the extra flags: GitHub stores the PR details (`GITHUB_EVENT_PATH`), the job summary and
the step outputs as files under `$RUNNER_TEMP`. Mounting that directory and passing the
variables lets prod-guard read the PR and write back to the run page.

What you get:
- a **comment on the PR** with every finding and its fix, updated on each push
- **inline review comments** on the changed lines, with a one-click *Commit suggestion*
- annotations in the *Files changed* tab and a summary on the run page
- the HTML report as a downloadable artifact
- the check **fails** when a finding crosses your blocking thresholds

Then:
1. Add the secret: **Settings → Secrets and variables → Actions → New repository secret →
   `LLM_API_KEY`**.
2. Block merges: **Settings → Branches → branch protection for `main` → Require status checks
   → `prod-guard`**. The check name appears there after it has run once.

> There is also a ready-made action that needs no `docker run` line:
> `uses: Sidd-hass/breaking-code-changes-review-agent@v1` (see the main README).

---

## 4. GitLab CI

Add to `.gitlab-ci.yml`:

```yaml
prod-guard:
  stage: test
  image:
    name: ghcr.io/sidd-hass/prod-guard:1
    entrypoint: [""]
  variables:
    GIT_DEPTH: 0
  script:
    - prod-guard ci
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
  artifacts:
    when: always
    expire_in: 2 weeks
    paths:
      - prod-guard-report/
    reports:
      codequality: prod-guard-report/gl-code-quality-report.json
```

**Settings → CI/CD → Variables** (masked):

| Variable | Needed for |
|---|---|
| `LLM_API_KEY` | the AI review |
| `GITLAB_TOKEN` | the comment on the merge request: a project access token with `api` scope (`CI_JOB_TOKEN` can't write MR comments) |

What you get:
- the report as a **merge request comment**, updated on every pipeline
- findings in the **Code Quality widget** of the MR and in its diff
- a failed job when something blocks the merge. To make it required, turn on
  **Settings → Merge requests → Pipelines must succeed**.

Self-managed GitLab works the same way: prod-guard uses `CI_API_V4_URL` automatically.

---

## 5. Jenkins

Multibranch pipeline with pull requests, and Docker available on the agent. Store the key as
a *Secret text* credential with the id `llm-api-key`.

```groovy
pipeline {
  agent any
  stages {
    stage('prod-guard') {
      when { changeRequest() }
      steps {
        withCredentials([string(credentialsId: 'llm-api-key', variable: 'LLM_API_KEY')]) {
          sh '''
            docker run --rm --user "$(id -u):$(id -g)" \
              -v "$WORKSPACE:/workspace" \
              -e LLM_API_KEY -e JENKINS_URL -e CHANGE_ID -e CHANGE_TARGET -e CHANGE_TITLE -e GIT_COMMIT \
              ghcr.io/sidd-hass/prod-guard:1 ci
          '''
        }
      }
      post {
        always { archiveArtifacts artifacts: 'prod-guard-report/**', allowEmptyArchive: true }
      }
    }
  }
}
```

The build fails when something blocks the merge. Open `prod-guard-report/report.html` from the
build's artifacts to see the findings and fixes.

---

## 6. Bitbucket Pipelines

Add to `bitbucket-pipelines.yml`, and set `LLM_API_KEY` as a secured repository variable:

```yaml
pipelines:
  pull-requests:
    '**':
      - step:
          name: prod-guard
          image:
            name: ghcr.io/sidd-hass/prod-guard:1
            # if the clone directory is not writable by the image's user:
            # run-as-user: 0
          clone:
            depth: full
          script:
            - prod-guard ci
          artifacts:
            - prod-guard-report/**
```

---

## 7. Azure DevOps

Create a pipeline from this file and add it as a **build validation** policy on your target
branch. Store `LLM_API_KEY` as a secret pipeline variable.

```yaml
trigger: none
pr:
  branches:
    include: ["*"]

pool:
  vmImage: ubuntu-latest

steps:
  - checkout: self
    fetchDepth: 0

  - script: |
      docker run --rm --user "$(id -u):$(id -g)" \
        -v "$(Build.SourcesDirectory):/workspace" \
        -e LLM_API_KEY -e TF_BUILD -e SYSTEM_PULLREQUEST_TARGETBRANCH \
        -e SYSTEM_PULLREQUEST_PULLREQUESTID -e BUILD_SOURCEVERSION \
        ghcr.io/sidd-hass/prod-guard:1 ci
    displayName: prod-guard
    env:
      LLM_API_KEY: $(LLM_API_KEY)

  - publish: prod-guard-report
    artifact: prod-guard-report
    condition: always()
```

---

## 8. Any other CI

CircleCI, Drone, Buildkite, TeamCity, Woodpecker, and so on: run the image from the root of the
checkout and tell it the target branch.

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD:/workspace" \
  -e LLM_API_KEY \
  -e PROD_GUARD_BASE_BRANCH=main \
  ghcr.io/sidd-hass/prod-guard:1 ci
```

If your CI runs jobs *inside* a container image, use `ghcr.io/sidd-hass/prod-guard:1` as the job
image and run `prod-guard ci` as the command, as in the GitLab example.

---

## 9. Results: exit codes and reports

| Exit code | Meaning | Your pipeline |
|---|---|---|
| `0` | **PASS** or **WARN** (warnings are in the report) | continues |
| `1` | **BLOCK**: a finding crossed a blocking threshold | fails, so the merge is blocked |
| `2` | Setup problem: not a git repository, checkout not writable, target branch not found | fails, and the message says what to fix |

Files written to `prod-guard-report/` (change with `--output-dir`):

| File | Use |
|---|---|
| `report.html` | Open in a browser: every finding, why it matters, how to fix it |
| `report.md` | The same report in Markdown, the text posted to PRs/MRs |
| `report.json` | Machine-readable, for dashboards or your own tooling |
| `prod-guard.sarif` | SARIF 2.1.0, for GitHub code scanning, Azure DevOps, SonarQube and other tools |
| `gl-code-quality-report.json` | GitLab Code Quality format |

---

## 10. Configuration reference

### Per project: `.prod-guard.yml` in your repository root (optional)

```yaml
# Lowest severity that fails the build, per finding type. NONE = report only.
gates:
  secret: LOW
  security: HIGH
  vulnerability: CRITICAL
  quality: NONE

scan:
  scope: changed_lines        # changed_lines | changed_files | all
  ai_fix_suggestions: true    # AI explanation + code fix for each finding
  ai_quality_review: true     # AI looks for bugs in the changed code
  inline_comments: true       # GitHub: comments on the exact lines

# Paths the review skips (secrets and vulnerable dependencies are still reported)
ignore_paths: ["docs/**", "*.md", "tests/**"]

rules:
  # Put this in a PR description to let a planned breaking change through.
  # It never bypasses security, secret or vulnerability gates.
  override_token: "[ALLOW-BREAKING-CHANGE]"
```

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `LLM_API_KEY` | *(none)* | AI review key. `NVIDIA_API_KEY` also works. |
| `LLM_BASE_URL` | NVIDIA NIM | Any OpenAI-compatible API, see below |
| `LLM_MODEL` | `moonshotai/kimi-k3.1-pro` | Model name at that provider |
| `LLM_REASONING_EFFORT` | `low` on NVIDIA, otherwise not sent | `low` / `medium` / `high` / `none` |
| `PROD_GUARD_BASE_BRANCH` | detected from the CI, else `main` | Branch the PR merges into |
| `FAIL_ON_SEVERITY` | `HIGH` | Breaking-change severity that blocks (`CRITICAL`, `HIGH`, `MEDIUM`) |
| `BLOCK_ON_BREAKING` | `true` | `false` = report only, always exit 0 |
| `COMMENT_ON_PR` | `true` | `false` = don't comment on GitHub PRs |
| `GITHUB_TOKEN` | *(none)* | GitHub PR comment and inline suggestions |
| `GITLAB_TOKEN` | *(none)* | GitLab MR comment (`api` scope) |
| `SCANNERS` | `gitleaks semgrep trivy` | Which scanners to run |
| `SEMGREP_CONFIG` | `p/default` | Semgrep ruleset(s), e.g. `p/owasp-top-ten` or a path in your repo |
| `TRIVY_SEVERITY` | `LOW,MEDIUM,HIGH,CRITICAL` | CVE severities to report |
| `MAX_DIFF_CHARS` | `60000` | Diff size sent to the AI (riskiest files first) |
| `PROD_GUARD_EXTRA_SARIF_DIR` | *(none)* | Folder of `*.sarif` files from your own linters |

### AI provider

| Provider | `LLM_BASE_URL` | `LLM_MODEL` example |
|---|---|---|
| NVIDIA NIM (default) | *(leave unset)* | `moonshotai/kimi-k3.1-pro` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4.1` |
| OpenRouter | `https://openrouter.ai/api/v1` | any model id |
| Groq | `https://api.groq.com/openai/v1` | any model id |
| Ollama / vLLM on your own server | `http://your-host:11434/v1` | `qwen2.5-coder:32b` |

### `prod-guard ci` options

```
--base, -b        target branch (overrides detection and PROD_GUARD_BASE_BRANCH)
--output-dir, -o  report directory (default: prod-guard-report)
--scan/--no-scan  run the scanners (default: on)
--comment/--no-comment   comment on the PR/MR (default: on)
--mock            skip AI calls
--fail-on         breaking-change severity that fails the build
```

Other commands: `prod-guard version`, `prod-guard review --help`.

### Your own linters

Any tool that writes SARIF (ESLint, Ruff, golangci-lint, detekt, PMD, CodeQL...) can feed
prod-guard. Run it before prod-guard, save its `*.sarif` files in a folder inside your checkout,
and point prod-guard at that folder (the path as seen inside the container):

```bash
npx eslint . -f @microsoft/eslint-formatter-sarif -o lint-sarif/eslint.sarif || true
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/workspace" \
  -e LLM_API_KEY -e PROD_GUARD_BASE_BRANCH=main \
  -e PROD_GUARD_EXTRA_SARIF_DIR=/workspace/lint-sarif \
  ghcr.io/sidd-hass/prod-guard:1 ci
```

Those findings are then scoped to the PR, explained and gated like the built-in ones.

---

## 11. Speed: caching

A run usually takes 1–3 minutes plus the AI call. Each run downloads Trivy's vulnerability
database (about 60 MB). On your own machine or a persistent CI agent, keep it between runs:

```bash
mkdir -p ~/.cache/prod-guard-trivy
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD:/workspace" \
  -v "$HOME/.cache/prod-guard-trivy:/tmp/prod-guard-trivy" \
  -e LLM_API_KEY -e PROD_GUARD_BASE_BRANCH=main \
  ghcr.io/sidd-hass/prod-guard:1 ci
```

The image is about 1.1 GB (mostly Semgrep). CI agents that keep images between jobs only pull
it once per version.

---

## 12. Troubleshooting

| Message / symptom | Fix |
|---|---|
| `The checkout is not writable by user 10001` (exit 2) | Add `--user "$(id -u):$(id -g)"` to `docker run`. On Bitbucket, use `run-as-user` (section 6). |
| `Target branch 'main' not found` (exit 2) | Set `PROD_GUARD_BASE_BRANCH` or `--base` to your real target branch. Make sure the checkout has a remote `origin`. |
| `Not a git repository` (exit 2) | Mount the project root (the folder containing `.git`) at `/workspace`. |
| `denied` / `unauthorized` when pulling the image | The image isn't published yet, or its package is private. Build it from this repo (see the top of this page). |
| `Not fully scanned: semgrep failed` in the report | The runner couldn't download Semgrep rules or the Trivy DB. Check outbound network/proxy access. The report never claims a clean scan when a scanner failed. |
| `NVIDIA API ... 503 Overloaded` | The free NVIDIA tier is busy. prod-guard retries, then falls back to rule-based checks. Use another provider (section 10) for consistent speed. |
| No PR/MR comment | GitHub: pass `GITHUB_TOKEN` and give the job `pull-requests: write`. GitLab: set `GITLAB_TOKEN` (`api` scope). Other CI systems: read the reports and the console output. |
| Too many old issues reported | Keep `scope: changed_lines` (the default). Only issues the PR introduces are reported. |

---

## 13. Privacy and security

- **What is sent to the AI provider:** the PR title and description, the diff (up to
  `MAX_DIFF_CHARS`), and a few lines of code around each finding. Use a self-hosted model
  (Ollama/vLLM) if code must stay on your network, or omit `LLM_API_KEY`.
- **Secrets** found in the PR are redacted before anything goes to the AI, and are never quoted
  in comments.
- PR text and code are treated as **untrusted input** by the AI prompts.
- The image runs as a **non-root** user. Gitleaks and Trivy are installed from their official
  releases with checksum verification, and all tool versions are pinned.
- For strict supply-chain policies, pin the image by digest:
  `ghcr.io/sidd-hass/prod-guard@sha256:<digest>` (listed on each release).
