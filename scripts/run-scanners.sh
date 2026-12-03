#!/usr/bin/env bash
# Run prod-guard's language-agnostic scanners and write SARIF files for `src.cli review --sarif-dir`.
#
#   scripts/run-scanners.sh <out-dir> [base-ref]
#
#   gitleaks  secrets in the commits since <base-ref>
#   semgrep   code security + correctness bugs, 30+ languages (only findings new since <base-ref>)
#   trivy     vulnerable dependencies in lockfiles/manifests of any ecosystem, plus
#             Dockerfile / Kubernetes / Terraform / Helm misconfigurations
#
# Every scanner runs in a pinned Docker image, so the result is the same on GitHub runners
# and on a developer machine (Linux, macOS, or Windows via WSL). Override with env vars:
#   GITLEAKS_IMAGE, SEMGREP_IMAGE, TRIVY_IMAGE, SEMGREP_CONFIG, TRIVY_SEVERITY, SCANNERS
# Any other tool's *.sarif dropped into <out-dir> is picked up too (ESLint, Ruff, golangci-lint...).
set -uo pipefail

OUT_DIR="${1:-${RUNNER_TEMP:-/tmp}/prod-guard-sarif}"
BASE_REF="${2:-}"

GITLEAKS_IMAGE="${GITLEAKS_IMAGE:-ghcr.io/gitleaks/gitleaks:v8.30.1}"
SEMGREP_IMAGE="${SEMGREP_IMAGE:-semgrep/semgrep:1.187.0}"
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.76.2}"
SEMGREP_CONFIG="${SEMGREP_CONFIG:-p/default}"
TRIVY_SEVERITY="${TRIVY_SEVERITY:-LOW,MEDIUM,HIGH,CRITICAL}"
SCANNERS="${SCANNERS:-gitleaks semgrep trivy}"
EXCLUDE_DIR="${EXCLUDE_DIR:-.prod-guard-agent}"   # where the reusable workflow checks out prod-guard itself

REPO="$(git rev-parse --show-toplevel)"
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
TRIVY_CACHE="${TRIVY_CACHE_DIR:-$HOME/.cache/prod-guard-trivy}"
mkdir -p "$TRIVY_CACHE"
USER_ARGS=(--user "$(id -u):$(id -g)" -e HOME=/tmp)

STATUS_FILE="$OUT_DIR/scanner-status.txt"   # read by the report: a failed scan must never look clean
: > "$STATUS_FILE"
record() { echo "$1=$2" >> "$STATUS_FILE"; }

log()  { echo "[prod-guard] $*"; }
warn() { if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning title=prod-guard scanner::$*"; else echo "[prod-guard] WARNING: $*" >&2; fi; }

if ! command -v docker >/dev/null 2>&1; then
  warn "docker not found: skipping security scanners (breaking-change review still runs)."
  for s in $SCANNERS; do record "$s" "skipped (docker not found)"; done
  exit 0
fi

MERGE_BASE=""
if [ -n "$BASE_REF" ]; then
  MERGE_BASE="$(git -C "$REPO" merge-base "$BASE_REF" HEAD 2>/dev/null || true)"
  [ -z "$MERGE_BASE" ] && warn "could not find merge-base with $BASE_REF; scanning without a baseline."
fi

has() { case " $SCANNERS " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }

if has gitleaks; then
  if [ -n "$MERGE_BASE" ]; then LOG_OPTS="$MERGE_BASE..HEAD"; else LOG_OPTS="-1"; fi
  log "gitleaks: scanning commits $LOG_OPTS"
  docker run --rm "${USER_ARGS[@]}" -v "$REPO:/repo" -v "$OUT_DIR:/out" "$GITLEAKS_IMAGE" \
    git /repo --log-opts="$LOG_OPTS" --redact --no-banner --exit-code 0 \
    --report-format sarif --report-path /out/gitleaks.sarif \
    && record gitleaks ok || { warn "gitleaks failed"; record gitleaks failed; }
fi

if has semgrep; then
  BASELINE_ARGS=()
  [ -n "$MERGE_BASE" ] && BASELINE_ARGS=(--baseline-commit "$MERGE_BASE")
  log "semgrep: config $SEMGREP_CONFIG ${MERGE_BASE:+(new findings since ${MERGE_BASE:0:8})}"
  # the semgrep image insists on the code being mounted at /src
  docker run --rm "${USER_ARGS[@]}" -v "$REPO:/src" -v "$OUT_DIR:/out" -w /src \
    -e SEMGREP_SEND_METRICS=off "$SEMGREP_IMAGE" \
    semgrep scan --config "$SEMGREP_CONFIG" "${BASELINE_ARGS[@]}" --exclude "$EXCLUDE_DIR" --metrics off --quiet \
    --sarif --output /out/semgrep.sarif \
    && record semgrep ok || { warn "semgrep failed"; record semgrep failed; }
fi

if has trivy; then
  log "trivy: dependencies + IaC misconfiguration"
  docker run --rm "${USER_ARGS[@]}" -v "$REPO:/repo:ro" -v "$OUT_DIR:/out" -v "$TRIVY_CACHE:/cache" \
    "$TRIVY_IMAGE" fs --cache-dir /cache --quiet \
    --scanners vuln,misconfig --severity "$TRIVY_SEVERITY" \
    --skip-dirs node_modules --skip-dirs vendor --skip-dirs .git --skip-dirs "$EXCLUDE_DIR" \
    --format sarif --output /out/trivy.sarif /repo \
    && record trivy ok || { warn "trivy failed"; record trivy failed; }
fi

log "SARIF written to $OUT_DIR:"
ls -1 "$OUT_DIR" 2>/dev/null | sed 's/^/  /'
exit 0
