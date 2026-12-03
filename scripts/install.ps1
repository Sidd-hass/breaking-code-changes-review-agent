# Add prod-guard PR checks to an existing project (Windows). Run from the project's root:
#
#   irm https://raw.githubusercontent.com/Sidd-hass/breaking-code-changes-review-agent/main/scripts/install.ps1 | iex
#
# Set $env:PROD_GUARD_FORCE = "1" first to overwrite existing files.
$ErrorActionPreference = "Stop"

$repo = "Sidd-hass/breaking-code-changes-review-agent"
$ref = if ($env:PROD_GUARD_REF) { $env:PROD_GUARD_REF } else { "main" }
$baseUrl = "https://raw.githubusercontent.com/$repo/$ref/templates/project"
$files = @(".github/workflows/prod-guard.yml", ".github/pull_request_template.md", ".prod-guard.yml")
$force = $env:PROD_GUARD_FORCE -eq "1"

$root = git rev-parse --show-toplevel 2>$null
if (-not $root) { Write-Error "Run this inside a git repository." }
Set-Location $root

foreach ($f in $files) {
    if ((Test-Path $f) -and -not $force) {
        Write-Host "exists, kept: $f   (set PROD_GUARD_FORCE=1 to overwrite)"
        continue
    }
    $dir = Split-Path $f -Parent
    if ($dir) { New-Item -ItemType Directory -Force $dir | Out-Null }
    Invoke-WebRequest -UseBasicParsing "$baseUrl/$f" -OutFile $f
    Write-Host "created:      $f"
}

Write-Host @"

Next steps:
  1. git add .github .prod-guard.yml; git commit -m "Add prod-guard PR checks"; git push
  2. Add the secret NVIDIA_API_KEY (Settings > Secrets and variables > Actions),
     or once as an organization secret for every repo.
  3. Branch protection on main: require the status check "prod-guard / review".
     Optional final gate after approval: also require "prod-guard-approval / review".
"@
