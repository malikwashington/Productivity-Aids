# Dockerfile stub - powershell/service.ps1 (Windows container). Not built here.
# HttpListener binds http://+:8080/; the urlacl below lets the non-admin ContainerUser do that.
FROM mcr.microsoft.com/windows/servercore:ltsc2022@sha256:__PIN_DIGEST__
ARG VERSION=0.0.0
ARG COMMIT=unknown
ARG SOURCE=unknown
LABEL org.opencontainers.image.revision="${COMMIT}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}"
ENV SERVICE_VERSION=$VERSION SERVICE_COMMIT=$COMMIT
WORKDIR C:\\app
COPY service.ps1 C:\\app\\service.ps1
RUN netsh http add urlacl url=http://+:8080/ user="User Manager\ContainerUser"
USER ContainerUser
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD ["powershell", "-NoProfile", "-Command", "try { if ((Invoke-WebRequest -UseBasicParsing http://localhost:8080/healthz -TimeoutSec 3).StatusCode -eq 200) { exit 0 } } catch { }; exit 1"]
ENTRYPOINT ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "C:\\app\\service.ps1", "-Prefix", "http://+:8080/"]
