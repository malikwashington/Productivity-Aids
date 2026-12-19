# Dockerfile stub - python/service.py. Not built here (no Docker in the authoring environment).
# Pin the base image by digest from your approved registry; the tag alone is not reproducible.
FROM python:3.12-slim@sha256:__PIN_DIGEST__
ARG VERSION=0.0.0
ARG COMMIT=unknown
ARG BUILD_TIME=unknown
ARG SOURCE=unknown
LABEL org.opencontainers.image.revision="${COMMIT}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}"
ENV SERVICE_VERSION=$VERSION SERVICE_COMMIT=$COMMIT SERVICE_BUILD_TIME=$BUILD_TIME \
    SERVICE_HOST=0.0.0.0 SERVICE_PORT=8080 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY service.py /app/service.py
USER 65532:65532
EXPOSE 8080
# The shared contract: /healthz answers 200 while the process is alive.
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2).status == 200 else 1)"]
# exec form, so SIGTERM reaches the process and graceful shutdown runs
ENTRYPOINT ["python", "/app/service.py"]
