# Proxy and mirror guidance

Two ways out of a locked network. Pick one per destination and write it down in `egress.json`.

| Route | Use for | Why |
|---|---|---|
| **Internal mirror** (pip, npm, NuGet, Terraform providers, container images) | package and image installs | Packages are scanned once, cached, and served even when the internet is unavailable. CI never talks to a public registry. |
| **Explicit forward proxy** (HTTP CONNECT) | the few APIs that cannot be mirrored | One egress point, with an FQDN allowlist and a log of every destination. |

## Environment

```bash
export HTTPS_PROXY=http://{{proxy_host}}:{{proxy_port}}
export HTTP_PROXY=$HTTPS_PROXY
export NO_PROXY=localhost,127.0.0.1,.{{internal_domain}},169.254.169.254   # metadata must not go to the proxy
export REQUESTS_CA_BUNDLE={{ca_bundle_path}} SSL_CERT_FILE={{ca_bundle_path}} NODE_EXTRA_CA_CERTS={{ca_bundle_path}}
```

- Lowercase and uppercase variants are both read by different tools. Set both in CI images.
- If the proxy intercepts TLS, add its CA to the bundle above. **Never** fix TLS errors by turning
  verification off (`verify=False`, `strict-ssl=false`, `--trusted-host`, `-k`).
- Proxy credentials do not go in URLs or config files. Use a network-authenticated proxy, or inject
  them from the secret store at job start.
- Docker daemon proxy is separate (`systemd` drop-in `HTTPS_PROXY` for `docker.service`), and so is
  each container's proxy (`--build-arg` / `~/.docker/config.json` `proxies`).

## Prove it

```bash
python ../egress_probe.py probe --config egress.json --env prod --proxy http://{{proxy_host}}:{{proxy_port}} \
       --ca-file {{ca_bundle_path}} --label ci-runner --out evidence/egress-prod.json
```

The evidence file records the sha256 of the allowlist it tested, so a reviewer can tie the evidence
to the exact reviewed version.
