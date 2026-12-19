# Container Kit

Hardened container templates for four stacks, plus stdlib linters that prove the templates and anything
derived from them are still hardened.

**Technology:** Python 3.9+ standard library (linters); Docker/Podman, Compose, Dev Containers, Kubernetes (templates)

## Why

Answers *"would this image and these manifests pass a security review with no comments?"*. In a
locked-down environment the first container you submit gets the same review comments every time: a
mutable base tag, root at runtime, no health check, `curl | sh`, a password in `ENV`, `.git` in the build
context, a compiler in production, no idea which commit it came from. Each of those comments costs a day.

This kit ships templates that already answer all of them, and linters that keep it that way. The linters
are stdlib-only and line-based, so they run on any agent with no Docker daemon, no cluster and no
third-party scanner.

| Path | What it is |
|---|---|
| `container_lint.py` | Dockerfile/Containerfile linter (11 rules, below) |
| `k8s_lint.py` | restricted-baseline check for workloads, plus a default-deny NetworkPolicy per namespace |
| `labels.py` | OCI `revision` / `source` / `version` / `created` from git, as `--label` or `--build-arg` |
| `docker/{python,node,dotnet,java}/` | multi-stage Dockerfile + `.dockerignore`: pinned base via `${REGISTRY}`, non-root numeric USER, HEALTHCHECK, OCI labels, lockfile-exact installs |
| `devcontainer/devcontainer.json` | builds the repo's own `build` stage, drops capabilities, no online "features" |
| `compose/` | local Postgres + Redis + app: `${REGISTRY_MIRROR}`, digest-pinned, bound to 127.0.0.1, file-based secrets |
| `podman/README.md` | the same workflow, rootless and daemonless |
| `k8s/` | Namespace (Pod Security `restricted`), default-deny + DNS-only egress NetworkPolicies, restricted Deployment |

## Usage

```bash
# lint a Dockerfile (or a folder of them)
python container_lint.py Dockerfile --allowed-registry registry.example.com
python container_lint.py docker/ --config container-kit.json --allow-placeholder-digest   # templates

# build with traceable labels
docker build $(python labels.py --format build-args) -t app:1.0.0 .      # templates read REVISION/SOURCE/VERSION/CREATED
docker build $(python labels.py) -t app:1.0.0 .                          # any Dockerfile: --label k=v

# lint manifests (render Helm / kustomize first)
python k8s_lint.py k8s/
helm template ./chart > rendered.yaml && python k8s_lint.py rendered.yaml
```

### Inputs

| Flag / file | Meaning |
|---|---|
| `--allowed-registry` / `container_lint.allowed_registries` | registry hosts allowed in `FROM`. A bare name such as `python:3` counts as `docker.io`. With no list configured, the rule is off |
| `--allow-placeholder-digest` | accepts `@sha256:__PIN_DIGEST__`, the deliberate placeholder in every template. Without the flag it is reported as `from-placeholder` / `image-digest` |
| `--ignore RULE` | suppresses a rule by id. Unknown ids are rejected (exit 2) |
| `.dockerignore` | looked up as `<Dockerfile>.dockerignore` first, then `.dockerignore` beside the Dockerfile, which is BuildKit's order |
| `labels.py --version/--source` | override `git describe` and `git remote get-url origin`. Credentials in the remote URL are stripped |

### container_lint rules

`from-digest`, `from-placeholder`, `from-registry`, `user-root` (no USER, or USER root/0, following
`FROM <stage>` inheritance), `healthcheck` (missing or `NONE`), `add-remote`, `pipe-to-shell`
(`curl`/`wget` piped into `sh`/`bash`), `secret-env` (ENV or ARG named like a password, token or key),
`dockerignore` (missing, or not excluding `.env` and `.git`), `multi-stage` (an SDK image or build
command in a single stage), `oci-labels` (revision, source and version).

`ARG` defaults declared before the first `FROM` are expanded, so `FROM ${PY_IMAGE}` is checked as the
real image reference.

### k8s_lint rules

`run-as-non-root`, `seccomp`, `privilege-escalation`, `read-only-rootfs`, `drop-all`, `privileged`,
`host-namespace`, `image-digest`, `netpol-default-deny`. The container rules are evaluated per container,
`initContainers` included. The NetworkPolicy check covers every namespace that is declared or used by
a workload.

## Output

Both linters print `path:line rule message` per finding, or `--json`. Exit codes: 0 clean, 1 findings,
2 bad input. `labels.py` prints one line of arguments for the shell.

## Notes

- **Not executed here.** Docker, Podman and Kubernetes are not installed in the authoring environment,
  so no template was built, run or applied. The templates are verified only by the linters: every one
  passes `container_lint.py` and `k8s_lint.py` with only the placeholder digest allowed. The tests
  enforce that (`python -m unittest discover -s tests`, 17 tests).
- **Replace `__PIN_DIGEST__`** with the real digest from your registry before building:
  `docker buildx imagetools inspect <image>` or `crane digest <image>`.
- Stack notes:
  - Python: the build stage makes wheels with `--require-hashes`, and runtime installs `--no-index` from them.
  - Node: `npm ci --ignore-scripts`.
  - .NET: `dotnet restore --locked-mode`.
  - Java: Maven settings for the internal mirror come in through `RUN --mount=type=secret`, never `COPY`.
  - .NET and Java runtime images lack curl, so their HEALTHCHECK is a bash `/dev/tcp` probe. Swap it for
    an HTTP check if the image has a client.
- The linters are line-based. They do not evaluate `ONBUILD`, a parser `escape` directive, YAML anchors or
  Helm templating. Render first, then lint the output.
- The devcontainer installs no online "features" and no extensions. Add only what your environment
  has approved.
- Pair with `../supply-chain-check/` (pins in the code the image installs) and `../artifact-attest/`.
