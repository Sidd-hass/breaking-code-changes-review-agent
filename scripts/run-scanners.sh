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
# Two ways to run the scanners (SCANNER_MODE):
#   native  the binaries are on PATH (the prod-guard Docker image ships them)
#   docker  each scanner runs in a pinned Docker image (GitHub runners, dev machines)
#   auto    native when all scanners are installed, otherwise docker (default)
# Overrides: GITLEAKS_IMAGE, SEMGREP_IMAGE, TRIVY_IMAGE, SEMGREP_CONFIG, TRIVY_SEVERITY, SCANNERS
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
SCANNER_MODE="${SCANNER_MODE:-auto}"
EXCLUDE_DIR="${EXCLUDE_DIR:-.prod-guard-agent}"   # where the reusable workflow checks out prod-guard itself

REPO="$(git rev-parse --show-toplevel)"
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
TRIVY_CACHE="${TRIVY_CACHE_DIR:-$HOME/.cache/prod-guard-trivy}"
mkdir -p "$TRIVY_CACHE"

STATUS_FILE="$OUT_DIR/scanner-status.txt"   # read by the report: a failed scan must never look clean
: > "$STATUS_FILE"
record() { echo "$1=$2" >> "$STATUS_FILE"; }

log()  { echo "[prod-guard] $*"; }
warn() { if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning title=prod-guard scanner::$*"; else echo "[prod-guard] WARNING: $*" >&2; fi; }
has()  { case " $SCANNERS " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }

if [ "$SCANNER_MODE" = "auto" ]; then
  SCANNER_MODE="native"
  for s in $SCANNERS; do command -v "$s" >/dev/null 2>&1 || SCANNER_MODE="docker"; done
fi
if [ "$SCANNER_MODE" = "docker" ] && ! command -v docker >/dev/null 2>&1; then
  warn "scanners not installed and docker not found: skipping security scanners (use the prod-guard Docker image to get them)."
  for s in $SCANNERS; do record "$s" "skipped (not installed, no docker)"; done
  exit 0
fi
log "scanner mode: $SCANNER_MODE"
USER_ARGS=(--user "$(id -u):$(id -g)" -e HOME=/tmp)

MERGE_BASE=""
if [ -n "$BASE_REF" ]; then
  MERGE_BASE="$(git -C "$REPO" merge-base "$BASE_REF" HEAD 2>/dev/null || true)"
  [ -z "$MERGE_BASE" ] && warn "could not find merge-base with $BASE_REF; scanning without a baseline."
fi

run_gitleaks() {
  local log_opts="-1"
  [ -n "$MERGE_BASE" ] && log_opts="$MERGE_BASE..HEAD"
  log "gitleaks: scanning commits $log_opts"
  local args=(git --log-opts="$log_opts" --redact --no-banner --exit-code 0 --report-format sarif)
  if [ "$SCANNER_MODE" = "native" ]; then
    gitleaks "${args[@]}" --report-path "$OUT_DIR/gitleaks.sarif" "$REPO"
  else
    docker run --rm "${USER_ARGS[@]}" -v "$REPO:/repo" -v "$OUT_DIR:/out" "$GITLEAKS_IMAGE" \
      "${args[@]}" --report-path /out/gitleaks.sarif /repo
  fi
}

run_semgrep() {
  local baseline=()
  [ -n "$MERGE_BASE" ] && baseline=(--baseline-commit "$MERGE_BASE")
  log "semgrep: config $SEMGREP_CONFIG ${MERGE_BASE:+(new findings since ${MERGE_BASE:0:8})}"
  local args=(scan --config "$SEMGREP_CONFIG" "${baseline[@]}" --exclude "$EXCLUDE_DIR" --metrics off --quiet --sarif)
  if [ "$SCANNER_MODE" = "native" ]; then
    (cd "$REPO" && SEMGREP_SEND_METRICS=off semgrep "${args[@]}" --output "$OUT_DIR/semgrep.sarif")
  else
    # the semgrep image insists on the code being mounted at /src
    docker run --rm "${USER_ARGS[@]}" -v "$REPO:/src" -v "$OUT_DIR:/out" -w /src \
      -e SEMGREP_SEND_METRICS=off "$SEMGREP_IMAGE" semgrep "${args[@]}" --output /out/semgrep.sarif
  fi
}

run_trivy() {
  log "trivy: dependencies + IaC misconfiguration"
  local args=(fs --quiet --scanners vuln,misconfig --severity "$TRIVY_SEVERITY"
              --skip-dirs node_modules --skip-dirs vendor --skip-dirs .git --skip-dirs "$EXCLUDE_DIR"
              --format sarif)
  if [ "$SCANNER_MODE" = "native" ]; then
    (cd "$REPO" && trivy "${args[@]}" --cache-dir "$TRIVY_CACHE" --output "$OUT_DIR/trivy.sarif" .)
  else
    docker run --rm "${USER_ARGS[@]}" -v "$REPO:/repo:ro" -v "$OUT_DIR:/out" -v "$TRIVY_CACHE:/cache" \
      "$TRIVY_IMAGE" "${args[@]}" --cache-dir /cache --output /out/trivy.sarif /repo
  fi
}

for s in gitleaks semgrep trivy; do
  has "$s" || continue
  if "run_$s"; then record "$s" ok; else warn "$s failed"; record "$s" failed; fi
done

log "SARIF written to $OUT_DIR:"
ls -1 "$OUT_DIR" 2>/dev/null | sed 's/^/  /'
exit 0
