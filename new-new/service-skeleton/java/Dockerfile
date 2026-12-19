# Dockerfile stub - java/Service.java. Not built here (no Docker or JDK in the authoring environment).
FROM eclipse-temurin:21-jdk@sha256:__PIN_DIGEST__ AS build
WORKDIR /src
COPY Service.java .
RUN javac -d /out Service.java

FROM eclipse-temurin:21-jre@sha256:__PIN_DIGEST__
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
COPY --from=build /out /app
USER 65532:65532
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8080 && printf 'GET /healthz HTTP/1.0\\r\\n\\r\\n' >&3 && head -1 <&3 | grep -q ' 200 '"]
ENTRYPOINT ["java", "-cp", "/app", "Service"]
