# syntax=docker/dockerfile:1
# Hardened multi-stage .NET image (SDK to build, ASP.NET runtime to run).
# Replace __PIN_DIGEST__ with digests from your registry mirror of the vendor images.
# Build:  docker build $(python ../../labels.py --format build-args) --build-arg APP=MyService -t app:1.0.0 .
ARG REGISTRY=registry.example.com
ARG SDK_IMAGE=${REGISTRY}/dotnet/sdk:8.0@sha256:__PIN_DIGEST__
ARG RUNTIME_IMAGE=${REGISTRY}/dotnet/aspnet:8.0@sha256:__PIN_DIGEST__

FROM ${SDK_IMAGE} AS build
ARG APP=App
WORKDIR /src
COPY *.csproj packages.lock.json ./
# --locked-mode: fail if packages.lock.json does not match (supply-chain-check: dotnet-no-lockfile)
RUN dotnet restore --locked-mode
COPY . .
RUN dotnet publish "${APP}.csproj" -c Release -o /out --no-restore /p:UseAppHost=false

FROM ${RUNTIME_IMAGE} AS runtime
ARG APP=App
ARG REVISION=unknown
ARG SOURCE=unknown
ARG VERSION=0.0.0
ARG CREATED=1970-01-01T00:00:00Z
LABEL org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.created="${CREATED}"
ENV ASPNETCORE_HTTP_PORTS=8080 DOTNET_RUNNING_IN_CONTAINER=true DOTNET_CLI_TELEMETRY_OPTOUT=1 APP_DLL=${APP}.dll
WORKDIR /app
COPY --from=build --chown=1654:1654 /out ./
# .NET 8+ images define a non-root "app" user, uid 1654
USER 1654
EXPOSE 8080
# runtime images ship no curl: a TCP probe with bash avoids adding packages
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
  CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8080"]
ENTRYPOINT ["sh", "-c", "exec dotnet \"$APP_DLL\""]
