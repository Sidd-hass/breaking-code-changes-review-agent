#!/usr/bin/env bash
# Add prod-guard PR checks to an existing project. Run from the project's root:
#
#   curl -fsSL https://raw.githubusercontent.com/Sidd-hass/breaking-code-changes-review-agent/main/scripts/install.sh | bash
#
# Existing files are kept unless you pass --force:  ... | bash -s -- --force
set -euo pipefail

REPO="Sidd-hass/breaking-code-changes-review-agent"
REF="${PROD_GUARD_REF:-main}"
BASE_URL="https://raw.githubusercontent.com/$REPO/$REF/templates/project"
FILES=(
  ".github/workflows/prod-guard.yml"
  ".github/pull_request_template.md"
  ".prod-guard.yml"
)
FORCE="false"
[ "${1:-}" = "--force" ] && FORCE="true"

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "Run this inside a git repository." >&2; exit 1; }
cd "$ROOT"

for f in "${FILES[@]}"; do
  if [ -e "$f" ] && [ "$FORCE" != "true" ]; then
    echo "exists, kept: $f   (use --force to overwrite)"
    continue
  fi
  mkdir -p "$(dirname "$f")"
  curl -fsSL "$BASE_URL/$f" -o "$f"
  echo "created:      $f"
done

cat <<'EOF'

Next steps:
  1. git add .github .prod-guard.yml && git commit -m "Add prod-guard PR checks" && git push
  2. Add the secret NVIDIA_API_KEY (Settings > Secrets and variables > Actions),
     or once as an organization secret for every repo.
  3. Branch protection on main: require the status check "prod-guard / review".
     Optional final gate after approval: also require "prod-guard-approval / review".
EOF
