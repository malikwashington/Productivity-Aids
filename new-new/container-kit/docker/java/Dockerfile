# syntax=docker/dockerfile:1
# Hardened multi-stage Java image (JDK + Maven to build, JRE to run).
# Replace __PIN_DIGEST__ with digests from your registry mirror.
# Build:  docker build $(python ../../labels.py --format build-args) -t app:1.0.0 .
ARG REGISTRY=registry.example.com
ARG BUILD_IMAGE=${REGISTRY}/base/maven:3.9-eclipse-temurin-21@sha256:__PIN_DIGEST__
ARG RUNTIME_IMAGE=${REGISTRY}/base/eclipse-temurin:21-jre@sha256:__PIN_DIGEST__

FROM ${BUILD_IMAGE} AS build
WORKDIR /src
# settings.xml points Maven at the internal mirror; credentials come from a build secret
COPY pom.xml .
RUN --mount=type=secret,id=maven_settings,target=/root/.m2/settings.xml \
    mvn -B -q dependency:go-offline
COPY src ./src
RUN --mount=type=secret,id=maven_settings,target=/root/.m2/settings.xml \
    mvn -B -q -o package -DskipTests && cp target/*.jar /app.jar

FROM ${RUNTIME_IMAGE} AS runtime
ARG REVISION=unknown
ARG SOURCE=unknown
ARG VERSION=0.0.0
ARG CREATED=1970-01-01T00:00:00Z
LABEL org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.created="${CREATED}"
ENV JAVA_TOOL_OPTIONS="-XX:MaxRAMPercentage=75 -XX:+ExitOnOutOfMemoryError" SERVER_PORT=8080
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
WORKDIR /app
COPY --from=build --chown=10001:10001 /app.jar ./app.jar
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
  CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8080"]
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
