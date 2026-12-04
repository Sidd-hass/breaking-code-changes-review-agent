#!/usr/bin/env sh
# prod-guard on any CI system (CircleCI, Drone, Buildkite, TeamCity, Woodpecker, a cron job...)
# or on your own machine. Run from the root of a git checkout that has history.
#
#   LLM_API_KEY=...  PROD_GUARD_BASE_BRANCH=main  sh any-ci.sh
#
# Exit code: 0 = pass/warn, 1 = blocking findings, 2 = setup problem (no git repo / branch).
# Reports: ./prod-guard-report/ (report.html, report.json, report.md, prod-guard.sarif)
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD:/workspace" \
  -e LLM_API_KEY -e LLM_BASE_URL -e LLM_MODEL \
  -e PROD_GUARD_BASE_BRANCH="${PROD_GUARD_BASE_BRANCH:-main}" \
  ghcr.io/sidd-hass/prod-guard:1 ci "$@"
