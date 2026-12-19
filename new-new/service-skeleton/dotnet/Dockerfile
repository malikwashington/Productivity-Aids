# Dockerfile stub - dotnet/Program.cs. Not built here (no Docker or .NET SDK in the authoring environment).
FROM mcr.microsoft.com/dotnet/sdk:8.0@sha256:__PIN_DIGEST__ AS build
WORKDIR /src
COPY Service.csproj Program.cs ./
RUN dotnet publish -c Release -o /out --nologo

# aspnet runtime image has no curl/wget; the published app answers its own health probe.
FROM mcr.microsoft.com/dotnet/aspnet:8.0@sha256:__PIN_DIGEST__
ARG VERSION=0.0.0
ARG COMMIT=unknown
ARG BUILD_TIME=unknown
ARG SOURCE=unknown
LABEL org.opencontainers.image.revision="${COMMIT}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}"
ENV SERVICE_VERSION=$VERSION SERVICE_COMMIT=$COMMIT SERVICE_BUILD_TIME=$BUILD_TIME \
    SERVICE_HOST=0.0.0.0 SERVICE_PORT=8080
WORKDIR /app
COPY --from=build /out .
USER app
EXPOSE 8080
# Uses bash's /dev/tcp so no extra tool is installed; swap for a distroless-friendly probe binary if required.
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8080 && printf 'GET /healthz HTTP/1.0\\r\\n\\r\\n' >&3 && head -1 <&3 | grep -q ' 200 '"]
ENTRYPOINT ["dotnet", "service.dll"]
