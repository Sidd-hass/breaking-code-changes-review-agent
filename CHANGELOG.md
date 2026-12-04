# Changelog

## v1.3.0

**Docker image for any CI/CD system**
- `ghcr.io/sidd-hass/prod-guard` (amd64 + arm64) bundles the agent with Gitleaks 8.30.1,
  Semgrep 1.187.0 and Trivy 0.76.2, with no Docker-in-Docker needed.
- New `prod-guard ci` command does everything in one step. It detects GitHub Actions, GitLab
  CI, Bitbucket Pipelines, Azure DevOps or Jenkins, fetches the target branch (shallow clones
  included), scans, reviews, writes reports, comments and sets the exit code
  (0 pass/warn, 1 blocking, 2 setup problem).
- GitLab: sticky merge request comment (`GITLAB_TOKEN`) and the Code Quality MR widget.
- New report formats: `prod-guard.sarif` and `gl-code-quality-report.json`, next to HTML/JSON/Markdown.
- Ready-to-copy pipelines for GitLab, Jenkins, Bitbucket, Azure DevOps and generic CI in `templates/ci/`.

**Any AI provider**
- `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` (action inputs `llm_*`) work with any
  OpenAI-compatible API: NVIDIA NIM (default), OpenAI, OpenRouter, Groq, Ollama, vLLM...
  The `NVIDIA_*` names and `nvidia_*` inputs keep working.
- `reasoning_effort` is only sent to NVIDIA by default (`LLM_REASONING_EFFORT` to override).

**GitHub Action**
- The recommended setup is now `uses: Sidd-hass/breaking-code-changes-review-agent@v1` directly,
  so the code version always matches the tag. The project template uses it.
- The HTML report is uploaded by the action itself (`upload_report`). New output `report_path`;
  `html_report` still sets where it is written.

**Fixes**
- The HTML report now includes the security/dependency/secret/quality findings and escapes all
  PR, scanner and model text.
- Scanner script: native mode when the scanners are installed (`SCANNER_MODE`).

**Project**
- MIT LICENSE file, rewritten README, test + Docker smoke-test workflow, release workflow that
  publishes the image and moves the `v1` tag.
- Removed unused `openai` dependency and stray test files from the repository root.

## v1.2.0

- Multi-language PR safety review: Semgrep, Trivy and Gitleaks findings scoped to the PR, with
  AI fix advice, inline GitHub suggestions, blocking gates and an approval-time re-check.
- Project template, installers and TEMPLATE_SETUP.md.

## v1.0.0

- Initial release: AI production breaking-change review for GitHub pull requests.
