FROM python:3.12-slim AS builder
RUN echo build
FROM registry.example.com/base/runtime@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
COPY --from=builder /x /x
FROM builder
