# syntax=docker/dockerfile:1
# Hardened multi-stage Python image. Replace __PIN_DIGEST__ with the digest from your registry:
#   docker buildx imagetools inspect registry.example.com/base/python:3.12-slim
# Build:  docker build $(python ../../labels.py --format build-args) -t app:1.0.0 .
ARG REGISTRY=registry.example.com
ARG PY_IMAGE=${REGISTRY}/base/python:3.12-slim@sha256:__PIN_DIGEST__

FROM ${PY_IMAGE} AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
# requirements.txt must be fully pinned with --hash (supply-chain-check/pin_check.py --strict)
COPY requirements.txt .
RUN python -m pip wheel --require-hashes --no-deps --wheel-dir /wheels -r requirements.txt
COPY src/ ./src/

FROM ${PY_IMAGE} AS runtime
ARG REVISION=unknown
ARG SOURCE=unknown
ARG VERSION=0.0.0
ARG CREATED=1970-01-01T00:00:00Z
LABEL org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.created="${CREATED}"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8080
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
WORKDIR /app
COPY --from=build /wheels /wheels
COPY requirements.txt .
RUN python -m pip install --no-index --find-links /wheels --require-hashes -r requirements.txt && rm -rf /wheels
COPY --from=build --chown=10001:10001 /src/src ./src
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import os,urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8080'), timeout=2); sys.exit(0)"]
ENTRYPOINT ["python", "-m", "src.app"]
