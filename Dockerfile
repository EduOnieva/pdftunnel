# syntax=docker/dockerfile:1.7
# pdftunnel: publish PDFs and other files from a folder through a Cloudflare Tunnel.
# Three stages: resolve the locked Python environment with uv, take cloudflared from its
# official image, and copy both onto a slim runtime that runs as an unprivileged user.

FROM python:3.13.18-alpine3.24 AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /bin/uv
# UV_NO_BUILD: a dependency without a musl wheel fails the build here instead of compiling quietly
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_BUILD=1 UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /build
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable

# The static cloudflared binary, from the image Cloudflare publishes. `latest` on purpose: every
# build (each push, the Tuesday rebuild, a manual run of the Release workflow) bundles the newest
# cloudflared, which the startup log and /api/status report
FROM cloudflare/cloudflared:latest AS cloudflared

FROM python:3.13.18-alpine3.24
# apk upgrade: by the time of a weekly rebuild the base image is weeks old, and the musl or
# ssl fix Alpine shipped since is the point of rebuilding. pip, ensurepip, idle and pydoc
# never run here; pip's vendored packages are what image scanners flag, so they leave with it
RUN apk upgrade --no-cache \
    && apk add --no-cache tini tzdata ca-certificates \
    && rm -rf /usr/local/lib/python3.13/site-packages/pip* \
              /usr/local/lib/python3.13/ensurepip \
              /usr/local/lib/python3.13/idlelib \
              /usr/local/bin/pip* /usr/local/bin/idle* /usr/local/bin/pydoc* /usr/local/bin/*-config \
    && addgroup -g 1000 pdftunnel \
    && adduser -D -u 1000 -G pdftunnel -h /home/pdftunnel pdftunnel \
    && mkdir -p /config && chown pdftunnel:pdftunnel /config
COPY --from=cloudflared /usr/local/bin/cloudflared /usr/local/bin/cloudflared
COPY --from=builder /opt/venv /opt/venv
# The VEX statement for the advisory scanners misattribute to cloudflared (see .vex/). Read
# from here by scanners for a local build; the published images carry it as an attestation,
# since an image with SBOM and provenance attestations is only read for those
COPY .vex/cloudflared.vex.json /var/lib/db/cloudflared.vex.json
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CONFIG_DIR=/config \
    TZ=Etc/UTC
USER pdftunnel
# No VOLUME line: with mounts on sub-folders of /config, Docker would add an unnamed volume at
# /config as well, and a forgotten mount would be written there without a word. Without it, a
# forgotten mount shows at once on the read-only root: `run` warns that it cannot create
# state/ and keeps the counters in memory
# Informational: the server listens on the loopback interface unless WEB_BIND says otherwise
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["pdftunnel", "healthcheck"]
ENTRYPOINT ["/sbin/tini", "--", "pdftunnel"]
CMD ["run"]
