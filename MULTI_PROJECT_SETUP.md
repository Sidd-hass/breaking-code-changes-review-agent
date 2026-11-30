# Using prod-guard in multiple projects

prod-guard reviews every pull request for changes that can break production (database
migrations, removed API fields, missing environment variables, queue changes). It comments
on the PR with **PASS**, **WARN** or **BLOCK**, and can stop the merge on BLOCK.

This repo is the **template**. Your projects do not copy the agent. Each one adds one small
file that calls the shared workflow in this repo.

```
your-project-A ──┐
your-project-B ──┼──► .github/workflows/prod-guard-reusable.yml (this repo)
your-project-C ──┘            │
                              ▼
                    action.yml → src/ (the agent) → NVIDIA API → PR comment
```

When this repo changes, every project uses the new version on its next pull request.

## Files

| File | Where | Purpose |
|---|---|---|
| `.github/workflows/prod-guard-reusable.yml` | this repo | The shared workflow every project calls |
| `action.yml` | this repo | Installs and runs the agent |
| `templates/project/.github/workflows/prod-guard.yml` | copy into each project | Calls the shared workflow on every PR |
| `templates/project/.prod-guard.yml` | copy into each project (optional) | Per-project ignore list and override token |

## Add prod-guard to a project

### 1. Copy the caller file

Copy `templates/project/.github/workflows/prod-guard.yml` from this repo into the project at
the same path: `.github/workflows/prod-guard.yml`.

Optional: also copy `templates/project/.prod-guard.yml` to the project root.

### 2. Add the API key as a secret

In the project on GitHub: **Settings → Secrets and variables → Actions → New repository secret**

- Name: `NVIDIA_API_KEY`
- Value: your key from https://build.nvidia.com

This is a personal account, so every project needs its own copy of the secret.

### 3. Push

```bash
git add .github/workflows/prod-guard.yml .prod-guard.yml
git commit -m "Add prod-guard production safety check"
git push
```

### 4. Test it

Open a pull request in the project. You should see:

- a check called **prod-guard / prod-guard assessment** under the PR's Checks tab
- a comment from the bot with the verdict, risk score and any problems found
- a summary on the workflow run page

The bot edits the same comment on every new push to the PR instead of adding new ones.

## Per-project settings

### Workflow settings

Uncomment the `with:` block in the project's `.github/workflows/prod-guard.yml`:

```yaml
jobs:
  prod-guard:
    uses: Sidd-hass/breaking-code-changes-review-agent/.github/workflows/prod-guard-reusable.yml@main
    secrets:
      NVIDIA_API_KEY: ${{ secrets.NVIDIA_API_KEY }}
    with:
      fail_on_severity: "CRITICAL"   # CRITICAL, HIGH (default) or MEDIUM
      block_on_breaking: "false"     # "false" = comment only, never fail the check
      model: "moonshotai/kimi-k3.1-pro"
```

| Setting | Default | Meaning |
|---|---|---|
| `fail_on_severity` | `HIGH` | Lowest severity that counts as blocking |
| `block_on_breaking` | `true` | Fail the check when the verdict is BLOCK |
| `model` | `moonshotai/kimi-k3.1-pro` | NVIDIA model used for the review |

### `.prod-guard.yml` (project root)

```yaml
version: "1.0"
ignore_paths:          # replaces the default list, so keep the ones you still want
  - "docs/**"
  - "*.md"
  - "tests/**"
  - ".github/**"
rules:
  allow_override_token: true
  override_token: "[ALLOW-BREAKING-CHANGE]"
```

## Letting a known breaking change through

Put `[ALLOW-BREAKING-CHANGE]` anywhere in the PR description. A BLOCK verdict becomes WARN and
the comment notes that it was overridden. Set `allow_override_token: false` in
`.prod-guard.yml` to turn this off for a project.

## Making merges wait for the check

In the project: **Settings → Branches → Add branch ruleset** (or branch protection rule) for
`main`, enable **Require status checks to pass**, and add **prod-guard assessment**.

## Updating and pinning

- Projects that call `@main` always get the latest version of this repo.
- To freeze a project on a known-good version, replace `@main` with a tag or commit SHA in the
  project's `prod-guard.yml`, for example `...prod-guard-reusable.yml@v1.0.0`. Create the tag
  here with `git tag v1.0.0 && git push origin v1.0.0`.

## Running it on your PC before opening a PR

```bash
git clone https://github.com/Sidd-hass/breaking-code-changes-review-agent.git ~/prod-guard
python -m venv ~/prod-guard/.venv
~/prod-guard/.venv/bin/pip install -r ~/prod-guard/requirements.txt

export NVIDIA_API_KEY="nvapi-..."     # leave unset to use only the built-in pattern checks
cd /path/to/your-project
PYTHONPATH=~/prod-guard ~/prod-guard/.venv/bin/python -m src.cli review --base main --export-html prod-guard-report.html
```

Windows PowerShell:

```powershell
$agent = "C:\tools\prod-guard"
git clone https://github.com/Sidd-hass/breaking-code-changes-review-agent.git $agent
python -m venv "$agent\.venv"
& "$agent\.venv\Scripts\pip" install -r "$agent\requirements.txt"

$env:NVIDIA_API_KEY = "nvapi-..."
$env:PYTHONPATH = $agent
cd C:\path\to\your-project
& "$agent\.venv\Scripts\python" -m src.cli review --base main --export-html prod-guard-report.html
```

Use `review`, not `check`: `check` and `mock-demo` currently fail when they reach the HTML export step.

## Troubleshooting

| Problem | Cause and fix |
|---|---|
| Workflow fails with "secret NVIDIA_API_KEY is required" | The project has no `NVIDIA_API_KEY` secret. Add it (step 2). |
| No comment on the PR | The caller file needs `permissions: pull-requests: write`. PRs from forks get a read-only token, so they cannot comment. |
| "No NVIDIA_API_KEY detected" or API timeout in the log | The agent falls back to its built-in pattern checks. The run still works but finds less. Check the key and the NVIDIA quota. |
| `ModuleNotFoundError: src.cli` or an import error from the project's own code | The project has its own `src/__init__.py` package, which clashes with the agent's `src` package. Rename the agent package to fix it. |
| Diff is empty or wrong | The checkout needs full history (`fetch-depth: 0`). The shared workflow already sets this. |
| Large PRs are cut off | Only the first 60,000 characters of the diff are reviewed (`MAX_DIFF_CHARS`). |

## Privacy

Every pull request diff is sent to the NVIDIA API (`integrate.api.nvidia.com`). Only enable
prod-guard on projects whose code may leave your network.
