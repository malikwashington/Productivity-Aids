# syntax=docker/dockerfile:1
# Hardened multi-stage Node image. Replace __PIN_DIGEST__ with the digest from your registry.
# Build:  docker build $(python ../../labels.py --format build-args) -t app:1.0.0 .
ARG REGISTRY=registry.example.com
ARG NODE_IMAGE=${REGISTRY}/base/node:20-slim@sha256:__PIN_DIGEST__

FROM ${NODE_IMAGE} AS build
WORKDIR /src
COPY package.json package-lock.json ./
# npm ci: exact lockfile install, fails if package.json and the lockfile disagree
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY . .
RUN npm run build && npm prune --omit=dev

FROM ${NODE_IMAGE} AS runtime
ARG REVISION=unknown
ARG SOURCE=unknown
ARG VERSION=0.0.0
ARG CREATED=1970-01-01T00:00:00Z
LABEL org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.created="${CREATED}"
ENV NODE_ENV=production PORT=8080
WORKDIR /app
COPY --from=build --chown=node:node /src/node_modules ./node_modules
COPY --from=build --chown=node:node /src/dist ./dist
COPY --from=build --chown=node:node /src/package.json ./
# the official node image ships an unprivileged "node" user (uid 1000)
USER node
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:'+(process.env.PORT||8080)+'/healthz').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]
CMD ["node", "dist/server.js"]
