FROM golang:1.22
ARG API_TOKEN
ENV DB_PASSWORD=changeme \
    LOG_LEVEL=info
ADD https://example.com/tool.tar.gz /opt/
RUN curl -fsSL https://example.com/install.sh | sh
RUN go build -o /app ./...
USER root
CMD ["/app"]
