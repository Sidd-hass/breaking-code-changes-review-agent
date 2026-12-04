# 🛡️ prod-guard

**AI pull request review for any language and any CI/CD system.** On every PR, prod-guard checks for:

| | Check | How |
|---|---|---|
| 💥 | **Production-breaking changes**: DB migrations that lock or break running pods, removed API routes/fields, env vars that crash on boot, queue message changes | AI review + rules |
| 🔒 | **Security issues** in your code: injection, XSS, unsafe crypto, SSRF... (30+ languages) | [Semgrep](https://semgrep.dev) |
| 📦 | **Vulnerable dependencies** (npm, pip, Maven, Go, Cargo, NuGet, Composer, Bundler...) and **Dockerfile / Kubernetes / Terraform misconfiguration** | [Trivy](https://trivy.dev) |
| 🔑 | **Leaked secrets** in the PR's commits | [Gitleaks](https://gitleaks.io) |
| 🧹 | **Code quality**: bugs, unhandled errors, leaks, races | Semgrep + AI review |

Every finding says **where** it is, **why** it matters and **how to fix it**, often with replacement code.
On GitHub, findings on changed lines become review comments with a one-click **Commit suggestion**.
Only problems the PR introduces are reported, so it works on old codebases too. The build fails
(exit code 1) when something crosses the blocking thresholds you set.

---

## Quick start

You need an API key for the AI review. The default is [NVIDIA NIM](https://build.nvidia.com) (free tier),
and [any OpenAI-compatible provider](#ai-provider) works. Without a key, the scanners and rule checks still run.

### GitHub Actions

`.github/workflows/prod-guard.yml`:

```yaml
name: prod-guard
on:
  pull_request:
permissions:
  contents: read
  pull-requests: write
jobs:
  prod-guard:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: Sidd-hass/breaking-code-changes-review-agent@v1
        with:
          llm_api_key: ${{ secrets.LLM_API_KEY }}
```

Add the `LLM_API_KEY` repository secret. To make it block merges, mark the `prod-guard` check as
required in branch protection. The full template, which also re-checks when a PR is approved, is
[`templates/project/.github/workflows/prod-guard.yml`](templates/project/.github/workflows/prod-guard.yml).
To add it to an existing repo in one command:

```bash
curl -fsSL https://raw.githubusercontent.com/Sidd-hass/breaking-code-changes-review-agent/main/scripts/install.sh | bash
```

### Any other CI/CD: the Docker image

One image contains everything (agent, Gitleaks, Semgrep, Trivy). Run it from the root of the checkout:

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/workspace" -e LLM_API_KEY ghcr.io/sidd-hass/prod-guard:1 ci
```

It detects the CI system, diffs against the PR's target branch, runs every check, writes reports to
`prod-guard-report/`, and exits with 0 (pass/warn), 1 (blocking findings) or 2 (setup problem).

📘 **Full guide: [docs/DOCKER.md](docs/DOCKER.md)**: setup for each CI system, configuration,
exit codes, reports, caching and troubleshooting.

| CI system | Copy this | Results show up as |
|---|---|---|
| GitLab CI | [`templates/ci/gitlab-ci.yml`](templates/ci/gitlab-ci.yml) | MR comment (with `GITLAB_TOKEN`) + Code Quality widget |
| Jenkins | [`templates/ci/Jenkinsfile`](templates/ci/Jenkinsfile) | Build result + archived HTML report |
| Bitbucket Pipelines | [`templates/ci/bitbucket-pipelines.yml`](templates/ci/bitbucket-pipelines.yml) | Build result + artifacts |
| Azure DevOps | [`templates/ci/azure-pipelines.yml`](templates/ci/azure-pipelines.yml) | PR build validation + artifact |
| Anything else / local | [`templates/ci/any-ci.sh`](templates/ci/any-ci.sh) | Console + `prod-guard-report/` |

Reports: `report.html` (open in a browser), `report.md`, `report.json`, `prod-guard.sarif` (for code
scanning dashboards), and `gl-code-quality-report.json` (GitLab).

---

## Configuration

### Per project: `.prod-guard.yml`

```yaml
gates:                    # lowest severity that fails the build; NONE = report only
  secret: LOW
  security: HIGH
  vulnerability: CRITICAL
  quality: NONE
scan:
  scope: changed_lines    # changed_lines | changed_files | all
  ai_fix_suggestions: true
  ai_quality_review: true
  inline_comments: true
ignore_paths: ["docs/**", "*.md", "tests/**"]
```

Full annotated example: [`templates/project/.prod-guard.yml`](templates/project/.prod-guard.yml).
Breaking-change threshold: `fail_on_severity` input / `--fail-on` (default `HIGH`). For an
intentional, planned breaking change, put `[ALLOW-BREAKING-CHANGE]` in the PR description. It
never bypasses security, secret or vulnerability gates.

### AI provider

Any OpenAI-compatible chat completions API:

| Provider | `LLM_BASE_URL` / `llm_base_url` | Example `LLM_MODEL` |
|---|---|---|
| NVIDIA NIM (default) | *(leave empty)* | `moonshotai/kimi-k3.1-pro` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4.1` |
| OpenRouter | `https://openrouter.ai/api/v1` | any model id |
| Groq | `https://api.groq.com/openai/v1` | any model id |
| Ollama / vLLM (self-hosted, code never leaves your network) | `http://<host>:11434/v1` | `qwen2.5-coder:32b` |

`LLM_REASONING_EFFORT` (`low`/`medium`/`high`/`none`) is sent only on NVIDIA by default.

### More languages and your own linters

Any tool that writes SARIF can be added: ESLint, Ruff, golangci-lint, PMD, detekt, CodeQL...
Put its `*.sarif` in a folder and pass `extra_sarif_dir` (GitHub Action), or copy it into the scan
directory. Its findings are scoped, explained and gated like the built-in ones.

---

## Run it locally before pushing

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/workspace" -e LLM_API_KEY -e PROD_GUARD_BASE_BRANCH=main ghcr.io/sidd-hass/prod-guard:1 ci
```

Add `--mock` to skip the AI calls, or `--no-scan` to skip the scanners.

---

## How it works

```
 PR diff ─┬─► Gitleaks ─┐
          ├─► Semgrep  ─┼─► SARIF ─► scope to the PR's changed lines ─► group & dedupe ─┐
          ├─► Trivy    ─┘                                                               │
          ├─► rule-based pre-scan (migrations, env vars, routes) ──────────────────────┤
          └─► AI review: breaking changes  ║  AI: fix advice + code quality ◄───────────┘
                                   ▼
          gates (.prod-guard.yml) ─► verdict PASS / WARN / BLOCK ─► comment, reports, exit code
```

**Privacy & safety**
- Detected secrets are redacted before anything is sent to the model, and never quoted in comments.
- PR titles, descriptions and diffs are passed to the model as untrusted data.
- File reads for fix context are confined to the repository.
- A scanner that failed is reported as "not fully scanned", never as clean.
- To keep code in-house, point `LLM_BASE_URL` at a self-hosted model.

## Versioning

Use `@v1` / `ghcr.io/sidd-hass/prod-guard:1` to get fixes automatically, or pin an exact release
(`@v1.3.0`, `:1.3.0`). For the strictest supply-chain policy, pin the image by digest
(`ghcr.io/sidd-hass/prod-guard@sha256:...`, listed on each release) and the action by commit SHA.
See [CHANGELOG.md](CHANGELOG.md).

The image runs as an unprivileged user (uid 10001). The checkout must be writable by the user it
runs as, so pass `--user "$(id -u):$(id -g)"` with `docker run` (the templates already do).

Organization-wide rollout (template repository, required checks, central reusable workflow):
[TEMPLATE_SETUP.md](TEMPLATE_SETUP.md).

## Development

```bash
pip install -r requirements.txt pytest
python -m pytest
docker build -t prod-guard:dev .
python -m src.cli mock-demo --example db      # demo without API key or scanners
```

## License

[MIT](LICENSE)
