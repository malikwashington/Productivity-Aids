# Dockerfile stub - node/service.js. Not built here (no Docker in the authoring environment).
FROM node:22-slim@sha256:__PIN_DIGEST__
ARG VERSION=0.0.0
ARG COMMIT=unknown
ARG BUILD_TIME=unknown
ARG SOURCE=unknown
LABEL org.opencontainers.image.revision="${COMMIT}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}"
ENV SERVICE_VERSION=$VERSION SERVICE_COMMIT=$COMMIT SERVICE_BUILD_TIME=$BUILD_TIME \
    SERVICE_HOST=0.0.0.0 SERVICE_PORT=8080 NODE_ENV=production
WORKDIR /app
COPY service.js /app/service.js
USER node
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:8080/healthz').then(r=>process.exit(r.status===200?0:1)).catch(()=>process.exit(1))"]
# no npm start wrapper: node is PID 1's direct child target so SIGTERM is delivered
ENTRYPOINT ["node", "/app/service.js"]
