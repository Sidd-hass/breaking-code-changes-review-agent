# prod-guard: one image that does the whole PR review in any CI/CD system.
#
#   docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/workspace" -e LLM_API_KEY ghcr.io/sidd-hass/prod-guard:1 ci
#
# Contains the prod-guard agent plus Gitleaks, Semgrep and Trivy at pinned versions, so
# no Docker-in-Docker is needed. Run it from the root of a git checkout (with history).
FROM python:3.12-slim

ARG GITLEAKS_VERSION=8.30.1
ARG TRIVY_VERSION=0.76.2
ARG SEMGREP_VERSION=1.187.0
ARG TARGETARCH=amd64

LABEL org.opencontainers.image.title="prod-guard" \
      org.opencontainers.image.description="AI PR review for any language and CI: breaking changes, security, vulnerable dependencies, secrets, code quality" \
      org.opencontainers.image.source="https://github.com/Sidd-hass/breaking-code-changes-review-agent" \
      org.opencontainers.image.licenses="MIT"

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# Gitleaks and Trivy: official release binaries, verified against the release checksums
RUN set -eux; \
    case "$TARGETARCH" in amd64) GL_ARCH=x64; TV_ARCH=64bit ;; arm64) GL_ARCH=arm64; TV_ARCH=ARM64 ;; *) echo "unsupported arch $TARGETARCH"; exit 1 ;; esac; \
    cd /tmp; \
    GL="gitleaks_${GITLEAKS_VERSION}_linux_${GL_ARCH}.tar.gz"; \
    curl -fsSLO "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/${GL}"; \
    curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_checksums.txt" | grep " ${GL}\$" | sha256sum -c -; \
    tar -xzf "$GL" -C /usr/local/bin gitleaks; \
    TV="trivy_${TRIVY_VERSION}_Linux-${TV_ARCH}.tar.gz"; \
    curl -fsSLO "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/${TV}"; \
    curl -fsSL "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_checksums.txt" | grep " ${TV}\$" | sha256sum -c -; \
    tar -xzf "$TV" -C /usr/local/bin trivy; \
    rm -f /tmp/*.tar.gz; \
    gitleaks version; trivy --version

WORKDIR /opt/prod-guard
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "semgrep==${SEMGREP_VERSION}" && semgrep --version

COPY src/ src/
COPY scripts/ scripts/
COPY templates/ templates/
COPY examples/ examples/
RUN printf '#!/bin/sh\nexec python -P -m src.cli "$@"\n' > /usr/local/bin/prod-guard \
 && chmod +x /usr/local/bin/prod-guard scripts/*.sh \
 # The project is mounted from the host/runner with a different owner; this is the
 # image's own git config, so git inside the container accepts that checkout.
 && git config --system --add safe.directory '*'

# Scanner caches live in /tmp so the image works with any --user
ENV PYTHONPATH=/opt/prod-guard \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    TRIVY_CACHE_DIR=/tmp/prod-guard-trivy \
    SEMGREP_SEND_METRICS=off \
    SCANNER_MODE=native

# Run unprivileged. The checkout must be writable by this user (reports + git fetch):
# pass --user "$(id -u):$(id -g)" with docker run; GitLab's default checkout is world-writable.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin prodguard
USER 10001

# Short-lived CLI container: nothing for a health check to probe
HEALTHCHECK NONE

WORKDIR /workspace
ENTRYPOINT ["prod-guard"]
CMD ["ci"]
