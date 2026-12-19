# Egress Allowlist

One reviewed egress allowlist. Prove it from inside the network, then render it as AWS, Azure or GCP firewall rules. Includes mirror configs so package managers never need the internet.

**Technology:** Python 3.9+ (standard library: `socket`, `ssl`), Terraform JSON, pip / npm / NuGet / Terraform / container registry config

## Why

Answers *"can this workload reach exactly what it needs, and nothing else?"*

In a locked-down network, egress is where projects stall. "Can the runner reach the package
mirror?" takes a ticket, a week and three screenshots. Then a firewall change opens more than anyone
asked for, and nobody can prove what is reachable today. The fix is one file that is the source of
truth: destination, port, purpose, owner and env for every entry, plus the destinations that **must**
stay blocked. Probe that file from where the workload runs and keep the evidence. Render the same
file into firewall rules, so the request and the reality cannot drift apart.

## Usage

```bash
python egress_probe.py list   --config egress.json --env prod                  # table for the change request
python egress_probe.py render --config egress.json --env prod --vendor aws     # rendered/aws/egress.tf.json
python egress_probe.py probe  --config egress.json --env prod --label ci-runner \
                              --proxy http://proxy.example.com:3128 --ca-file corp-ca.pem --out evidence/egress-prod.json
```

Run `probe` **from the network position being tested**: the CI runner, the VM subnet, a pod. A probe
from a laptop proves nothing about the runner.

### Inputs

`egress.example.json`:

| Field | Meaning |
|---|---|
| `entries[].destination` | FQDN, `*.wildcard.fqdn`, IP or CIDR. `0.0.0.0/0` is rejected; that is not an allowlist |
| `entries[].port`, `protocol` (`tcp` default), `tls` (default true on 443) | what to open and how to test it |
| `entries[].purpose`, `owner`, `env` (list or `"*"`) | required; `owner` is a role, never a person |
| `entries[].probe_host` | a real host to test for a wildcard entry |
| `must_deny[]` | `destination`, `port`, `purpose`, optional `env`: must **fail** to connect |
| `proxy.url`, `ca_bundle` | defaults for `--proxy` / `--ca-file`. Proxy credentials are refused |

| `probe` flag | Meaning |
|---|---|
| `--timeout` | per-connection seconds (default 3) |
| `--proxy` | probe through an HTTP CONNECT proxy; a non-200 answer counts as blocked |
| `--ca-file` | trust bundle for TLS verification (corporate interception CA) |
| `--label` | free text recorded in the evidence ("ci-runner", "app-subnet") |

## Output

`probe` prints one line per check and writes the evidence JSON. The JSON records the UTC time, env,
label, `allowlist_sha256` (ties the evidence to the reviewed file), `via_proxy`, and per check:
`tcp`, `tls_ok`, `tls_version`, cert issuer and expiry, latency, and `pass`/`fail`/`skipped`.

| Check | Passes when |
|---|---|
| allowed | TCP connects and, for TLS entries, a **verified** TLS 1.2+ handshake with SNI succeeds |
| must-deny | TCP does **not** connect: refused, timeout, DNS failure, or the proxy refuses CONNECT. A TCP connection with a failed TLS handshake still counts as reachable |
| CIDR / UDP entries | skipped: a single TCP connect cannot prove a range or a UDP flow |

`render` writes `<out>/<vendor>/egress.tf.json`. Every identifier is a Terraform variable. The
`aws/`, `azure/` and `gcp/` folders hold the example allowlist rendered for `prod`, as a
reference (a test keeps them current):

| Vendor | Rendered as |
|---|---|
| `aws` | `aws_vpc_security_group_egress_rule` per IP/CIDR entry, plus an `aws_networkfirewall_rule_group` domain **ALLOWLIST** (TLS SNI + HTTP Host; `*.x` becomes `.x`) |
| `azure` | `azurerm_firewall_policy_rule_collection_group`: application rules for FQDNs (wildcards allowed), network rules for IPs |
| `gcp` | `google_compute_firewall` EGRESS allows per CIDR, plus a priority-65000 **deny-all**; `google_compute_network_firewall_policy_rule` with `dest_fqdns` for FQDNs. Wildcards are not supported there: you get a warning, so use the proxy |

Exit codes: 0 everything as expected, 1 an allowed destination is unreachable or a must-deny is reachable, 2 bad config.

### mirrors/

| File | For |
|---|---|
| `pip.conf` | single index, no `extra-index-url` (dependency confusion), CA bundle instead of `trusted-host`, wheels only |
| `.npmrc` | registry and scope pinned to the mirror, `ignore-scripts`, no tokens in the file |
| `nuget.config` | `<clear/>` + package source mapping + signature validation |
| `terraform.rc` | `provider_installation { network_mirror }` with no `direct` fallback (filesystem variant: `tf-bootstrap mirror`) |
| `registries.conf`, `daemon.json`, `containerd-hosts.toml` | container pulls redirected to the pull-through cache, short names refused |
| `PROXY.md` | proxy env vars, `NO_PROXY` (including metadata), CA handling, and how to prove it |

`{{var}}` placeholders are filled by `project-forge`. See `module.json` `vars`.

## Notes

- Tests run only against servers on `127.0.0.1`: a plain TCP listener, a closed port and a fake
  CONNECT proxy. A real TLS handshake against a trusted certificate was **not** exercised; the tests cover
  only the TLS-failure path. Run one probe against a known-good host before relying on the evidence.
- On Windows, a connect to a closed port can report `timeout` instead of `refused`, because the OS
  retries. Both count as blocked.
- The rendered Terraform was not applied or validated. Network Firewall and Cloud NGFW also need their
  policy and association resources, which are site-specific and not generated here.
- An allowlist is only as good as its review. Treat `egress.json` like code: CODEOWNERS, a PR per change,
  and `list` output in the change request.
